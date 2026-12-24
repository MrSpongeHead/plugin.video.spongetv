# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Smart Play, Playing Next and Still Watching."""

import pytest

from conftest import FakeAddon, FakeDialog
from resources.lib import context, following, playback, smartplay
from test_menus import PAST, FUTURE
from test_playback import premiumize  # noqa: F401  (fixture)
from test_sources import with_test_provider, tmdb  # noqa: F401  (fixtures)

SEASON_1 = {"episodes": [{"id": 1, "name": "One", "season_number": 1, "episode_number": 1, "air_date": PAST},
                         {"id": 2, "name": "Two", "season_number": 1, "episode_number": 2, "air_date": PAST}]}
SEASON_2 = {"episodes": [{"id": 3, "name": "Three", "season_number": 2, "episode_number": 1, "air_date": PAST},
                         {"id": 4, "name": "Four", "season_number": 2, "episode_number": 2, "air_date": FUTURE}]}


@pytest.fixture
def show(premiumize, tmdb):
    tmdb.seasons[(50, 1)] = SEASON_1
    tmdb.seasons[(50, 2)] = SEASON_2
    FakeAddon.settings.update({"play.next": True, "play.next_seconds": 30, "play.still_watching": 3,
                               "play.episodes": playback.AUTO_PLAY})
    return tmdb


def test_next_episode_crosses_seasons_and_stops_at_unaired(show):
    app = context.App()
    details = app.tmdb.tv(50)
    assert smartplay.next_episode(app, details, 1, 1) == (1, 2)
    assert smartplay.next_episode(app, details, 1, 2) == (2, 1)
    assert smartplay.next_episode(app, details, 2, 1) is None          # S02E02 hasn't aired


class FakePlayer:
    def __init__(self):
        self.stopped = False

    def stop(self):
        self.stopped = True


def target(app, season, episode):
    return playback.Target(app, {"media": "episode", "tmdb_id": 50, "season": season, "episode": episode})


def test_prepares_early_then_card_offers_play_now(show, monkeypatch):
    app = context.App()
    started = []

    def fake_prepare(prepared, should_stop):
        started.append(prepared.target.key)
        prepared.link = "https://dl/next"
        prepared.done.set()
    monkeypatch.setattr(smartplay, "prepare", fake_prepare)
    player = FakePlayer()
    smart = smartplay.SmartPlay(app, target(app, 1, 1), player)
    smart.tick(100, 3000)
    assert started == []                               # too early
    smart.tick(2750, 3000)
    import time
    time.sleep(0.05)
    assert started == ["episode:50:1:2"]
    assert smart.window is None                        # the card waits for the last 30 seconds
    shown = []
    monkeypatch.setattr(smartplay.SmartPlay, "_show_card", lambda self: (shown.append(1), setattr(self, "window", Card())))
    smart.tick(2975, 3000)
    assert shown == [1]
    smart.window.choice = "now"
    smart.tick(2976, 3000)
    assert player.stopped and smart.finish(ended=False).link == "https://dl/next"


def test_credits_from_chapters():
    total = 3000
    # Kodi's Player.Chapters: start,end pairs; the last value is where the last chapter starts
    assert smartplay.credits_left("0.0,40.0,40.0,95.0", "03", "", 100, total) == pytest.approx(150)
    assert smartplay.credits_left("0.0,40.0,40.0,85.0", "03", "", 100, total) is None    # starts too early
    assert smartplay.credits_left("0.0,95.0", "02", "", 100, total) is None              # too few chapters
    assert smartplay.credits_left("0.0,40.0,40.0,99.0,99.0,99.5", "04", "", 100, 100000) is None  # >5 minutes long
    assert smartplay.credits_left("", "", "End Credits", 2900, total) == 100            # named, playing now
    assert smartplay.credits_left("", "", "Opening Credits", 60, total) is None           # opening credits
    assert smartplay.credits_left("x,y", "3", "", 100, total) is None
    assert smartplay.credits_left("0,50,50,95", "3", "", 100, 0) is None


