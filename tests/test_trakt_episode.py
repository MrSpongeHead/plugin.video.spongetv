# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""2.2.2: episodes are named to Trakt by their own TMDB ID, not their number.

The case that prompted it, The Curse of Oak Island season 14: TMDB (and the broadcaster) have episode 4
Heart-Shaped Rocks and episode 5 Descending Knights. Trakt was missing Heart-Shaped Rocks, so its episode 4
was Descending Knights and it had no episode 5. By number, watching Heart-Shaped Rocks filed a play against
Descending Knights, and watching Descending Knights filed nothing."""

import pytest

from resources.lib import actions, following, playback, trakt_episode
from resources.lib.trakt import TraktError

SHOW, SEASON = 60603, 14
HEART_SHAPED_ROCKS = {"id": 401, "name": "Heart-Shaped Rocks", "season_number": SEASON, "episode_number": 4}
DESCENDING_KNIGHTS = {"id": 501, "name": "Descending Knights", "season_number": SEASON, "episode_number": 5}


class Trakt:
    """Trakt as it was: episode 4 is Descending Knights, with its TMDB ID; no Heart-Shaped Rocks, no episode 5."""

    def __init__(self):
        self.numbered = {(SEASON, 4): {"title": "Descending Knights", "ids": {"trakt": 9004, "tmdb": 501}}}
        self.recorded = []          # (what, Trakt's title for the episode it was filed against)
        self.asked = []

    def _by_id(self, tmdb):
        return next((e for e in self.numbered.values() if e["ids"].get("tmdb") == tmdb), None)

    def _find(self, episode):
        if "ids" in episode:
            return self._by_id(episode["ids"]["tmdb"])
        return self.numbered.get((episode["season"], episode["number"]))

    def scrobble(self, action, body):
        found = self._find(body["episode"])
        if found is None:
            raise TraktError("not_found", 404, "POST /scrobble")
        self.recorded.append((action, found["title"]))

    def post(self, path, body):
        if "episodes" in body:
            wanted = [(e, self._by_id(e["ids"]["tmdb"])) for e in body["episodes"]]
        else:
            season = body["shows"][0]["seasons"][0]
            wanted = [(e, self.numbered.get((season["number"], e["number"]))) for e in season["episodes"]]
        for asked, found in wanted:
            if found is not None:
                self.recorded.append((path, found["title"]))
        missing = [asked for asked, found in wanted if found is None]
        return {"added": {"episodes": len(wanted) - len(missing)}, "not_found": {
            "movies": [], "shows": [], "seasons": [], "episodes": missing}}

    def get(self, path, params=None):
        self.asked.append(path)
        if path == f"/search/tmdb/{SHOW}":
            return [{"type": "show", "show": {"title": "The Curse of Oak Island", "ids": {"trakt": 77}}}]
        season, number = (int(part) for part in path.split("/")[4::2])
        found = self.numbered.get((season, number))
        if found is None:
            raise TraktError("not_found", 404, path)
        return found


class App:
    signed_in = True

    def __init__(self, trakt):
        self.trakt = trakt


def follower_for(trakt, details):
    """A Follower for one episode, without Kodi's player or TMDB."""
    target = playback.Target.__new__(playback.Target)
    target.media, target.tmdb_id = "episode", SHOW
    target.season, target.episode = details["season_number"], details["episode_number"]
    target.episode_details = details
    follower = following.Follower.__new__(following.Follower)
    follower.app, follower.target = App(trakt), target
    return follower


# -- what Trakt is sent ---------------------------------------------------------------------------------------
def test_episodes_are_named_by_their_own_tmdb_id():
    episode = trakt_episode.from_tmdb(SHOW, DESCENDING_KNIGHTS)
    assert episode.scrobble_body(95.0) == {"episode": {"ids": {"tmdb": 501}}, "progress": 95.0}
    assert episode.sync_body(rating=8) == {"episodes": [{"ids": {"tmdb": 501}, "rating": 8}]}


def test_without_a_tmdb_id_by_number_as_before():
    episode = trakt_episode.from_tmdb(SHOW, {"season_number": 2, "episode_number": 3, "name": "x"})
    assert episode.scrobble_body(10.0) == {"show": {"ids": {"tmdb": SHOW}}, "episode": {"season": 2, "number": 3},
                                           "progress": 10.0}
    assert episode.sync_body() == {"shows": [{"ids": {"tmdb": SHOW}, "seasons": [
        {"number": 2, "episodes": [{"number": 3}]}]}]}


# -- watching: the Oak Island case --------------------------------------------------------------------------
def test_watching_descending_knights_is_recorded_against_it():
    """Was: sent as episode 5, which Trakt didn't have, so nothing was recorded and no tick."""
    trakt = Trakt()
    assert follower_for(trakt, DESCENDING_KNIGHTS)._scrobble("stop", 95.0)
    assert trakt.recorded == [("stop", "Descending Knights")] and trakt.asked == []


