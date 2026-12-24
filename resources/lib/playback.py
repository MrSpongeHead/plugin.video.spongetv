# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Pressing play: resume prompt, find sources, Auto Play or Source Select, resolve, play. What happens
while it plays, and afterwards, is in following.

Any source that fails to resolve moves on to the next one. While playing, SpongeTV scrobbles to Trakt and
saves its own resume point every few seconds. Kodi keeps its own resume point too (after three minutes)
and asks about it itself, so SpongeTV only asks when Kodi won't: you only ever see one prompt. SpongeTV
leaves Kodi's record alone after playback, because changing it makes Kodi blank the list item's details.
"""

import json

import xbmc
import xbmcgui

from resources.lib import airtime, artwork, caching, choose, kodi, listing, options, ranking, windows
from resources.lib.following import MIN_RESUME, WATCHED_AT, follow_episodes, resume_key
from resources.lib.premiumize import PremiumizeError
from resources.lib.sources import movie_request

SOURCE_SELECT, AUTO_PLAY = 0, 1


# -- what's being played ----------------------------------------------------------------------------------
class Target:
    """A film or one episode, with the TMDB details SpongeTV needs to search, label and scrobble it."""

    def __init__(self, app, params):
        self.media = params.get("media", "movie")
        self.tmdb_id = int(params.get("tmdb_id") or 0)
        self.season = int(params.get("season") or 0)
        self.episode = int(params.get("episode") or 0)
        if self.media == "movie":
            self.details = app.tmdb.movie(self.tmdb_id)
            self.show, self.episode_details = None, None
            runtime = int(self.details.get("runtime") or 0)
        else:
            self.show = app.tmdb.tv(self.tmdb_id)
            episodes = app.tmdb.season(self.tmdb_id, self.season).get("episodes", [])
            self.episode_details = next((e for e in episodes if int(e.get("episode_number") or 0) == self.episode),
                                        {"season_number": self.season, "episode_number": self.episode, "name": ""})
            runtime = int(self.episode_details.get("runtime") or 0) or int(
                (self.show.get("episode_run_time") or [0])[0] or 0)
        self.runtime_seconds = runtime * 60

    @classmethod
    def sample(cls):
        """A made-up film for the developer window tests: no TMDB needed."""
        target = cls.__new__(cls)
        target.media, target.tmdb_id, target.season, target.episode = "movie", 0, 0, 0
        target.details = {"id": 0, "title": "The Lighthouse Keeper", "release_date": "2024-05-01", "runtime": 112,
                          "imdb_id": "tt0000000", "overview": "A made-up film for SpongeTV's window tests.",
                          "genres": [{"name": "Drama"}]}
        target.show = target.episode_details = None
        target.runtime_seconds = 112 * 60
        target.prepared = (movie_request(target.details), choose.SAMPLE_TITLE, "2024 \u00b7 1 h 52 min \u00b7 Drama",
                           kodi.ICON, kodi.FANART)
        return target

    prepared = None

    @property
    def key(self):
        return (f"movie:{self.tmdb_id}" if self.media == "movie"
                else f"episode:{self.tmdb_id}:{self.season}:{self.episode}")

    def trakt_body(self, progress):
        if self.media == "movie":
            return {"movie": {"ids": {"tmdb": self.tmdb_id}}, "progress": round(progress, 2)}
        return self.trakt_episode.scrobble_body(round(progress, 2))

    @property
    def trakt_episode(self):
        """How this episode is named to Trakt: by its own TMDB ID (see trakt_episode)."""
        if getattr(self, "_trakt_episode", None) is None:
            from resources.lib import trakt_episode
            details = dict(self.episode_details or {}, season_number=self.season, episode_number=self.episode)
            self._trakt_episode = trakt_episode.from_tmdb(self.tmdb_id, details)
        return self._trakt_episode

    def list_item(self, app, link):
        display = options.display(app)
        if self.media == "movie":
            art = artwork.for_title(self.details, app.preset, app.language, None, kodi.FANART)
            item = listing.movie_item(self.details, art, display)
        else:
            show_art = artwork.for_title(self.show, app.preset, app.language, None, kodi.FANART)
            art = artwork.for_episode(self.episode_details, show_art, app.preset)
            item = listing.episode_item(self.show, self.episode_details, art, display)
        item.setPath(link)
        return item


# -- resume points ------------------------------------------------------------------------------------------
def saved_position(app, target):
    """Seconds to resume from: SpongeTV's own point, or Trakt's percentage of the runtime."""
    from resources.lib.marks import own_is_newer
    if target.media == "movie":
        where = {"media": "movie", "tmdb_id": target.tmdb_id}
    else:
        where = {"media": "episode", "show": target.tmdb_id, "season": target.season, "episode": target.episode}
    own = app.store.resume_get(resume_key(target))
    if own and own.get("position", 0) >= MIN_RESUME and own_is_newer(own, app.library.progress_at(**where)):
        return float(own["position"])
    percent, _ = app.library.progress(**where)
    seconds = percent / 100 * target.runtime_seconds
    return seconds if seconds >= MIN_RESUME and percent < WATCHED_AT else 0


def clock_text(seconds):
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def ask_resume(position):
    """0 = start over, the position to resume from, or None if you backed out."""
    if not position:
        return 0
    picked = xbmcgui.Dialog().contextmenu([kodi.text("resume_from", time=clock_text(position)), kodi.text("start_over")])
    if picked < 0:
        return None
    return position if picked == 0 else 0


def clear_kodi_resume(url):
    """Kodi saves its own resume point for add-on videos, which would ask a second time. Clear it."""
    request = {"jsonrpc": "2.0", "id": 1, "method": "Files.SetFileDetails",
               "params": {"file": url, "media": "video", "resume": {"position": 0, "total": 0}}}
    answer = xbmc.executeJSONRPC(json.dumps(request))
    try:
        return json.loads(answer).get("result") == "OK"
    except ValueError:
        return False


def kodi_resume(url):
    """Kodi's own saved resume point for this play address (seconds), or 0. Kodi shows it on the list item
    and asks "Resume from…" itself when you choose the item."""
    request = {"jsonrpc": "2.0", "id": 1, "method": "Files.GetFileDetails",
               "params": {"file": url, "media": "video", "properties": ["resume"]}}
    try:
        answer = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
        return float(answer["result"]["filedetails"]["resume"]["position"] or 0)
    except (ValueError, KeyError, TypeError):
        return 0


# -- choosing and resolving -----------------------------------------------------------------------------------
def mode_for(media):
    return kodi.setting_int("play.movies" if media == "movie" else "play.episodes")


def resolve_link(app, target, source):
    if source.get("type") in ("direct", "adaptive"):
        return source["url"]
    if source.get("type") == "cloud":
        return app.premiumize.cloud_link(source["url"].split(":", 1)[1])
    return app.premiumize.resolve(source, *((target.season, target.episode) if target.media == "episode" else ()))


def resolve_first(app, target, candidates, attempts, progress=None):
    """Try candidates in order until one resolves. Returns (source, link) or (None, None)."""
    tried = 0
    for source in candidates:
        if tried >= attempts:
            break
        if source.get("debrid") == "uncached":
            continue   # Premiumize would have to download it first (release 2's caching assistant)
        tried += 1
        if progress:
            progress(tried, source)
        try:
            return source, resolve_link(app, target, source)
        except PremiumizeError as error:
            kodi.log(f"Couldn't resolve {source.get('release_title')}: {error}")
            if error.kind in ("no_key", "bad_key"):
                raise   # no other source will do better: play() explains
    return None, None


def debrid_name(app):
    """The debrid service's name for messages. Premiumize is the only one for now."""
    from resources.lib import premiumize
    return premiumize.NAME


