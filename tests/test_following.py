# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Release 3, stage 2: following playback, second by second, fixed before Follower.follow was split up and
moved to its own file. Each test plays a script to the follower and checks everything it did, in order."""

import json

import pytest

from conftest import Directory
from resources.lib import context, following, playback


class Target:
    media, tmdb_id, key = "movie", 7, "movie:7"
    runtime_seconds = 6000

    def trakt_body(self, percent):
        return {"progress": round(percent, 1)}


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Monitor:
    """Waiting moves the clock on; Kodi closes at abort_at, if given."""

    def __init__(self, clock, abort_at=None):
        self.clock, self.abort_at = clock, abort_at

    def waitForAbort(self, seconds=0):
        self.clock.now += seconds
        return self.abortRequested()

    def abortRequested(self):
        return self.abort_at is not None and self.clock.now >= self.abort_at


@pytest.fixture
def stage(monkeypatch):
    """run(script) follows a film through the script and returns everything the follower did, in order.

    script: (position, total) for each look at a playing video; None when Kodi says nothing is playing;
    RuntimeError for a look when Kodi refuses to say where it is; "started", "paused", "resumed", "stopped",
    "ended", "error" for Kodi's callbacks, which arrive just before the next look."""
    did = []

    class Trakt:
        def scrobble(self, action, body):
            did.append((action, body["progress"]))

    class Store:
        def resume_set(self, key, value):
            did.append(("save", value["position"]))

        def resume_delete(self, key):
            did.append(("forget", key))

    class App:
        signed_in, trakt, store = True, Trakt(), Store()
    monkeypatch.setattr(following, "mark_finished", lambda app, target: did.append(("mark", target.key)))
    monkeypatch.setattr(following.kodi, "log", lambda message, *a: did.append(("log", message)))
    monkeypatch.setattr(following.kodi, "log_error", lambda message: did.append(("error", message)))

    def run(script, start_at=0, abort_at=None, on_tick=None):
        did.clear()
        clock = Clock()
        follower = following.Follower(App(), Target(), "plugin://x", start_at, clock=clock)
        callbacks = {"started": follower.onAVStarted, "paused": follower.onPlayBackPaused,
                     "resumed": follower.onPlayBackResumed, "stopped": follower.onPlayBackStopped,
                     "ended": follower.onPlayBackEnded, "error": follower.onPlayBackError}
        steps = list(script)
        state = {"now": None}

        def is_playing():
            while steps and isinstance(steps[0], str):
                callbacks[steps.pop(0)]()
            state["now"] = steps.pop(0) if steps else None
            return state["now"] is not None

        def reading(part):
            if state["now"] in (RuntimeError, None):
                raise RuntimeError("Kodi is not playing any media file")
            return state["now"][part]
        follower.isPlayingVideo = is_playing
        follower.getTime = lambda: reading(0)
        follower.getTotalTime = lambda: reading(1)
        follower.seekTime = lambda seconds: did.append(("seek", seconds))
        if on_tick:
            follower.on_tick = on_tick
        result = follower.follow(Monitor(clock, abort_at))
        assert steps == [] or abort_at is not None or follower.starts >= 2
        return follower, result, list(did), clock.now
    return run


def stopped_at(position, percent, reason="stopped", total=6000):
    return ("log", f"Stopped following movie:7 at {position} of {total}s ({percent}%): {reason}")


# -- waiting for it to start --------------------------------------------------------------------------------
def test_a_video_that_never_starts(stage):
    follower, result, did, waited = stage([])
    assert result == 0 and did == [] and not follower.following        # nothing sent, saved or logged
    assert waited == following.START_WAIT + 1.0


def test_stopping_or_closing_kodi_before_it_starts(stage):
    follower, result, did, waited = stage([None, "stopped", None])
    assert result == 0 and did == [] and waited == 1.0
    follower, result, did, waited = stage([None, "error", None])
    assert result == 0 and did == []
    follower, result, did, waited = stage([None, None, None], abort_at=1.0)
    assert result == 0 and did == [] and waited == 1.0


def test_kodi_saying_it_started_is_enough(stage):
    _, result, did, _ = stage([None, "started", None, (100, 6000), "stopped", None])
    assert did == [("start", 0.0), stopped_at(100, 2), ("stop", 1.7), ("save", 100)]


# -- resuming ---------------------------------------------------------------------------------------------
def test_it_seeks_only_when_kodi_didnt_start_where_asked(stage):
    _, _, did, _ = stage([(3, 6000), (1500, 6000), "stopped", None], start_at=1500)
    assert did[:2] == [("seek", 1500.0), ("start", 25.0)]
    _, _, did, _ = stage([(1495, 6000), (1500, 6000), "stopped", None], start_at=1500)
    assert did[0] == ("start", 25.0) and not any(what[0] == "seek" for what in did)


