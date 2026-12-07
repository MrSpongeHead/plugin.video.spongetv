# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Release 3, stage 1: the search window and Source Select, driven by remote presses, without a skin engine."""

import pytest

from conftest import FakeAddon, FakeDialog, FakeProgress
from resources.lib import ranking, windows
from resources.lib.sources import EarlyStop
from test_sources import src

EARLY = EarlyStop(True, "1080p", 5)


class FakeSearch:
    """Search.status() over time: each call returns the next of `found` (how many found so far)."""

    def __init__(self, found, finished_after=None, checking=0):
        self.found = list(found)
        self.finished_after = finished_after if finished_after is not None else len(found)
        self.calls = 0
        self.checking = checking
        self.stopped = self.cancelled = False

    def status(self):
        self.calls += 1
        found = self.found[min(self.calls, len(self.found)) - 1]
        return {"elapsed": self.calls, "total": 4, "done": min(self.calls, 4), "found": found,
                "counts": {"4K": 0, "1080p": found, "720p": 0, "Other": 0}, "early": None, "searching": [],
                "finished": self.calls >= self.finished_after, "checking": self.checking}

    def stop_now(self):
        self.stopped = True

    def cancel(self):
        self.cancelled = True


class Monitor:
    def __init__(self, polls=1000):
        self.polls = polls

    def abortRequested(self):
        return False

    def waitForAbort(self, seconds=0):
        self.polls -= 1
        return self.polls <= 0


class Control:
    def __init__(self):
        self.items, self.position, self.percent = [], 0, None

    def setPercent(self, percent):
        self.percent = percent

    def reset(self):
        self.items = []

    def addItems(self, items):
        self.items.extend(items)

    def getSelectedPosition(self):
        return self.position


def kodi_window(cls, **attributes):
    """An instance of one of SpongeTV's window classes, with Kodi's side of it played by plain Python."""
    window = cls.__new__(cls)
    window.properties, window.controls, window.focus, window.closed, window.shown_ = {}, {}, 0, False, False
    window.setProperty = window.properties.__setitem__
    window.getControl = lambda control_id: window.controls.setdefault(control_id, Control())
    window.getFocusId = lambda: window.focus
    window.setFocusId = lambda control_id: setattr(window, "focus", control_id)
    window.show = lambda: setattr(window, "shown_", True)
    window.close = lambda: setattr(window, "closed", True)
    window.__dict__.update(attributes)
    return window


class Action:
    def __init__(self, action_id):
        self.action_id = action_id

    def getId(self):
        return self.action_id


# -- the search window -----------------------------------------------------------------------------------
@pytest.fixture
def search_window(monkeypatch):
    """Replaces the skin's search window; `press` says what you press, and when (which poll)."""
    made = []
    press = {}
    real = windows.SearchWindow

    class Window:
        def __new__(cls, *args, **kwargs):
            window = kodi_window(real, choose_now=False, cancelled=False, choose_tries=0, polls=0)
            made.append(window)
            return window
    monkeypatch.setattr(windows, "SearchWindow", Window)
    FakeAddon.settings["windows.simple"] = False

    class PressingMonitor(Monitor):
        def waitForAbort(self, seconds=0):
            window = made[-1]
            window.polls += 1
            if press.get(window.polls) == "choose":
                real.onClick(window, 3001)
            elif press.get(window.polls) == "back":
                real.onAction(window, Action(10))
            return super().waitForAbort(seconds)
    return made, press, PressingMonitor


def test_the_search_window_runs_until_the_search_finishes(search_window):
    made, _, monitor = search_window
    search = FakeSearch([0, 2, 5])
    assert windows.run_search(search, "Film", "fan.jpg", EARLY, monitor()) == "done"
    window = made[0]
    assert window.shown_ and window.closed and window.properties["fanart"] == "fan.jpg"
    assert window.properties["choose_label"] == "Choose from 5" and window.controls[3100].percent == 75
    assert window.focus == 3001                                   # once there's something, Choose has the focus


