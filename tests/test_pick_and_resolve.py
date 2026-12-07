# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Release 3, stage 2: every way choosing and starting a source can go (Auto Play, Source Select, the caching
assistant, sources that fail), fixed before pick_and_resolve was split up."""

import pytest

from conftest import FakeAddon, FakeDialog
from resources.lib import caching, playback, windows
from resources.lib.premiumize import PremiumizeError
from test_sources import store  # noqa: F401  (fixture)


def torrent(name, debrid="cached"):
    return {"release_title": name, "quality": "1080p", "type": "torrent", "hash": name.lower(), "debrid": debrid,
            "size": 1000, "provider": "p"}


READY_A, READY_B, READY_C = torrent("A"), torrent("B"), torrent("C")
NOT_CACHED = torrent("U", debrid="uncached")


class Target:
    media = "movie"
    season = episode = None


@pytest.fixture
def stage(store, monkeypatch):
    """Source Select, the assistant's question and Premiumize, all played by stand-ins.

    links: which sources give a link. picks: what you choose in Source Select, in turn. answers: your answers
    to the assistant's question, in turn. Everything they were asked is recorded in `seen`."""
    seen = {"picks": 0, "asked": [], "waited": [], "background": [], "resolved": [], "choosers": []}
    links = {}
    picks, answers, wait_links = [], [], []

    class App:
        pass
    app = App()
    app.store = store

    class Chooser(windows.Chooser):
        def __init__(self, *args):
            super().__init__(*args)
            seen["choosers"].append(self)

        def visible(self):          # in the order given, so each test sets what's above and below
            return list(self.all)

    def choose_source(chooser):
        seen["picks"] += 1
        return picks.pop(0) if picks else None

    def ask(source, nothing_ready=False):
        seen["asked"].append((source["release_title"], nothing_ready))
        return answers.pop(0) if answers else caching.CANCEL

    def resolve_link(app, target, source):
        seen["resolved"].append(source["release_title"])
        if source["release_title"] in links:
            return links[source["release_title"]]
        raise PremiumizeError("failed", "no link")

    def wait(app, source, title, resolve):
        seen["waited"].append((source["release_title"], title))
        return resolve(source) if wait_links.pop(0) else None

    monkeypatch.setattr(windows, "Chooser", Chooser)
    monkeypatch.setattr(windows, "choose_source", choose_source)
    monkeypatch.setattr(caching, "ask", ask)
    monkeypatch.setattr(caching, "wait", wait)
    monkeypatch.setattr(caching, "background", lambda app, source, title: seen["background"].append(
        source["release_title"]))
    monkeypatch.setattr(playback, "resolve_link", resolve_link)
    FakeAddon.settings.update({"play.movies": playback.SOURCE_SELECT, "play.attempts": 3, "premiumize.assist": True,
                               "filter.preset": 4, "sources.hide_uncached": False})

    def run(results):
        return playback.pick_and_resolve(app, Target(), ({}, "Film (2024)", "2024", "p.jpg", "f.jpg", results))
    return run, seen, links, picks, answers, wait_links


def notifications():
    return [message for kind, message in FakeDialog.shown if kind == "notification"]


# -- Auto Play --------------------------------------------------------------------------------------------------
def test_auto_play_plays_the_first_that_works(stage):
    run, seen, links, *_ = stage
    FakeAddon.settings["play.movies"] = playback.AUTO_PLAY
    links["B"] = "https://dl/b"
    assert run([READY_A, READY_B, READY_C]) == (READY_B, "https://dl/b")
    assert seen["resolved"] == ["A", "B"] and seen["picks"] == 0
    assert FakeDialog.shown.count(("progress", "")) == 1                 # one "Getting link" box, reused


def test_auto_play_gives_up_after_the_attempts_then_opens_source_select(stage):
    run, seen, links, picks, *_ = stage
    FakeAddon.settings.update({"play.movies": playback.AUTO_PLAY, "play.attempts": 2})
    links["C"] = "https://dl/c"
    picks.append(READY_C)
    assert run([READY_A, READY_B, READY_C]) == (READY_C, "https://dl/c")
    assert seen["resolved"] == ["A", "B", "C"]
    assert notifications() == ["None of the best sources would play. Choose one instead."]


# -- Source Select ----------------------------------------------------------------------------------------------
def test_a_source_that_fails_moves_down_the_list(stage):
    run, seen, links, picks, *_ = stage
    links["C"] = "https://dl/c"
    picks.append(READY_B)
    assert run([READY_A, READY_B, READY_C]) == (READY_C, "https://dl/c")
    assert seen["resolved"] == ["B", "C"]                                 # never back up to A