def pick_and_resolve(app, target, found):
    """Auto Play or Source Select, then resolve with fall-through. Returns (source, link) or (None, None),
    or (SEARCH_AGAIN, None) when you ask for a fresh search."""
    _, title, meta, poster, fanart, results = found
    attempts = max(1, kodi.setting_int("play.attempts") or 3)
    box = GettingLink(attempts)
    best = caching.best_offer(results, choose.filter_rules()[1], ranking.load_rules(app.store), target.media)
    if best:
        # Nothing is ready: offer to have Premiumize download the best one (Cancel carries on as before)
        answer = _download_offer(app, target, best, title, nothing_ready=True)
        if answer is not None:
            return answer
    if mode_for(target.media) == AUTO_PLAY:
        answer = _auto_play(app, target, results, attempts, box)
        if answer is not None:
            return answer
    chooser = windows.Chooser(results, target.media, title, meta, poster, fanart, choose.filter_rules,
                              lambda: ranking.load_rules(app.store),
                              {"filter": choose.pick_filter, "sort": lambda: choose.edit_sort_rules(app.store)})
    while True:
        picked = windows.choose_source(chooser)
        if picked == windows.SEARCH_AGAIN:
            return windows.SEARCH_AGAIN, None
        if not picked:
            return None, None
        answer = _play_picked(app, target, chooser, picked, title, attempts, box)
        if answer is not None:
            return answer


