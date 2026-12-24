# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Once a video is playing: tell Trakt, save the resume point every few seconds, let Smart Play line up the
next episode, then mark it watched and reload the list. Everything up to the video starting is in playback."""

import time

import xbmc
import xbmcgui

from resources.lib import choose, kodi, windows
from resources.lib.premiumize import PremiumizeError
from resources.lib.trakt import TraktError

SAVE_EVERY = 10            # seconds between local resume point saves
WATCHED_AT = 80            # percent: past this it counts as watched (Trakt's own rule) and the resume point is cleared
MIN_RESUME = 60            # seconds: don't offer to resume from the first minute
START_WAIT = 60            # seconds to wait for Kodi to start playing
GONE_FOR = 3               # seconds of "nothing playing" (without Kodi saying stopped or ended) before giving up


def resume_key(target):
    return target.key


# -- following one video ---------------------------------------------------------------------------------------
class Follower(xbmc.Player):
    """Scrobbles to Trakt and keeps SpongeTV's resume point while the video plays."""

    def __init__(self, app, target, url, start_at=0, clock=time.monotonic):
        super().__init__()
        self.app, self.target, self.url, self.start_at, self.clock = app, target, url, start_at, clock
        self.paused = False
        self.events = []
        self.on_tick = None          # Smart Play: called with (position, total) about once a second
        self.ended = False           # reached the end by itself (not stopped)
        self.stopped = False         # Kodi says it was stopped (by you, or by an error)
        self.starts = 0              # videos Kodi has started since this follower was made
        self.following = False       # set once this video is playing: end/stop signals before that are late
                                     # ones about the previous video (Smart Play starts the next straight away)
        self.watched = False         # watched past WATCHED_AT: marked watched here and on Trakt
        self.position = self.total = 0.0   # seconds, at the last look
        self.last_save = 0.0

    def onAVStarted(self):
        self.events.append("started")
        self.starts += 1

    def onPlayBackPaused(self):
        self.events.append("paused")

    def onPlayBackResumed(self):
        self.events.append("resumed")

    def onPlayBackStopped(self):
        self.events.append("stopped")
        self.stopped = self.stopped or self.following

    def onPlayBackError(self):
        self.events.append("stopped")
        self.stopped = self.stopped or self.following

    def onPlayBackEnded(self):
        self.events.append("ended")
        self.ended = self.ended or self.following

    def _scrobble(self, action, percent):
        """True if Trakt took it (or it was queued to send later)."""
        if not self.app.signed_in or not self.target.tmdb_id:
            return False   # not signed in, or the made-up window-test film
        episode = self.target.trakt_episode if self.target.media == "episode" else None
        if episode is not None and episode.unknown:
            return False   # Trakt hasn't got this episode: already said so in the log
        try:
            self.app.trakt.scrobble(action, self.target.trakt_body(percent))
            return True
        except TraktError as error:
            if error.kind == "not_found" and episode is not None:
                return self._scrobble_by_number(action, percent, episode)
            kodi.log_error(f"Scrobble {action} failed: {error}")
            return False
        except Exception as error:   # never let Trakt stop playback
            kodi.log_error(f"Scrobble {action} failed: {error}")
            return False

    def _scrobble_by_number(self, action, percent, episode):
        """Trakt didn't know the episode by its TMDB ID: by its number, if that's the same episode on Trakt."""
        from resources.lib import trakt_episode
        try:
            if not trakt_episode.try_by_number(self.app, episode):
                kodi.log(f"Not telling Trakt about {self.target.key}: Trakt doesn't have this episode yet")
                return False
            self.app.trakt.scrobble(action, self.target.trakt_body(percent))
            return True
        except Exception as error:   # never let Trakt stop playback
            kodi.log_error(f"Scrobble {action} failed: {error}")
            return False

    def follow(self, monitor=None):
        """Wait for playback, then follow it to the end. Returns the last percentage watched."""
        monitor = monitor or xbmc.Monitor()
        if not self._wait_for_start(monitor):
            return 0
        self._check_start()
        self.total = self._total()
        self.position = self.start_at or 0.0
        self._scrobble("start", self._percent(self.position, self.total))
        self.last_save = self.clock()
        self.following = True
        reason = self._watch(monitor)
        return self._finish(reason)

    def _wait_for_start(self, monitor):
        """True once it's playing; False if it never starts, or is stopped first."""
        waited = 0.0
        while not self.isPlayingVideo() and "started" not in self.events:
            if monitor.waitForAbort(0.5) or waited > START_WAIT or "stopped" in self.events:
                return False
            waited += 0.5
        return True

    def _check_start(self):
        """Go to the resume point if Kodi didn't start there itself (it ignored StartOffset)."""
        if self.start_at:
            try:
                if abs(self.getTime() - self.start_at) > 10:
                    self.seekTime(float(self.start_at))
            except RuntimeError:
                pass

    def _watch(self, monitor):
        """Look once a second until it's over. Returns why it ended, for the log."""
        gone = 0.0
        while True:
            if not self.isPlayingVideo():
                # Kodi can say nothing is playing for a moment (e.g. while the TV switches to 4K at 23.976 Hz),
                # so only stop following once it says it ended or stopped, or nothing plays for a while
                if self.ended or self.stopped or gone >= GONE_FOR:
                    return "ended" if self.ended else "stopped" if self.stopped else "nothing playing"
                if monitor.waitForAbort(0.5):
                    return "abort"
                gone += 0.5
                continue
            if gone:
                kodi.log(f"Kodi said nothing was playing for {gone:.1f}s, then carried on")
                gone = 0.0
            if self.starts >= 2:      # a second video started since this one: something else is playing now
                return "another video started"
            try:
                self.position = self.getTime()
                self.total = self._total() or self.total
            except RuntimeError:
                continue
            self._each_second()
            if monitor.waitForAbort(1):
                return "abort"

    def _each_second(self):
        """Pauses and resumes for Trakt, the saved position, and Smart Play."""
        for event in self._take_events():
            if event == "paused":
                self._scrobble("pause", self._percent(self.position, self.total))
                self.save(self.position, self.total)
            elif event == "resumed":
                self._scrobble("start", self._percent(self.position, self.total))
        if self.clock() - self.last_save >= SAVE_EVERY:
            self.save(self.position, self.total)
            self.last_save = self.clock()
        if self.on_tick:
            try:
                self.on_tick(self.position, self.total)
            except Exception as error:   # Smart Play trouble must never stop playback
                kodi.log_error(f"Smart Play: {error}")
                self.on_tick = None

    def _finish(self, reason):
        """Tell Trakt, keep or clear the resume point, and mark it watched if it was. Returns the percentage."""
        if self.ended and self.total:
            self.position = max(self.position, self.total)   # it played to the end, whatever the last reading said
        percent = self._percent(self.position, self.total)
        kodi.log(f"Stopped following {self.target.key} at {int(self.position)} of {int(self.total)}s "
                 f"({percent:.0f}%): {reason}")
        sent = self._scrobble("stop", percent)
        self.save(self.position, self.total, finished=True)
        if percent >= WATCHED_AT and self.target.tmdb_id:
            self.watched = True
            kodi.log(f"Watched {self.target.key} to {percent:.0f}%" + ("" if sent else " (Trakt wasn't told)"))
            if sent:
                mark_finished(self.app, self.target)
        xbmcgui.Window(10000).setProperty("spongetv.sync_soon", "1")
        return percent

    def _take_events(self):
        events, self.events = self.events, []
        return [e for e in events if e in ("paused", "resumed")]

    def _total(self):
        try:
            return self.getTotalTime() or self.target.runtime_seconds
        except RuntimeError:
            return self.target.runtime_seconds

    @staticmethod
    def _percent(position, total):
        return min(100.0, 100.0 * position / total) if total else 0.0

    def save(self, position, total, finished=False):
        percent = self._percent(position, total)
        key = resume_key(self.target)
        if percent >= WATCHED_AT or position < MIN_RESUME:
            if finished:
                self.app.store.resume_delete(key)
            return
        self.app.store.resume_set(key, {"position": position, "total": total, "percent": percent,
                                        "saved": time.time()})


