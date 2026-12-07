# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Release 3, stage 2: every way finding sources can go, fixed before the function was split up."""

import pytest

from conftest import FakeAddon, FakeDialog
from resources.lib import choose
from resources.lib.http import HttpError
from resources.lib.premiumize import PremiumizeError
from resources.lib.sources import request_key
from test_sources import src, store  # noqa: F401  (fixture)

REQUEST = {"media": "movie", "tmdb_id": 7, "title": "Film", "year": 2024, "imdb": "tt1"}
PREPARED = (REQUEST, "Film (2024)", "2024", "poster.jpg", "fan.jpg")


class Manager:
    def __init__(self, providers):
        self._providers = providers
        self.recorded = []

    def providers(self, enabled_only=True):
        return list(self._providers)

    def record_result(self, *args):
        self.recorded.append(args)


class FakeSearch:
    made = []

    def __init__(self, providers, request, **kwargs):
        self.providers, self.request, self.kwargs = providers, request, kwargs
        self.checked = False
        FakeSearch.made.append(self)

    def start(self):
        return self

    def check_new(self):
        self.checked = True

    def results(self):
        return [src("A.1080p", 3000, debrid="cached"), src("B.720p")] if self.providers else []


class Premiumize:
    ready = False


class App:
    def __init__(self, store):
        self.store = store
        self.premiumize = Premiumize()


@pytest.fixture
def finding(store, monkeypatch):
    """find_sources with stand-ins for the providers, the search and the search window."""
    FakeSearch.made = []
    manager = Manager([{"package": "P", "kind": "torrent", "name": "p", "language": "en"}])
    outcome = {"window": "done", "checker": None}
    monkeypatch.setattr(choose, "packages", lambda app: manager)
    monkeypatch.setattr(choose, "Search", FakeSearch)
    monkeypatch.setattr(choose, "_checker", lambda app: outcome["checker"])
    monkeypatch.setattr(choose, "_host_lists", lambda app: ([], []))
    monkeypatch.setattr(choose.windows, "run_search", lambda search, title, fanart, early: outcome["window"])
    FakeAddon.settings.update({"sources.cache_hours": 3, "sources.timeout": 2, "premiumize.cloud": True})
    return App(store), manager, outcome


def find(app, fresh=False):
    return choose.find_sources(app, {"media": "movie", "tmdb_id": 7}, PREPARED, fresh=fresh)


def test_a_search_saves_its_results(finding):
    app, manager, _ = finding
    found = find(app)
    request, title, meta, poster, fanart, results = found[:6]
    assert (title, poster, fanart) == ("Film (2024)", "poster.jpg", "fan.jpg")
    assert [s["release_title"] for s in results] == ["A.1080p", "B.720p"]
    search = FakeSearch.made[0]
    assert search.checked and search.kwargs["timeout"] == 5                 # never under 5 seconds
    assert [s["release_title"] for s in app.store.cache_get(request_key(REQUEST))] == ["A.1080p", "B.720p"]
    search.kwargs["record"]({"package": "P", "kind": "torrent", "name": "p"}, "ok", 2)
    search.kwargs["record"]({"kind": "cloud"}, "ok", 1)                     # the cloud isn't a package
    assert manager.recorded == [("P", "torrent", "p", "ok", 2)]


def test_saved_results_are_used_and_checked_again(finding):
    app, _, outcome = finding
    old = src("Film.2024.HDCAM.1080p")
    old["quality"] = "1080p"                                                # saved by an older version
    cloud = dict(src("Mine.1080p"), debrid="cloud")
    app.store.cache_set(request_key(REQUEST), [old, cloud], 3600)
    checked = []
    outcome["checker"] = checked.append
    results = find(app)[5]
    assert FakeSearch.made == []                                            # no new search
    assert results[0]["quality"] == "CAM"
    assert [[s["release_title"] for s in batch] for batch in checked] == [["Film.2024.HDCAM.1080p"]]


def test_a_premiumize_problem_checking_saved_results_still_offers_them(finding):
    app, _, outcome = finding
    app.store.cache_set(request_key(REQUEST), [src("A.1080p")], 3600)

    def refused(sources):
        raise PremiumizeError("unreachable")
    outcome["checker"] = refused
    assert len(find(app)[5]) == 1


def test_search_again_forgets_what_was_found(finding):
    app, _, _ = finding
    app.store.cache_set(request_key(REQUEST), [src("Old.1080p")], 3600)
    results = find(app, fresh=True)[5]
    assert [s["release_title"] for s in results] == ["A.1080p", "B.720p"]


def test_results_are_not_saved_when_switched_off(finding):
    app, _, _ = finding
    FakeAddon.settings["sources.cache_hours"] = 0
    find(app)
    assert app.store.cache_get(request_key(REQUEST)) is None
    find(app)
    assert len(FakeSearch.made) == 2


def test_the_cloud_is_searched_when_signed_in(finding):
    app, _, _ = finding
    app.premiumize.ready = True
    find(app)
    assert FakeSearch.made[0].providers[-1] is choose.CLOUD_PROVIDER
    FakeAddon.settings["premiumize.cloud"] = False
    find(app, fresh=True)
    assert choose.CLOUD_PROVIDER not in FakeSearch.made[1].providers


def test_when_nothing_can_be_found(finding, monkeypatch):
    app, manager, outcome = finding
    outcome["window"] = "cancelled"
    assert find(app) is None and FakeDialog.shown == []                     # you cancelled: nothing to say
    outcome["window"] = "done"
    manager._providers = []
    assert find(app) is None
    assert FakeDialog.shown == [("notification", "No providers are installed and turned on. Add some in Tools, "
                                                 "Providers and sources.")]
    FakeDialog.shown.clear()
    app.premiumize.ready = True                                             # only the cloud, which finds nothing
    monkeypatch.setattr(FakeSearch, "results", lambda self: [])
    assert find(app) is None and FakeDialog.shown == [("notification", "No sources found")]
    assert FakeSearch.made[-1].providers == [choose.CLOUD_PROVIDER]


def test_tmdb_unreachable(finding, monkeypatch):
    app, _, _ = finding

    def unreachable(app, params):
        raise HttpError("down")
    monkeypatch.setattr(choose, "_request_for", unreachable)
    assert choose.find_sources(app, {"media": "movie", "tmdb_id": 7}) is None
    assert FakeDialog.shown == [("notification", "Couldn't reach TMDB. Check your connection and try again.")]