class GettingLink:
    """The "Getting link" box while sources are tried: opened for the first, updated for each, closed after."""

    def __init__(self, attempts):
        self.attempts = attempts
        self.dialog = None

    def trying(self, number, source):
        if self.dialog is None:
            self.dialog = xbmcgui.DialogProgress()
            self.dialog.create(kodi.text("getting_link"), "")
        self.dialog.update(int(100 * (number - 1) / self.attempts), kodi.text(
            "trying_source", number=number, quality=source["quality"], name=source.get("release_title") or ""))

    def close(self):
        if self.dialog is not None:
            self.dialog.close()
            self.dialog = None


def _try_sources(app, target, candidates, attempts, box):
    """resolve_first, showing the "Getting link" box while it works. Returns (source, link) or (None, None)."""
    try:
        return resolve_first(app, target, candidates, attempts, box.trying)
    finally:
        box.close()


def _auto_play(app, target, results, attempts, box):
    """The best sources your filter allows, in your sort order. Returns (source, link), or None (and says
    so) when none would play, for Source Select to open instead."""
    ordered = ranking.sort_sources(ranking.apply_filter(results, choose.filter_rules()[1], target.media),
                                   ranking.load_rules(app.store))
    source, link = _try_sources(app, target, ordered, attempts, box)
    if link:
        return source, link
    kodi.notify(kodi.text("auto_play_failed"))
    return None


def _play_picked(app, target, chooser, picked, title, attempts, box):
    """The source you picked in Source Select, falling through to those below it. Returns (source, link),
    (None, None) when it's downloading in the background, or None to go back to Source Select."""
    shown = chooser.visible()
    rest = shown[shown.index(picked) + 1:] if picked in shown else []
    if caching.offered(picked):
        # The caching assistant: have Premiumize download it, and wait or carry on in the background
        return _download_offer(app, target, picked, title)
    if picked.get("debrid") == "uncached":
        # It can't play until the service downloads it, so say which way SpongeTV goes instead
        if not any(s.get("debrid") != "uncached" for s in rest):
            kodi.notify(kodi.text("not_cached_none", service=debrid_name(app)))
            return None
        kodi.notify(kodi.text("not_cached_next", service=debrid_name(app)))
    source, link = _try_sources(app, target, [picked] + rest, attempts, box)
    if link:
        return source, link
    kodi.notify(kodi.text("source_failed"))
    return None


def _download_offer(app, target, source, title, nothing_ready=False):
    """The caching assistant's question for one source. Returns (source, link) when it plays after waiting,
    (None, None) when it's downloading in the background, or None to carry on (Cancel, or the wait ended
    without a link)."""
    choice = caching.ask(source, nothing_ready=True) if nothing_ready else caching.ask(source)
    if choice == caching.WAIT:
        link = caching.wait(app, source, title, lambda s: resolve_link(app, target, s))
        if link:
            return source, link
    elif choice == caching.BACKGROUND:
        caching.background(app, source, title)
        return None, None
    return None


