# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Release 3, stage 2: what each kind of Trakt data becomes in SpongeTV's library, fixed before the sync code was
split up, so the split can be shown to change nothing (including Trakt's odd answers: missing IDs, seasons with
no episodes, unwatched episodes in the progress format, old or unreadable resume dates)."""

from resources.lib.sync import rows_for

M = lambda t, tr=None: {"ids": {"tmdb": t, "trakt": tr}}
NOW = 1_800_000_000
CASES = [
    ("watched", "movie", [{"movie": M(1, 11), "plays": 3, "last_watched_at": "2026-01-01T00:00:00Z"},
                          {"movie": M(None, 12)}, {"movie": M(2, 13), "collected_at": "c"}], 0),
    ("collection", "movie", [{"movie": M(3, 14), "collected_at": "2026-02-02T00:00:00Z"}], 0),
    ("watched", "episode", [{"show": M(None, 15), "seasons": [{"number": 1, "episodes": [{"number": 1}]}]},
                            {"show": M(50, 16), "seasons": [
                                {"number": 1, "episodes": [{"number": 1, "plays": 2, "last_watched_at": "w"},
                                                           {"number": 2, "completed": False},
                                                           {"number": 3, "plays": 0},
                                                           {"number": 4, "completed": True}]},
                                {"number": 2, "episodes": None}, {"number": 3}]},
                            {"show": M(51), "seasons": None}], 0),
    ("collection", "episode", [{"show": M(52), "seasons": [{"number": 1, "episodes": [{"number": 5, "collected_at": "c"}]}]}], 0),
    ("ratings", "movie", [{"movie": M(4, 17), "rating": 8, "rated_at": "r"}, {"movie": M(None)}], 0),
    ("ratings", "show", [{"show": M(53, 18), "rating": 7, "rated_at": "r"}], 0),
    ("ratings", "season", [{"show": M(54), "season": {"number": 2}, "rating": 6, "rated_at": "r"},
                           {"show": M(55), "rating": 5}], 0),
    ("ratings", "episode", [{"show": M(56), "episode": {"season": 1, "number": 3}, "rating": 9, "rated_at": "r"},
                            {"show": M(57)}], 0),
    ("watchlist", "movie", [{"movie": M(5, 19), "rank": 1, "listed_at": "l"}], 0),
    ("watchlist", "show", [{"show": M(58, 20), "rank": 2, "listed_at": "l"}, {"show": None}], 0),
    ("favourites", "movie", [{"movie": M(6), "rank": 3, "listed_at": "l"}], 0),
    ("favourites", "show", [{"show": M(59), "listed_at": "l"}], 0),
    ("hidden", "show", [{"show": M(60, 21), "hidden_at": "h"}], 0),
    ("dropped", "show", [{"show": M(61, 22), "dropped_at": "d"}, {"show": M(62), "hidden_at": "h"}], 0),
    ("playback", "movie", [{"id": 100, "movie": M(7), "progress": 40.5, "paused_at": "2027-01-01T00:00:00Z"},
                           {"id": 101, "movie": M(8), "progress": 10, "paused_at": "2020-01-01T00:00:00Z"},
                           {"id": 102, "movie": M(9), "progress": 10, "paused_at": "not a date"}], 30),
    ("playback", "episode", [{"id": 103, "show": M(63), "episode": {"season": 2, "number": 4}, "progress": 55,
                              "paused_at": "2027-01-01T00:00:00Z"},
                             {"id": 104, "show": M(64), "progress": 1, "paused_at": "2020-01-01T00:00:00Z"},
                             {"id": 105, "show": M(65), "progress": 2, "paused_at": "2020-01-01T00:00:00Z"}], 0),
    ("unknown", "movie", [{"movie": M(10)}], 0),
]

EXPECTED = [[('watched', 'movie', 1, 11, None, None, None, 3, '2026-01-01T00:00:00Z', None),
  ('watched', 'movie', 2, 13, None, None, None, 1, 'c', None)],
 [('collection', 'movie', 3, 14, None, None, None, 1, '2026-02-02T00:00:00Z', None)],
 [('watched', 'episode', None, None, 50, 1, 1, 2, 'w', None),
  ('watched', 'episode', None, None, 50, 1, 4, 1, '', None)],
 [('collection', 'episode', None, None, 52, 1, 5, 1, 'c', None)],
 [('ratings', 'movie', 4, 17, None, None, None, 8, 'r', None)],
 [('ratings', 'show', 53, 18, None, None, None, 7, 'r', None)],
 [('ratings', 'season', None, None, 54, 2, None, 6, 'r', None),
  ('ratings', 'season', None, None, 55, None, None, 5, '', None)],
 [('ratings', 'episode', None, None, 56, 1, 3, 9, 'r', None),
  ('ratings', 'episode', None, None, 57, None, None, None, '', None)],
 [('watchlist', 'movie', 5, 19, None, None, None, 1, 'l', None)],
 [('watchlist', 'show', 58, 20, None, None, None, 2, 'l', None)],
 [('favourites', 'movie', 6, None, None, None, None, 3, 'l', None)],
 [('favourites', 'show', 59, None, None, None, None, None, 'l', None)],
 [('hidden', 'show', 60, 21, None, None, None, None, 'h', None)],
 [('dropped', 'show', 61, 22, None, None, None, None, 'd', None),
  ('dropped', 'show', 62, None, None, None, None, None, 'h', None)],
 [('playback', 'movie', 7, None, None, None, None, 40.5, '2027-01-01T00:00:00Z', '{"playback_id": 100}'),
  ('playback', 'movie', 9, None, None, None, None, 10, 'not a date', '{"playback_id": 102}')],
 [('playback', 'episode', None, None, 63, 2, 4, 55, '2027-01-01T00:00:00Z', '{"playback_id": 103}'),
  ('playback', 'episode', None, None, 64, None, None, 1, '2020-01-01T00:00:00Z', '{"playback_id": 104}'),
  ('playback', 'episode', None, None, 65, None, None, 2, '2020-01-01T00:00:00Z', '{"playback_id": 105}')],
 []]


def test_every_kind_of_trakt_data_becomes_the_same_rows():
    for (part, media, entries, days), expected in zip(CASES, EXPECTED):
        assert rows_for(part, media, entries, days, NOW) == expected, (part, media)