# -- afterwards -----------------------------------------------------------------------------------------------
def mark_finished(app, target):
    """Mark it watched and drop its Trakt resume point here straight away, as Seren does, rather than
    waiting for the next sync (Trakt doesn't always say its resume point has gone)."""
    from resources.lib.actions import _now
    lib = app.library
    try:
        if target.media == "movie":
            lib.add("watched", "movie", target.tmdb_id, value=lib.movie_plays(target.tmdb_id) + 1, at=_now())
            lib.remove("playback", "movie", target.tmdb_id)
        else:
            plays = lib.watched_episodes(target.tmdb_id).get((target.season, target.episode), (0, ""))[0]
            lib.add("watched", "episode", show=target.tmdb_id, season=target.season, episode=target.episode,
                    value=int(plays or 0) + 1, at=_now())
            lib.remove("playback", "episode", show=target.tmdb_id, season=target.season, episode=target.episode)
    except Exception as error:   # the next sync puts it right anyway
        kodi.log_error(f"Couldn't mark {target.key} watched here: {error}")


def save_watcher(clock=time.time):
    """A Kodi monitor that also notes when Kodi says it has saved a video's state (VideoLibrary.OnUpdate),
    which it does when playback ends, add-on videos included. Made before playback ends so the notice
    isn't missed. (The class is made here, from whatever xbmc.Monitor is at the time.)"""

    class SaveWatcher(xbmc.Monitor):
        def __init__(self):
            super().__init__()
            self.saved = []

        def onNotification(self, sender, method, data):
            if method == "VideoLibrary.OnUpdate":
                self.saved.append(clock())

    return SaveWatcher()