def test_card_shows_when_the_credits_start(show, monkeypatch):
    app = context.App()
    monkeypatch.setattr(smartplay, "prepare", lambda prepared, should_stop: prepared.done.set())
    labels = {"Player.Chapters": "0.0,40.0,40.0,95.0", "Player.ChapterCount": "03", "Player.ChapterName": ""}
    monkeypatch.setattr(smartplay.xbmc, "getInfoLabel", lambda label: labels.get(label, ""), raising=False)
    shown = []
    monkeypatch.setattr(smartplay.SmartPlay, "_show_card", lambda self: (shown.append(1), setattr(self, "window", Card())))
    FakeAddon.settings["play.next_credits"] = True
    FakeAddon.settings["play.credits_delay"] = 0
    smart = smartplay.SmartPlay(app, target(app, 1, 1), FakePlayer())
    smart.tick(2840, 3000)
    assert shown == [] and smart.prepared is not None     # preparing, credits not started yet (150 s left)
    smart.tick(2851, 3000)
    assert shown == [1] and smart.card_total == 149        # the countdown runs from the start of the credits
    # with the default 5-second wait after the credits start
    FakeAddon.settings["play.credits_delay"] = 5
    shown.clear()
    smart = smartplay.SmartPlay(app, target(app, 1, 1), FakePlayer())
    smart.tick(2851, 3000)
    assert shown == []
    smart.tick(2855, 3000)
    assert shown == [1] and smart.card_total == 145
    # found by name: the wait counts from when the credits chapter began, not from each tick
    labels.update({"Player.Chapters": "", "Player.ChapterCount": "", "Player.ChapterName": "End Credits"})
    shown.clear()
    smart = smartplay.SmartPlay(app, target(app, 1, 1), FakePlayer())
    for second in range(2900, 2904):
        smart.tick(second, 3000)
    assert shown == []
    smart.tick(2905, 3000)
    assert shown == [1] and smart.card_total == 95
    labels.update({"Player.Chapters": "0.0,40.0,40.0,95.0", "Player.ChapterCount": "03", "Player.ChapterName": ""})
    # switched off: back to the fixed 30 seconds
    FakeAddon.settings["play.next_credits"] = False
    shown.clear()
    smart = smartplay.SmartPlay(app, target(app, 1, 1), FakePlayer())
    smart.tick(2851, 3000)
    assert shown == []
    smart.tick(2971, 3000)
    assert shown == [1] and smart.card_total == 29
    # very short credits: never later than the setting
    FakeAddon.settings["play.next_credits"] = True
    labels["Player.Chapters"] = "0.0,40.0,40.0,99.9"
    shown.clear()
    smart = smartplay.SmartPlay(app, target(app, 1, 1), FakePlayer())
    smart.tick(2971, 3000)
    assert shown == [1]


class Card:
    choice = None

    def setProperty(self, key, value):
        pass

    def getControl(self, control_id):
        raise RuntimeError("no control in tests")

    def close(self):
        pass


def test_stop_after_and_stopping_yourself(show):
    app = context.App()
    smart = smartplay.SmartPlay(app, target(app, 1, 1), FakePlayer())
    smart.choice = "stop"
    assert smart.finish(ended=True) is None
    smart = smartplay.SmartPlay(app, target(app, 1, 1), FakePlayer())
    assert smart.finish(ended=False) is None           # you pressed Stop
    assert smart.finish(ended=True) is not None        # it ran to the end


def test_no_next_for_films_or_when_switched_off(show):
    app = context.App()
    FakeAddon.settings["play.next"] = False
    assert smartplay.SmartPlay(app, target(app, 1, 1), FakePlayer()).next is None
    FakeAddon.settings["play.next"] = True
    assert smartplay.SmartPlay(app, target(app, 2, 1), FakePlayer()).next is None   # nothing aired after it


def test_still_watching():
    FakeAddon.settings["play.still_watching"] = 3
    assert smartplay.still_watching(2) == (True, False)
    FakeDialog.script = [False]
    assert smartplay.still_watching(3) == (False, True)
    FakeDialog.script = [True]
    assert smartplay.still_watching(3) == (True, True)
    FakeAddon.settings["play.still_watching"] = 0
    assert smartplay.still_watching(10) == (True, False)


def test_episodes_play_on_until_you_say_stop(show, monkeypatch):
    """Three episodes end by themselves; after the third in a row SpongeTV asks, and you say stop."""
    import xbmc
    played, follows = [], []

    def fake_follow(self, monitor=None):
        follows.append(self.target.key)
        self.ended = True
        return 100
    monkeypatch.setattr(following.Follower, "follow", fake_follow)

    def fake_prepare(prepared, should_stop):
        prepared.link = f"https://dl/{prepared.target.key}"
        prepared.done.set()
    monkeypatch.setattr(smartplay, "prepare", fake_prepare)
    monkeypatch.setattr(smartplay.SmartPlay, "_show_card", lambda self: setattr(self, "choice", "auto"))
    monkeypatch.setattr(xbmc.Player, "play", lambda self, link, item=None: played.append(link), raising=False)
    original_tick = smartplay.SmartPlay.tick

    def finish_with_prepare(self, ended):
        original_tick(self, 2990, 3000)                 # as if the end of the episode came round
        import time
        time.sleep(0.05)
        return original_finish(self, ended)
    original_finish = smartplay.SmartPlay.finish
    monkeypatch.setattr(smartplay.SmartPlay, "finish", finish_with_prepare)
    FakeAddon.settings["play.still_watching"] = 2
    FakeDialog.script = [False]                         # "Still watching?" -> Stop
    app = context.App()
    following.follow_episodes(app, target(app, 1, 1), "plugin://x", 0)
    assert follows == ["episode:50:1:1", "episode:50:1:2"]
    assert played == ["https://dl/episode:50:1:2"]
    assert any(kind == "yesno" for kind, _ in FakeDialog.shown)


