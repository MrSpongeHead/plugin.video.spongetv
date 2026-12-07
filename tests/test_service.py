# SPDX-License-Identifier: GPL-3.0-or-later
"""The background service checks API keys you change in Settings."""

from conftest import FakeAddon, FakeDialog
from resources.lib import service
from resources.lib.database import Store
from resources.lib.http import HttpError


class FakeHttp:
    def __init__(self, reachable=True):
        self.reachable = reachable
        self.calls = 0

    def get_json(self, url, params=None, headers=None):
        self.calls += 1
        if not self.reachable:
            raise HttpError("offline")
        if params.get("api_key") == "good" or params.get("apikey") == "good":
            return {}
        raise HttpError("Invalid", 401)


def test_changed_keys_are_checked_once(tmp_path):
    store = Store(str(tmp_path / "s.db"))
    http = FakeHttp()
    FakeAddon.settings.update({"tmdb.api_key": "good", "fanart.api_key": "bad"})
    service.check_changed_keys(store, http)
    assert ("notification", "TMDB key accepted") in FakeDialog.shown
    assert ("notification", "Fanart.tv didn't accept that key. Check it and try again.") in FakeDialog.shown
    calls = http.calls
    service.check_changed_keys(store, http)  # nothing changed: no new checks
    assert http.calls == calls


def test_unreachable_service_is_checked_again_later(tmp_path):
    store = Store(str(tmp_path / "s.db"))
    FakeAddon.settings["omdb.api_key"] = "good"
    service.check_changed_keys(store, FakeHttp(reachable=False))
    assert FakeDialog.shown == []
    service.check_changed_keys(store, FakeHttp())
    assert ("notification", "OMDb key accepted") in FakeDialog.shown


def test_service_starts_and_stops():
    service.run()  # the stand-in Monitor reports Kodi closing straight away


# -- Release 3, stage 1: the service's timetable, run on a pretend clock ---------------------------------------
import pytest  # noqa: E402

from resources.lib import kodi  # noqa: E402


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def timetable(monkeypatch):
    """Runs service.run for a set number of seconds, ticking the pretend clock, and records what ran when."""
    clock = Clock()
    ran = []
    playing = {"now": False}
    start = clock.now

    def note(name):
        return lambda *args, **kwargs: ran.append((name, round(clock.now - start)))
    monkeypatch.setattr(service, "follow_downloads", note("downloads"))
    monkeypatch.setattr(service, "tidy_premiumize", note("pm_tidy"))
    monkeypatch.setattr(service, "tidy", note("maintenance"))
    monkeypatch.setattr(service, "check_packages", note("packages"))
    monkeypatch.setattr(service, "sync_once", lambda: (ran.append(("sync", round(clock.now - start))), True)[1])

    def premiumize(store, http, now, refresh_only=False):
        ran.append(("pm_refresh" if refresh_only else "pm_daily", round(clock.now - start)))
    monkeypatch.setattr(service, "check_premiumize", premiumize)
    monkeypatch.setattr(service, "_account_status", lambda: None)

    class Player:
        def isPlaying(self):
            return playing["now"]
    monkeypatch.setattr(service.xbmc, "Player", Player)

    def run_for(seconds, during=None):
        end = clock.now + seconds

        def waiting(self, timeout=-1):
            clock.now += timeout
            if during:
                during(round(clock.now - start))
            return clock.now >= end
        monkeypatch.setattr(service.Monitor, "abortRequested", lambda self: clock.now >= end)
        monkeypatch.setattr(service.Monitor, "waitForAbort", waiting)
        service.run(clock=clock)
    FakeAddon.settings["trakt.sync_minutes"] = 15
    return run_for, ran, playing


def _times(ran, name):
    return [at for what, at in ran if what == name]


def test_what_runs_when(timetable):
    run_for, ran, _ = timetable
    run_for(2 * 3600)
    assert _times(ran, "maintenance")[:3] == [0, 900, 1800]             # every 15 minutes, from the start
    assert _times(ran, "pm_refresh") == [20]                            # once, soon after start
    assert _times(ran, "downloads")[:3] == [20, 80, 140]                # every minute
    assert _times(ran, "packages") == [300, 3900]                       # 5 minutes in, then hourly
    assert _times(ran, "pm_daily") == [300, 3900]
    assert _times(ran, "pm_tidy") == [300, 3900]
    assert _times(ran, "sync")[:2] == [30, 930]                         # 30 seconds in, then every 15 minutes
    assert kodi.ALWAYS_FRESH is True


def test_nothing_heavy_runs_during_playback(timetable):
    run_for, ran, playing = timetable
    playing["now"] = True

    def stops(at):
        if at == 1800:
            playing["now"] = False
    run_for(1900, during=stops)
    before = {what for what, at in ran if at < 1800}
    assert before == {"downloads"}                                      # only the light download check
    after = {what for what, at in ran if at >= 1800}
    assert {"maintenance", "pm_refresh", "packages", "sync"} <= after    # all catch up once it stops