def test_when_nothing_below_works_you_choose_again(stage):
    run, seen, links, picks, *_ = stage
    links["A"] = "https://dl/a"
    picks.extend([READY_C, READY_A])
    assert run([READY_A, READY_B, READY_C]) == (READY_A, "https://dl/a")
    assert seen["picks"] == 2
    assert notifications() == ["That source wouldn't play. Choose another."]


def test_search_again_and_backing_out(stage):
    run, seen, _, picks, *_ = stage
    picks.append(windows.SEARCH_AGAIN)
    assert run([READY_A]) == (windows.SEARCH_AGAIN, None)
    assert run([READY_A]) == (None, None)                                 # Back: nothing picked
    chooser = seen["choosers"][0]
    assert (chooser.title, chooser.meta, chooser.poster, chooser.fanart) == ("Film (2024)", "2024", "p.jpg", "f.jpg")
    assert set(chooser.actions) == {"filter", "sort"}


def test_not_cached_with_the_assistant_off(stage):
    run, seen, links, picks, *_ = stage
    FakeAddon.settings["premiumize.assist"] = False
    links["B"] = "https://dl/b"
    picks.append(NOT_CACHED)
    assert run([NOT_CACHED, READY_B]) == (READY_B, "https://dl/b")         # the next ready one, saying so
    assert seen["asked"] == [] and notifications() == ["Not cached on Premiumize: playing the next ready source"]
    FakeDialog.shown.clear()
    picks.append(NOT_CACHED)
    assert run([READY_B, NOT_CACHED]) == (None, None)                     # none ready below: choose again
    assert notifications() == ["Not cached on Premiumize, and none below it is ready. Choose another."]


# -- the caching assistant in Source Select -----------------------------------------------------------------
def test_download_and_wait(stage):
    run, seen, links, picks, answers, wait_links = stage
    links["U"] = "https://dl/u"
    picks.append(NOT_CACHED)
    answers.append(caching.WAIT)
    wait_links.append(True)
    assert run([READY_A, NOT_CACHED]) == (NOT_CACHED, "https://dl/u")
    assert seen["asked"] == [("U", False)] and seen["waited"] == [("U", "Film (2024)")]


def test_a_wait_that_ends_without_a_link_goes_back_to_source_select(stage):
    run, seen, links, picks, answers, wait_links = stage
    links["A"] = "https://dl/a"
    picks.extend([NOT_CACHED, READY_A])
    answers.append(caching.WAIT)
    wait_links.append(False)
    assert run([READY_A, NOT_CACHED]) == (READY_A, "https://dl/a")
    assert seen["picks"] == 2


def test_download_in_the_background_or_cancel(stage):
    run, seen, _, picks, answers, _ = stage
    picks.append(NOT_CACHED)
    answers.append(caching.BACKGROUND)
    assert run([READY_A, NOT_CACHED]) == (None, None)
    assert seen["background"] == ["U"]
    picks.append(NOT_CACHED)
    answers.append(caching.CANCEL)                                        # back to Source Select, then Back
    assert run([READY_A, NOT_CACHED]) == (None, None)
    assert seen["picks"] == 3 and seen["background"] == ["U"] and seen["resolved"] == []


# -- when nothing is ready at all ---------------------------------------------------------------------------
def test_nothing_ready_offers_the_best_one_first(stage):
    run, seen, links, picks, answers, wait_links = stage
    links["U"] = "https://dl/u"
    answers.append(caching.WAIT)
    wait_links.append(True)
    assert run([NOT_CACHED]) == (NOT_CACHED, "https://dl/u")
    assert seen["asked"] == [("U", True)] and seen["picks"] == 0
    answers.append(caching.BACKGROUND)
    assert run([NOT_CACHED]) == (None, None) and seen["background"] == ["U"] and seen["picks"] == 0


def test_nothing_ready_and_the_wait_fails_carries_on(stage):
    run, seen, _, picks, answers, wait_links = stage
    answers.append(caching.WAIT)
    wait_links.append(False)
    assert run([NOT_CACHED]) == (None, None)
    assert seen["picks"] == 1                                             # on to Source Select, as with Cancel


def test_a_premiumize_refusal_is_passed_on(stage, monkeypatch):
    """No sign-in, or one Premiumize refuses: no other source would do better, so play() explains."""
    run, seen, links, picks, *_ = stage
    picks.append(READY_A)
    tried = []

    def refused(app, target, source):
        tried.append(source["release_title"])
        raise PremiumizeError("bad_key")
    monkeypatch.setattr(playback, "resolve_link", refused)
    with pytest.raises(PremiumizeError):
        run([READY_A, READY_B])
    assert tried == ["A"]                                                  # B isn't tried