def test_choosing_early_or_cancelling(search_window):
    made, press, monitor = search_window
    press[2] = "choose"
    search = FakeSearch([1, 2, 3, 4], finished_after=99)
    assert windows.run_search(search, "Film", "", EARLY, monitor()) == "chosen" and search.stopped
    press.clear()
    press[1] = "back"
    search = FakeSearch([0, 0, 0], finished_after=99)
    assert windows.run_search(search, "Film", "", EARLY, monitor()) == "cancelled" and search.cancelled


def test_the_window_waits_a_little_for_premiumize_after_the_search(search_window, monkeypatch):
    made, _, monitor = search_window
    clock = {"now": 100.0}
    monkeypatch.setattr(windows.time, "monotonic", lambda: clock["now"])

    class Ticking(monitor):
        def waitForAbort(self, seconds=0):
            clock["now"] += 1
            return super().waitForAbort(seconds)
    search = FakeSearch([3], finished_after=1, checking=3)        # finished, but Premiumize hasn't answered
    windows.run_search(search, "Film", "", EARLY, Ticking())
    assert search.calls == windows.CHECK_GRACE + 2                # stays for the grace period, then closes


def test_remote_presses_in_the_search_window():
    window = kodi_window(windows.SearchWindow, choose_now=False, cancelled=False)
    windows.SearchWindow.onClick(window, 3001)
    assert window.choose_now
    windows.SearchWindow.onAction(window, Action(117))            # the context menu button does nothing here
    assert not window.cancelled
    windows.SearchWindow.onAction(window, Action(92))             # Back
    assert window.cancelled
    window = kodi_window(windows.SearchWindow, choose_now=False, cancelled=False)
    windows.SearchWindow.onClick(window, 3002)
    assert window.cancelled and not window.choose_now


def test_without_a_skin_window_the_simple_progress_is_used():
    FakeAddon.settings["windows.simple"] = False                  # the stand-in skin engine can't open it
    assert windows.run_search(FakeSearch([0, 3]), "Film", "", EARLY, Monitor()) == "done"
    assert ("progress", "Film") in FakeDialog.shown


def test_cancelling_the_simple_progress(monkeypatch):
    FakeAddon.settings["windows.simple"] = True
    monkeypatch.setattr(FakeProgress, "cancel_after", 1)
    search = FakeSearch([2, 2, 2], finished_after=99)
    assert windows.run_search(search, "Film", "", EARLY, Monitor()) == "chosen" and search.stopped
    search = FakeSearch([0, 0, 0], finished_after=99)
    assert windows.run_search(search, "Film", "", EARLY, Monitor()) == "cancelled" and search.cancelled


# -- Source Select ---------------------------------------------------------------------------------------
def chooser(filter_changes=False, sort_changes=False):
    sources = [src("A.1080p", 4000, debrid="cached"), src("B.1080p", 3000, debrid="cached"), src("C.720p", 2000)]
    calls = []
    rules = {"name": "Everything"}

    def change_filter():
        calls.append("filter")
        if filter_changes:
            rules["name"] = "1080p"
        return filter_changes

    def filter_rules():
        if rules["name"] == "1080p":
            return "1080p", ranking.PRESETS[ranking.PRESET_1080P]
        return "Everything", ranking.PRESETS[ranking.PRESET_EVERYTHING]
    return windows.Chooser(sources, "movie", "Film (2024)", "2024 · 2h", "poster.jpg", "fan.jpg", filter_rules,
                           lambda: ranking.DEFAULT_RULES,
                           {"filter": change_filter, "sort": lambda: calls.append("sort") or sort_changes}), calls


def select_window(the_chooser):
    window = kodi_window(windows.SourceSelectWindow, chooser=the_chooser, choice=None, shown=[])
    windows.SourceSelectWindow.onInit(window)
    return window