KODI_SAVE_WAIT = 3.0   # seconds to wait for Kodi's notice once the list is back, before reloading anyway
SAVE_RECENT = 15.0     # a notice this recent counts as the one for the video that just ended


def _back_at_list(wait, monitor):
    """Wait for playback to close; True once nothing is playing and the video window has gone."""
    waited = 0.0
    while waited < wait:
        if not xbmc.Player().isPlayingVideo() and not xbmc.getCondVisibility("Window.IsActive(fullscreenvideo)"):
            return True
        if monitor.waitForAbort(0.5):
            return False
        waited += 0.5
    return False


SETTLE_WAIT = 5.0      # seconds to wait for Kodi to finish redrawing the list, before reloading anyway


def _list_settled():
    """Kodi has finished putting the list back after playback: the videos window is showing, it isn't
    loading, and it has its content type again (until then Estuary shows WideList with pictures)."""
    return (xbmc.getCondVisibility("Window.IsActive(videos)")
            and not xbmc.getCondVisibility("Container.IsUpdating")
            and bool(xbmc.getInfoLabel("Container.Content")))


def refresh_when_back(monitor, target=None, wait=10.0, clock=time.time):
    """Once playback has closed and a SpongeTV list is showing, reload it so the watched tick shows.
    Only called after something was watched. Kodi updates the item you played from in its own way as
    playback ends, then redraws the list; reloading in the middle of that can leave the list without its
    content type. So the reload waits for Kodi's notice that it has saved its state and for the list to
    settle, then goes last."""
    started = clock()
    if not _back_at_list(wait, monitor):
        return
    saved = getattr(monitor, "saved", None)
    back = clock()
    notice = "no notice"
    while clock() - back < max(KODI_SAVE_WAIT, SETTLE_WAIT):
        heard = [t for t in saved if t >= started - SAVE_RECENT] if saved is not None else [started]
        waited = clock() - back
        if (heard or waited >= KODI_SAVE_WAIT) and (_list_settled() or waited >= SETTLE_WAIT):
            break
        if monitor.waitForAbort(0.1):
            return
    if saved is not None:
        heard = [t for t in saved if t >= started - SAVE_RECENT]
        notice = (f"Kodi saved its state {heard[-1] - started:+.1f}s from the end" if heard
                  else f"no notice from Kodi after {KODI_SAVE_WAIT:.0f}s")
    if not xbmc.getInfoLabel("Container.FolderPath").startswith("plugin://plugin.video.spongetv"):
        return
    settled = "list settled" if _list_settled() else f"list not settled after {SETTLE_WAIT:.0f}s"
    kodi.log(f"Reloading the list: {notice}, {settled} {clock() - back:.1f}s after playback closed")
    xbmc.executebuiltin("Container.Refresh")
    if target is not None:
        _log_after_reload(monitor, target)


def _wait_for_reload(monitor):
    for _ in range(30):                                   # the reload starts a moment later
        if xbmc.getCondVisibility("Container.IsUpdating"):
            break
        if monitor.waitForAbort(0.1):
            return False
    for _ in range(100):                                  # up to 10 seconds to rebuild
        if not xbmc.getCondVisibility("Container.IsUpdating"):
            break
        if monitor.waitForAbort(0.1):
            return False
    return True