# -- the play action ---------------------------------------------------------------------------------------------
def kodi_asked(plugin, app, target, playable, from_list):
    """Has Kodi already asked "Resume from…"? It does when you choose an item whose list entry shows a
    resume point: one SpongeTV gave it (the same marks the list was built from, worked out again here, so
    every title has one play address whatever its state), or, signed out of Trakt, Kodi's own."""
    if plugin.params.get("kr"):       # a play address saved by a build before 1.0.1 (e.g. a Kodi favourite)
        return True
    if not (playable and from_list):
        return False
    if app.signed_in:
        from resources.lib.marks import Marks
        marks = Marks(app.library)
        mark = (marks.movie(target.tmdb_id) if target.media == "movie"
                else marks.episode(target.tmdb_id, target.season, target.episode))
        return len(mark) > 1 and bool(mark[1])
    return bool(kodi_resume(plugin.url_now))


def play(plugin, app, target=None):
    playable = plugin.handle >= 0     # Kodi is waiting for setResolvedUrl
    # "Search for sources again" and "Play next episode" start playback without choosing a list entry,
    # so Kodi doesn't ask about resuming for them
    from_list = target is None and plugin.params.get("fresh") != "1"
    resolved = False
    try:
        windows.close_busy()
        try:
            target = target or Target(app, plugin.params)
        except Exception as error:
            kodi.log_error(f"Couldn't load details to play: {error}")
            kodi.notify(kodi.text("tmdb_unreachable"))
            return
        if kodi_asked(plugin, app, target, playable, from_list):
            start_at = 0   # chosen from a list showing a resume point: Kodi has already asked and resumes itself
        else:
            start_at = ask_resume(saved_position(app, target))
            if start_at is None:
                return
        fresh = plugin.params.get("fresh") == "1"   # "Search for sources again"
        while True:
            found = choose.find_sources(app, plugin.params, target.prepared, fresh=fresh)
            if not found:
                return
            try:
                source, link = pick_and_resolve(app, target, found)
            except PremiumizeError as error:
                premiumize_problem(error)
                return
            if source != windows.SEARCH_AGAIN:
                break
            fresh = True                              # "Search again" in Source Select
        if not link:
            return
        item = target.list_item(app, link)
        if start_at:
            item.setProperty("StartOffset", str(int(start_at)))   # Kodi starts there; follow() checks it did
        if playable:
            plugin.resolve(item)
        else:   # started some other way (RunPlugin): play it ourselves
            xbmc.Player().play(link, item)
        resolved = True
        kodi.log(f"Playing {target.key} from {source.get('provider')}: {source.get('release_title')}")
        follow_episodes(app, target, plugin.url_now, start_at)
    finally:
        if not resolved and playable:
            plugin.resolve_nothing()


def first_episode(app, show):
    """(season, episode) to start a show from: after your last watched episode, else the first aired."""
    from resources.lib import mine, smartplay
    if app.signed_in:
        found = mine.next_episode(show, app.library.watched_episodes(show["id"]))
        if found:
            return found
        if app.library.watched_episodes(show["id"]):
            return None   # watched everything that's aired
    seasons = sorted(s["season_number"] for s in show.get("seasons") or [] if s.get("season_number"))
    if not seasons:
        return None
    episodes = app.tmdb.season(show["id"], seasons[0]).get("episodes", [])
    if episodes and airtime.has_aired(episodes[0].get("air_date"), show.get("origin_country")):
        return seasons[0], int(episodes[0]["episode_number"])
    return smartplay.next_episode(app, show, seasons[0], 0)


def play_show(plugin, app):
    """A show's "Play next episode": the next one you haven't watched (Seren's "resume a show")."""
    try:
        show = app.tmdb.tv(plugin.params.get("tmdb_id"))
    except Exception:
        kodi.notify(kodi.text("tmdb_unreachable"))
        plugin.resolve_nothing()
        return
    found = first_episode(app, show)
    if not found:
        kodi.notify(kodi.text("nothing_next"))
        plugin.resolve_nothing()
        return
    plugin.params.update({"media": "episode", "season": found[0], "episode": found[1]})
    play(plugin, app)


def premiumize_problem(error):
    """Premiumize refused while getting a link: say how to fix it."""
    xbmcgui.Dialog().ok(kodi.text("grp_premiumize"), kodi.text("pm_no_key" if error.kind == "no_key" else "pm_bad_key"))
