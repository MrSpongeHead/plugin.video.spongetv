# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Release 3, stage 1: Fanart.tv artwork and OMDb ratings, saved for a week and skipped without a key."""

from resources.lib.database import Store
from resources.lib.extras import FANART_BASE, OMDB_BASE, WEEK, Fanart, Omdb, parse_omdb_ratings
from resources.lib.http import HttpError

OMDB = {"imdbVotes": "1,234", "Ratings": [{"Source": "Internet Movie Database", "Value": "7.5/10"},
                                          {"Source": "Rotten Tomatoes", "Value": "88%"},
                                          {"Source": "Metacritic", "Value": "71/100"}]}


class Web:
    def __init__(self, answers):
        self.answers = answers
        self.asked = []

    def get_json(self, url, params=None, headers=None):
        self.asked.append((url, params))
        answer = self.answers.get(url)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_fanart_is_asked_once_a_week(tmp_path):
    store = Store(str(tmp_path / "s.db"))
    web = Web({FANART_BASE + "/movies/7": {"moviebackground": [{"url": "b"}]}, FANART_BASE + "/tv/81189": {"tv": 1}})
    fanart = Fanart("key", web, store)
    assert fanart.movie(7) == {"moviebackground": [{"url": "b"}]}
    assert fanart.movie(7) == {"moviebackground": [{"url": "b"}]}
    assert web.asked == [(FANART_BASE + "/movies/7", {"api_key": "key"})]     # the second came from the cache
    assert fanart.tv(81189) == {"tv": 1}
    assert fanart.tv(None) == {} and len(web.asked) == 2                      # no TVDB ID: nothing to ask


def test_fanart_without_a_key_or_when_it_fails(tmp_path):
    web = Web({FANART_BASE + "/movies/7": HttpError("Not found", 404)})
    assert Fanart("", web).movie(7) == {} and web.asked == []
    store = Store(str(tmp_path / "s.db"))
    assert Fanart("key", web, store).movie(7) == {}
    assert Fanart("key", web, store).movie(7) == {} and len(web.asked) == 1    # "nothing" is kept too
    assert Fanart("key", Web({FANART_BASE + "/movies/8": {"a": 1}})).movie(8) == {"a": 1}   # no store: fine


def test_omdb_ratings(tmp_path):
    store = Store(str(tmp_path / "s.db"))
    web = Web({OMDB_BASE: OMDB})
    omdb = Omdb("key", web, store)
    expected = {"imdb": (7.5, 1234), "tomatometerallcritics": (8.8, 0), "metacritic": (7.1, 0)}
    assert omdb.ratings("tt1") == expected
    assert omdb.ratings("tt1") == expected and len(web.asked) == 1
    assert web.asked[0] == (OMDB_BASE, {"i": "tt1", "apikey": "key"})
    assert Omdb("", web, store).ratings("tt2") == {} and Omdb("key", web, store).ratings("") == {}
    assert Omdb("key", Web({OMDB_BASE: HttpError("down")})).ratings("tt3") == {}
    assert store.cache_get("omdb:tt1") == OMDB and WEEK == 7 * 24 * 3600


def test_odd_omdb_answers_are_skipped():
    assert parse_omdb_ratings({"imdbVotes": "N/A", "Ratings": [
        {"Source": "Internet Movie Database", "Value": "N/A"}, {"Source": "Rotten Tomatoes", "Value": "91%"},
        {"Source": "Somewhere else", "Value": "5/5"}]}) == {"tomatometerallcritics": (9.1, 0)}
    assert parse_omdb_ratings({"Ratings": None}) == {} and parse_omdb_ratings({}) == {}