def test_something_watched_brings_the_sync_forward(timetable):
    from xbmcgui import Window
    run_for, ran, _ = timetable

    def watched(at):
        if at == 100:
            Window(10000).setProperty("spongetv.sync_soon", "1")
    run_for(400, during=watched)
    assert _times(ran, "sync")[:2] == [30, 110]                         # 5 seconds later: the next tick
    assert Window(10000).getProperty("spongetv.sync_soon") == ""


def test_a_failing_job_never_stops_the_service(timetable, monkeypatch):
    run_for, ran, _ = timetable

    def broken(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(service, "sync_once", broken)
    monkeypatch.setattr(service, "check_premiumize", broken)
    monkeypatch.setattr(service, "tidy", broken)
    errors = []
    monkeypatch.setattr(kodi, "log_error", errors.append)
    run_for(3600)
    assert _times(ran, "downloads")[-1] >= 3500                         # still running an hour later
    assert any("Sync failed unexpectedly" in e for e in errors)
    assert any("Maintenance failed" in e for e in errors)
    assert any("Premiumize check failed" in e for e in errors)


def test_a_failed_sync_backs_off(timetable, monkeypatch):
    run_for, ran, _ = timetable
    calls = []
    monkeypatch.setattr(service, "sync_once", lambda: (calls.append(1), False)[1])
    run_for(6000)
    assert len(calls) == 3                                              # at 30 s, then 30 and 60 minutes after each


def test_settings_changes_and_waking(monkeypatch):
    clock = Clock()
    scheduler = service.Scheduler(15, clock())
    monkeypatch.setattr(service, "_account_status", lambda: None)
    monkeypatch.setattr(service, "check_changed_keys", lambda store, http: None)
    monitor = service.Monitor(scheduler, clock)
    clock.now += 600
    scheduler.finished(clock(), ok=True)                                # next sync in 15 minutes
    monitor.onSettingsChanged()                                         # nothing about Trakt changed
    assert scheduler.next_sync == clock() + 900
    FakeAddon.settings["trakt.username"] = "someone else"
    monitor.onSettingsChanged()
    assert scheduler.next_sync == clock() + 5                           # signed in as someone else: sync now
    scheduler.finished(clock(), ok=True)
    monitor.onNotification("xbmc", "System.OnWake", "{}")
    assert scheduler.next_sync == clock() + 30                          # woke from sleep: catch up shortly


def test_trakt_state_reads_a_damaged_token_as_signed_out():
    FakeAddon.settings.update({"trakt.token": "{not json", "trakt.client_id": "id", "trakt.username": "me"})
    assert service.trakt_state() == ("id", "me", False)
    FakeAddon.settings["trakt.token"] = '{"refresh_token": "r"}'
    assert service.trakt_state() == ("id", "me", True)


def test_package_updates_installed_by_themselves(tmp_path, monkeypatch):
    from test_sources import FakeHttp as Web, test_package
    from resources.lib.packages import Packages
    monkeypatch.setattr(kodi, "PROFILE", str(tmp_path))
    store = Store(str(tmp_path / "s.db"))
    web = Web({"https://x/meta.json": '{"name": "Demo", "author": "me", "version": "1.1.0"}'})
    Packages(store, str(tmp_path), web).install(test_package(remote_meta="https://x/meta.json",
                                                             update_directory="https://x/zips/"))
    assert service.check_packages(store, web, 10 ** 6, mode=service.UPDATES_INSTALL) == []   # the zip is missing
    assert not any("updated" in m for k, m in FakeDialog.shown)
    store.close()


def test_premiumize_jobs_never_stop_the_service(monkeypatch, tmp_path):
    from resources.lib import caching
    errors = []
    monkeypatch.setattr(kodi, "log_error", errors.append)

    def broken(*args):
        raise RuntimeError("unreachable")
    monkeypatch.setattr(caching, "follow", broken)
    monkeypatch.setattr(caching, "daily_tidy", broken)
    service.follow_downloads(0)                                         # nothing downloading: not even asked
    assert errors == []
    from resources.lib.context import App
    app = App()
    app.store.download_add("t1", "Film", "Film.2024.1080p", "background")
    app.store.close()
    service.follow_downloads(0)                                         # one downloading: Premiumize fails
    service.tidy_premiumize(0)
    assert errors == ["Couldn't check Premiumize downloads: unreachable", "Premiumize tidy-up failed: unreachable"]


def test_maintenance_keeps_the_cache_within_its_size(tmp_path):
    store = Store(str(tmp_path / "s.db"))
    FakeAddon.settings["cache.size_mb"] = 0                             # never below 10 MB
    calls = []
    store.cache_tidy = calls.append
    store.resume_tidy = lambda: calls.append("resume")
    service.tidy(store)
    assert calls == [10 * service.MB, "resume"]