def _log_after_reload(monitor, target):
    """Say in Kodi's log how the list and the item just watched show once the list has reloaded, and
    reload once more if the list came back without its content type."""
    if not _wait_for_reload(monitor):
        return
    if not xbmc.getInfoLabel("Container.Content"):
        kodi.log(f"After the reload, the list has no content type (view: {xbmc.getInfoLabel('Container.Viewmode')}); "
                 "reloading once more")
        xbmc.executebuiltin("Container.Refresh")
        if not _wait_for_reload(monitor):
            return
    view = f"{xbmc.getInfoLabel('Container.Content') or 'no content type'}, {xbmc.getInfoLabel('Container.Viewmode')} view"
    path = xbmc.getInfoLabel("ListItem.FileNameAndPath")
    wanted = {"media": target.media, "tmdb_id": str(target.tmdb_id)}
    if target.media == "episode":
        wanted.update({"season": str(target.season), "episode": str(target.episode)})
    from urllib.parse import parse_qs, urlparse
    params = {k: v[0] for k, v in parse_qs(urlparse(path).query).items()}
    if any(params.get(k) != v for k, v in wanted.items()):
        kodi.log(f"After the reload ({view}), the selected item isn't {target.key}")
        return
    resumable = xbmc.getCondVisibility("ListItem.IsResumable")
    kodi.log(f"After the reload ({view}), {target.key} shows: played "
             f"{xbmc.getInfoLabel('ListItem.PlayCount') or 0} times, "
             f"{'part-watched' if resumable else 'no resume point'}")


# -- episode after episode ------------------------------------------------------------------------------------
def follow_episodes(app, target, url, start_at):
    """Follow playback (and Smart Play's next episodes), then reload the list if anything was watched."""
    monitor = save_watcher()
    watched = []
    try:
        _follow_episodes(app, target, url, start_at, monitor, watched)
    finally:
        if watched and not monitor.abortRequested():
            refresh_when_back(monitor, watched[-1])


def _follow_episodes(app, target, url, start_at, monitor, watched):
    """Follow playback, then keep going with the next episode for as long as Smart Play says so."""
    from resources.lib import smartplay
    in_a_row = 1          # episodes watched in a row, including this one
    while True:
        follower = Follower(app, target, url, start_at)
        smart = smartplay.SmartPlay(app, target, follower)
        follower.on_tick = smart.tick
        try:
            follower.follow(monitor)
            ended = follower.ended
            if follower.watched:
                watched.append(target)
        finally:
            del follower   # Kodi players must be released before the script ends
        prepared = smart.finish(ended)
        if prepared is None or monitor.abortRequested():
            return
        carry_on, asked = smartplay.still_watching(in_a_row)
        if not carry_on:
            kodi.log("Smart Play: stopping, you're not still watching")
            return
        in_a_row = 1 if asked else in_a_row + 1
        smartplay.wait_for(prepared, monitor)
        target, start_at = prepared.target, 0
        link = prepared.link
        if not link:   # nothing ready: the normal way, with the search window and Source Select
            kodi.log(f"Smart Play: nothing ready for {target.key}, searching")
            link = _search_and_pick(app, target)
            if not link:
                return
        url = link   # played directly, so Kodi files its resume point against the link
        source = prepared.source or {}
        kodi.log(f"Smart Play: playing {target.key} from {source.get('provider')}: {source.get('release_title')}")
        xbmc.Player().play(link, target.list_item(app, link))


def _search_and_pick(app, target):
    """Smart Play's next episode when nothing was ready: the search window and Source Select, as when you
    press play, including "Search again". Returns the link, or None if you stopped or nothing played."""
    from resources.lib import playback    # which loads this file itself, so not at the top
    params = {"media": "episode", "tmdb_id": target.tmdb_id, "season": target.season, "episode": target.episode}
    fresh = False
    while True:
        found = choose.find_sources(app, params, fresh=fresh)
        if not found:
            return None
        try:
            source, link = playback.pick_and_resolve(app, target, found)
        except PremiumizeError as error:
            playback.premiumize_problem(error)
            return None
        if source != windows.SEARCH_AGAIN:
            return link
        fresh = True                                  # "Search again" in Source Select