def test_kodi_not_saying_where_it_is_at_the_start(stage):
    _, _, did, _ = stage([RuntimeError, (1500, 6000), "stopped", None], start_at=1500)
    assert did[0] == ("start", 25.0)                                   # from the film's TMDB running time
    assert did[-1] == ("save", 1500)


# -- while it plays -----------------------------------------------------------------------------------------
def test_pausing_and_resuming_tells_trakt_and_saves(stage):
    _, _, did, _ = stage(["started", (600, 6000), (601, 6000), "paused", (602, 6000), (602, 6000), "resumed",
                          (602, 6000), (603, 6000), "stopped", None])
    assert did == [("start", 0.0), ("pause", 10.0), ("save", 602), ("start", 10.0), stopped_at(603, 10),
                   ("stop", 10.1), ("save", 603)]


def test_the_position_is_saved_every_ten_seconds(stage):
    script = ["started", (600, 6000)] + [(600 + second, 6000) for second in range(25)] + ["stopped", None]
    _, _, did, _ = stage(script)
    assert [what[1] for what in did if what[0] == "save"] == [610, 620, 624]


def test_the_first_minute_isnt_saved_and_past_80_percent_is_forgotten(stage):
    _, _, did, _ = stage([(30, 6000), (59, 6000), "stopped", None])
    assert did[-1] == ("forget", "movie:7") and not any(what[0] == "save" for what in did)
    follower, result, did, _ = stage([(30, 6000), (4800, 6000), "stopped", None])
    assert result == 80.0 and follower.watched
    assert did[1:] == [stopped_at(4800, 80), ("stop", 80.0), ("forget", "movie:7"),
                       ("log", "Watched movie:7 to 80%"), ("mark", "movie:7")]


def test_a_look_kodi_refuses_is_skipped(stage):
    ticks = []
    _, _, did, waited = stage([(100, 6000), (100, 6000), RuntimeError, (102, 6000), "stopped", None],
                              on_tick=lambda position, total: ticks.append(position))
    assert ticks == [100, 102] and did[-1] == ("save", 102)


def test_nothing_playing_for_a_moment_while_the_tv_changes_mode(stage):
    ticks = []
    _, _, did, _ = stage(["started", (100, 6000), (100, 6000), None, None, None, (101, 6000), "stopped", None],
                         on_tick=lambda position, total: ticks.append(position))
    assert ticks == [100, 101]
    assert ("log", "Kodi said nothing was playing for 1.5s, then carried on") in did


def test_nothing_playing_for_three_seconds_gives_up(stage):
    _, _, did, _ = stage(["started", (100, 6000), (200, 6000)] + [None] * 7)
    assert did[1:] == [stopped_at(200, 3, "nothing playing"), ("stop", 3.3), ("save", 200)]


def test_a_playback_error_ends_it(stage):
    follower, _, did, _ = stage(["started", (100, 6000), (200, 6000), "error", None])
    assert follower.stopped and did[1] == stopped_at(200, 3)


def test_closing_kodi_saves_your_place(stage):
    _, _, did, _ = stage([(100, 6000), (100, 6000), (101, 6000), (102, 6000), (103, 6000)], abort_at=2.0)
    assert did[1:] == [stopped_at(101, 2, "abort"), ("stop", 1.7), ("save", 101)]
    _, _, did, _ = stage([(100, 6000), (100, 6000), None, None, None], abort_at=1.5)        # while nothing plays
    assert did[1] == stopped_at(100, 2, "abort")


def test_another_video_starting_ends_it(stage):
    follower, _, did, _ = stage(["started", (100, 6000), (100, 6000), "started", (5, 900), (6, 900)])
    assert did[1:] == [stopped_at(100, 2, "another video started"), ("stop", 1.7), ("save", 100)]


def test_smart_play_trouble_never_stops_playback(stage):
    asked = []

    def broken(position, total):
        asked.append(position)
        raise ValueError("no season")
    _, _, did, _ = stage([(100, 6000), (100, 6000), (101, 6000), (102, 6000), "stopped", None], on_tick=broken)
    assert asked == [100]                                              # not asked again
    assert ("error", "Smart Play: no season") in did and did[-1] == ("save", 102)


def test_no_length_from_kodi_uses_tmdbs(stage):
    _, result, did, _ = stage([(3000, 0), (3000, 0), "stopped", None])
    assert result == 50.0 and did[-1] == ("save", 3000)