def test_play_next_episode_of_a_show(show, monkeypatch):
    from test_menus import call
    from conftest import Directory
    seen = []
    monkeypatch.setattr(playback, "play", lambda plugin, app, target=None: seen.append(dict(plugin.params)))
    call("?action=play_show&tmdb_id=50")
    assert seen and (seen[0]["season"], seen[0]["episode"]) == (1, 1)    # not signed in: from the start
    assert Directory.resolved is None


def test_tv_context_menu_offers_play_next_episode(show):
    from test_menus import call
    from conftest import Directory
    call("?action=tv_list&kind=popular")
    menu = [label for label, _ in Directory.items[0][1].context_menu]
    assert "Play next episode" in menu


def test_context_menu_plays_never_get_kodis_own_resume_question(show):
    """PlayMedia asks "Resume from…" from Kodi's own record unless told noresume; SpongeTV asks itself."""
    from test_menus import call
    from conftest import Directory
    call("?action=tv_list&kind=popular")
    commands = dict(Directory.items[0][1].context_menu)
    assert commands["Play next episode"].endswith(",noresume)")
    assert commands["Search for sources again"].endswith(",noresume)") if "Search for sources again" in commands \
        else True
    call("?action=movie_list&kind=popular")
    commands = dict(Directory.items[0][1].context_menu)
    assert commands["Search for sources again"].startswith("PlayMedia(") and commands["Search for sources again"].endswith(",noresume)")


@pytest.fixture
def nothing_ready(show, monkeypatch):
    """Smart Play gets to the next episode with nothing ready, so it falls back to searching."""
    import xbmc
    played, searches = [], []

    def fake_follow(self, monitor=None):
        self.ended = True
        return 100
    monkeypatch.setattr(following.Follower, "follow", fake_follow)
    monkeypatch.setattr(smartplay.SmartPlay, "finish",
                        lambda self, ended: None if self.target.episode == 2 else _prepared(self.target))
    monkeypatch.setattr(smartplay, "wait_for", lambda prepared, monitor: None)
    monkeypatch.setattr(smartplay, "still_watching", lambda in_a_row: (True, False))
    monkeypatch.setattr(xbmc.Player, "play", lambda self, link, item=None: played.append(link), raising=False)
    monkeypatch.setattr(playback.choose, "find_sources",
                        lambda app, params, prepared=None, fresh=False: searches.append(
                            (params["episode"], fresh)) or ("request", "found"))
    return played, searches, monkeypatch


def _prepared(current):
    class Prepared:
        target = playback.Target(context.App(), {"media": "episode", "tmdb_id": 50, "season": 1,
                                                 "episode": current.episode + 1})
        link = None                                          # nothing ready in time
        source = None
    return Prepared()


def test_search_again_from_smart_play_searches_again(nothing_ready):
    """Fixed in 2.1.1: "Search again" in Source Select used to stop Smart Play instead of searching again."""
    played, searches, monkeypatch = nothing_ready
    answers = [(playback.windows.SEARCH_AGAIN, None), ({"provider": "p"}, "https://dl/second-search")]
    monkeypatch.setattr(playback, "pick_and_resolve", lambda app, target, found: answers.pop(0))
    app = context.App()
    following.follow_episodes(app, target(app, 1, 1), "plugin://x", 0)
    assert searches == [(2, False), (2, True)]               # the second search is a fresh one
    assert played == ["https://dl/second-search"]


def test_a_premiumize_problem_in_smart_play_says_so(nothing_ready):
    """Fixed in 2.1.1: Smart Play used to stop without a word when Premiumize refused."""
    from resources.lib.premiumize import PremiumizeError
    played, searches, monkeypatch = nothing_ready

    def refused(app, target, found):
        raise PremiumizeError("bad_key")
    monkeypatch.setattr(playback, "pick_and_resolve", refused)
    app = context.App()
    following.follow_episodes(app, target(app, 1, 1), "plugin://x", 0)
    assert played == []
    assert ("ok", "Premiumize didn't accept SpongeTV's sign-in or API key. Sign in again in Tools, Accounts and "
                  "API keys.") in FakeDialog.shown


def test_cancelling_smart_play_source_select_stops_quietly(nothing_ready):
    played, searches, monkeypatch = nothing_ready
    monkeypatch.setattr(playback, "pick_and_resolve", lambda app, target, found: (None, None))
    app = context.App()
    following.follow_episodes(app, target(app, 1, 1), "plugin://x", 0)
    assert played == [] and searches == [(2, False)] and FakeDialog.shown == []