def test_watching_heart_shaped_rocks_isnt_filed_against_another_episode():
    """Was: sent as episode 4, which Trakt filed against Descending Knights."""
    trakt = Trakt()
    follower = follower_for(trakt, HEART_SHAPED_ROCKS)
    assert not follower._scrobble("start", 1.0)
    assert trakt.recorded == []
    asked = len(trakt.asked)
    assert not follower._scrobble("stop", 95.0)                  # not asked about again
    assert trakt.recorded == [] and len(trakt.asked) == asked


def test_by_number_when_trakt_lacks_the_id_but_its_episode_is_the_same_one():
    trakt = Trakt()
    trakt.numbered[(SEASON, 4)] = {"title": "Heart Shaped Rocks", "ids": {"trakt": 9004}}   # no TMDB ID yet
    follower = follower_for(trakt, HEART_SHAPED_ROCKS)
    assert follower._scrobble("start", 1.0) and follower._scrobble("stop", 95.0)
    assert trakt.recorded == [("start", "Heart Shaped Rocks"), ("stop", "Heart Shaped Rocks")]
    assert len(trakt.asked) == 2                                 # checked once, then by number


def test_a_different_title_with_no_id_isnt_trusted():
    trakt = Trakt()
    trakt.numbered[(SEASON, 4)] = {"title": "Descending Knights", "ids": {"trakt": 9004}}
    assert not follower_for(trakt, HEART_SHAPED_ROCKS)._scrobble("stop", 95.0)
    assert trakt.recorded == []


def test_trakt_trouble_while_checking_sends_nothing():
    trakt = Trakt()

    def down(path, params=None):
        raise TraktError("unavailable", 503, path)
    trakt.get = down
    assert not follower_for(trakt, HEART_SHAPED_ROCKS)._scrobble("stop", 95.0)


# -- the context menu ------------------------------------------------------------------------------------
def menu_target(trakt, details):
    target = actions.Target({"media": "episode", "show": SHOW, "season": details["season_number"],
                             "episode": details["episode_number"]})
    target.episode_ref = trakt_episode.from_tmdb(SHOW, details)
    return target


def test_marking_watched_from_the_menu():
    trakt = Trakt()
    actions._send(App(trakt), "/sync/history", menu_target(trakt, DESCENDING_KNIGHTS))
    assert trakt.recorded == [("/sync/history", "Descending Knights")]


def test_marking_an_episode_trakt_hasnt_got_says_so(monkeypatch):
    """Was: Trakt answered "OK, but not found", the tick showed here, and the next sync took it away."""
    trakt = Trakt()
    marked = []
    monkeypatch.setattr(actions, "_mark_local", lambda *args: marked.append(args))
    monkeypatch.setattr(actions, "_forget_resume_points", lambda *args: None)
    with pytest.raises(TraktError) as raised:
        actions.watch(App(trakt), menu_target(trakt, HEART_SHAPED_ROCKS))
    assert raised.value.kind == "episode_unknown" and marked == [] and trakt.recorded == []
    from resources.lib import accounts
    assert accounts.message(raised.value) == ("Trakt doesn't have this episode yet, so nothing was changed. "
                                              "Try again in a day or so.")


def test_a_film_trakt_couldnt_find_isnt_marked_here(monkeypatch):
    class Films:
        def post(self, path, body):
            return {"added": {"movies": 0}, "not_found": {"movies": [{"ids": {"tmdb": 7}}]}}
    marked = []
    monkeypatch.setattr(actions, "_mark_local", lambda *args: marked.append(args))
    monkeypatch.setattr(actions, "_forget_resume_points", lambda *args: None)
    with pytest.raises(TraktError) as raised:
        actions.watch(App(Films()), actions.Target({"media": "movie", "tmdb_id": 7}))
    assert raised.value.kind == "not_found" and marked == []


def test_looking_up_an_episode_on_tmdb():
    class Tmdb:
        def season(self, show, season):
            return {"episodes": [HEART_SHAPED_ROCKS, DESCENDING_KNIGHTS]}

    class Down:
        def season(self, show, season):
            raise RuntimeError("no network")
    app = App(None)
    app.tmdb = Tmdb()
    episode = trakt_episode.look_up(app, SHOW, SEASON, 5)
    assert (episode.tmdb_id, episode.title, episode.by_number) == (501, "Descending Knights", False)
    assert trakt_episode.look_up(app, SHOW, SEASON, 9).by_number                 # not on TMDB: by number
    app.tmdb = Down()
    assert trakt_episode.look_up(app, SHOW, SEASON, 5).by_number                 # TMDB unreachable: by number