def test_source_select_fills_its_list():
    window = select_window(chooser()[0])
    assert window.properties["heading"] == "Choose a source" and window.properties["poster"] == "poster.jpg"
    assert window.properties["filter_label"].endswith("Everything")
    assert window.properties["subheading"].startswith("Film (2024) · 3 sources")
    assert len(window.controls[1000].items) == 3 and window.focus == 1000


def test_picking_a_source_or_play_best():
    window = select_window(chooser()[0])
    window.controls[1000].position = 1
    windows.SourceSelectWindow.onClick(window, 1000)
    assert window.choice is window.shown[1] and window.closed
    window = select_window(chooser()[0])
    windows.SourceSelectWindow.onClick(window, 2001)
    assert window.choice is window.shown[0]


def test_filter_and_sort_buttons_refill_only_when_something_changed():
    the_chooser, calls = chooser(filter_changes=True)
    window = select_window(the_chooser)
    windows.SourceSelectWindow.onClick(window, 2002)
    assert calls == ["filter"] and len(window.shown) == 2           # the 720p one is now hidden
    assert window.properties["subheading"].endswith("· 1 hidden")
    windows.SourceSelectWindow.onClick(window, 2003)                # sort: nothing changed
    assert calls == ["filter", "sort"] and len(window.controls[1000].items) == 2


def test_nothing_shown_focuses_the_filter_button():
    the_chooser, _ = chooser()
    the_chooser.all = []
    window = select_window(the_chooser)
    assert window.focus == 2002
    windows.SourceSelectWindow.onClick(window, 1000)                # nothing to pick: nothing happens
    windows.SourceSelectWindow.onClick(window, 2001)
    assert window.choice is None and not window.closed


def test_the_context_menu_and_info():
    window = select_window(chooser()[0])
    FakeDialog.script = [3]                                         # "Why is this here?"
    windows.SourceSelectWindow.onAction(window, Action(117))
    assert FakeDialog.menus[-1][-1] == "Why is this source here?"
    assert any(kind == "textviewer" and "number 1 of 3" in text for kind, text in FakeDialog.shown)
    FakeDialog.script = [2]                                         # Search again
    windows.SourceSelectWindow.onAction(window, Action(117))
    assert window.choice == windows.SEARCH_AGAIN and window.closed
    window = select_window(chooser()[0])
    window.focus = 2002                                             # on a button: no "Why" in the menu
    FakeDialog.script = [-1]
    windows.SourceSelectWindow.onAction(window, Action(117))
    assert len(FakeDialog.menus[-1]) == 3
    window.focus, window.controls[1000].position = 1000, 2
    windows.SourceSelectWindow.onAction(window, Action(11))         # Info on a source
    assert "number 3 of 3" in FakeDialog.shown[-1][1]
    windows.SourceSelectWindow.onAction(window, Action(10))         # Back
    assert window.closed and window.choice is None


def test_the_context_menu_filter_and_sort():
    the_chooser, calls = chooser(filter_changes=True, sort_changes=True)
    window = select_window(the_chooser)
    FakeDialog.script = [0, 1]
    windows.SourceSelectWindow.onAction(window, Action(117))
    windows.SourceSelectWindow.onAction(window, Action(117))
    assert calls == ["filter", "sort"] and len(window.shown) == 2


def test_the_simple_source_list():
    FakeAddon.settings["windows.simple"] = True
    the_chooser, calls = chooser()
    FakeDialog.script = [0, 0, 0, 1, 2]           # Filter and sort > Filter, then > Sort, then the second source
    assert windows.choose_source(the_chooser) is the_chooser.visible()[1]
    assert calls == ["filter", "sort"]
    FakeDialog.script = [0, 2]                    # Filter and sort > Search again
    assert windows.choose_source(the_chooser) == windows.SEARCH_AGAIN
    FakeDialog.script = [-1]
    assert windows.choose_source(the_chooser) is None


def test_source_select_falls_back_when_the_skin_window_fails():
    FakeAddon.settings["windows.simple"] = False
    FakeDialog.script = [1]
    the_chooser, _ = chooser()
    assert windows.choose_source(the_chooser) is the_chooser.visible()[0]