def test_playing_to_the_end(stage):
    follower, result, did, _ = stage(["started", (100, 6000), (5990, 6000), "ended", None])
    assert result == 100.0 and follower.ended and follower.watched
    assert did[1:] == [stopped_at(6000, 100, "ended"), ("stop", 100.0), ("forget", "movie:7"),
                       ("log", "Watched movie:7 to 100%"), ("mark", "movie:7")]


# -- afterwards ---------------------------------------------------------------------------------------------
def test_marking_watched_here_never_fails_loudly(monkeypatch):
    errors = []
    monkeypatch.setattr(following.kodi, "log_error", errors.append)

    class Library:
        def add(self, *args, **kwargs):
            pass

        def movie_plays(self, tmdb_id):
            raise RuntimeError("database is locked")

    class App:
        library = Library()
    following.mark_finished(App(), Target())
    assert errors == ["Couldn't mark movie:7 watched here: database is locked"]


def test_noticing_kodis_save():
    watcher = following.save_watcher(clock=lambda: 5.0)
    watcher.onNotification("xbmc", "Player.OnStop", "{}")
    watcher.onNotification("xbmc", "VideoLibrary.OnUpdate", "{}")
    assert watcher.saved == [5.0]


@pytest.fixture
def screen(monkeypatch):
    """What Kodi's window shows, changing with a pretend clock: {condition: [(from, until), ...]}."""
    import xbmc
    clock = Clock()
    shown = {}
    labels = {"Container.FolderPath": "plugin://plugin.video.spongetv/?action=movies", "Container.Content": "movies"}
    monkeypatch.setattr(xbmc, "getCondVisibility",
                        lambda c: any(a <= clock.now < b for a, b in shown.get(c, [])), raising=False)
    monkeypatch.setattr(xbmc, "getInfoLabel", lambda name: labels.get(name, ""), raising=False)
    monkeypatch.setattr(xbmc.Player, "script", [])
    Directory.builtins.clear()
    return clock, shown, labels


def test_the_list_isnt_reloaded_while_the_video_is_still_closing(screen):
    clock, shown, _ = screen
    shown["Window.IsActive(fullscreenvideo)"] = [(0, 2)]
    assert following._back_at_list(10.0, Monitor(clock)) and clock.now == 2.0
    clock.now = 0
    shown["Window.IsActive(fullscreenvideo)"] = [(0, 99)]
    assert not following._back_at_list(10.0, Monitor(clock)) and clock.now == 10.0     # never closed
    clock.now = 0
    assert not following._back_at_list(10.0, Monitor(clock, abort_at=1))               # Kodi closing
    following.refresh_when_back(Monitor(clock, abort_at=1), clock=clock)
    assert Directory.builtins == []


def test_closing_kodi_while_waiting_to_reload(screen):
    clock, _, _ = screen
    monitor = Monitor(clock, abort_at=1.0)
    monitor.saved = []
    following.refresh_when_back(monitor, clock=clock)
    assert Directory.builtins == []


def test_waiting_for_the_reload_itself(screen):
    clock, shown, _ = screen
    shown["Container.IsUpdating"] = [(0.5, 2.0)]
    assert following._wait_for_reload(Monitor(clock)) and 2.0 <= clock.now < 2.2
    clock.now = 0
    assert not following._wait_for_reload(Monitor(clock, abort_at=0.3))                # before it starts
    clock.now = 0
    assert not following._wait_for_reload(Monitor(clock, abort_at=1.0))                # while it rebuilds


# -- what's played, and Kodi's own resume point ------------------------------------------------------------
def test_kodis_own_resume_point(monkeypatch):
    import xbmc
    asked = []

    def answer(text):
        monkeypatch.setattr(xbmc, "executeJSONRPC", lambda request: asked.append(json.loads(request)) or text)
    answer('{"result": {"filedetails": {"resume": {"position": 90, "total": 6000}}}}')
    assert playback.kodi_resume("plugin://x") == 90
    answer("not json")
    assert playback.kodi_resume("plugin://x") == 0 and not playback.clear_kodi_resume("plugin://x")
    answer('{"result": "OK"}')
    assert playback.clear_kodi_resume("plugin://x")
    assert asked[-1]["method"] == "Files.SetFileDetails" and asked[-1]["params"]["resume"] == {"position": 0, "total": 0}


def test_the_made_up_film_for_window_tests_is_never_sent_to_trakt():
    target = playback.Target.sample()
    follower = following.Follower(context.App(), target, "plugin://x")
    assert follower._scrobble("start", 1.0) is False
