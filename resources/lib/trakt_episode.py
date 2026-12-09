# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Naming an episode to Trakt (2.2.2).

By its own TMDB ID, so Trakt finds the right one even when TMDB and Trakt number a season differently (as
with The Curse of Oak Island's season 14, where Trakt was missing an episode and so one behind). Before, an
episode was named by its number, and Trakt filed it against whichever episode had that number on Trakt.

When Trakt doesn't know the TMDB ID (a new episode whose IDs Trakt hasn't filled in), the number is used
only if Trakt's episode with that number is the same one: the same TMDB ID, or none and the same title.
Otherwise nothing is sent: better nothing than a play filed against the wrong episode."""

import re

from resources.lib import kodi
from resources.lib.trakt import TraktError


class Episode:
    """One episode, as SpongeTV knows it from TMDB."""

    def __init__(self, show, season, number, tmdb_id=None, title=""):
        self.show, self.season, self.number = show, season, number
        self.tmdb_id = tmdb_id
        self.title = title or ""
        self.by_number = not tmdb_id      # no TMDB ID of its own: the old way, by number
        self.unknown = False              # Trakt has neither this ID nor the same episode under this number

    @property
    def key(self):
        return f"S{self.season:02d}E{self.number:02d}"

    def scrobble_body(self, progress):
        """For /scrobble/start, pause and stop."""
        if self.by_number:
            return {"show": {"ids": {"tmdb": self.show}}, "episode": {"season": self.season, "number": self.number},
                    "progress": progress}
        return {"episode": {"ids": {"tmdb": self.tmdb_id}}, "progress": progress}

    def sync_body(self, **extra):
        """For /sync/history, /sync/ratings and their /remove."""
        if self.by_number:
            return {"shows": [{"ids": {"tmdb": self.show}, "seasons": [
                {"number": self.season, "episodes": [dict({"number": self.number}, **extra)]}]}]}
        return {"episodes": [dict({"ids": {"tmdb": self.tmdb_id}}, **extra)]}


def from_tmdb(show, details):
    """From an episode's TMDB details (an entry of TMDB's season "episodes")."""
    return Episode(show, int(details.get("season_number") or 0), int(details.get("episode_number") or 0),
                   details.get("id"), details.get("name"))


def look_up(app, show, season, number):
    """From TMDB's season details (saved for a day, so usually already there from the episode list)."""
    try:
        episodes = app.tmdb.season(show, season).get("episodes") or []
    except Exception as error:      # TMDB unreachable: by number, as before
        kodi.log(f"Couldn't look up S{season}E{number} of {show} on TMDB: {error}")
        episodes = []
    details = next((e for e in episodes if int(e.get("episode_number") or 0) == number), None)
    if details is None:
        return Episode(show, season, number)
    return from_tmdb(show, dict(details, season_number=season, episode_number=number))


def not_found(reply):
    """Trakt answers a /sync request it couldn't match with 200 and lists what it couldn't find."""
    missing = (reply or {}).get("not_found") if isinstance(reply, dict) else None
    return bool(missing) and any(missing.get(kind) for kind in ("movies", "shows", "seasons", "episodes"))


def try_by_number(app, episode):
    """Trakt didn't know the episode's TMDB ID. Switch to its number if Trakt's episode with that number is
    this one; otherwise mark it unknown. Returns True if it's worth sending again."""
    if episode.by_number:
        episode.unknown = True
        return False
    same, why = same_numbered_episode(app, episode)
    kodi.log(f"Trakt didn't know {episode.key} of {episode.show} by its TMDB ID ({episode.tmdb_id}): {why}")
    if same:
        episode.by_number = True
    else:
        episode.unknown = True
    return same


def same_numbered_episode(app, episode):
    """(is Trakt's episode with this number the same one, why)."""
    try:
        found = app.trakt.get(f"/search/tmdb/{episode.show}", {"type": "show"}) or []
        trakt_id = next(((r.get("show") or {}).get("ids", {}).get("trakt") for r in found
                         if r.get("type") == "show"), None)
        if not trakt_id:
            return False, "Trakt doesn't have the show"
        theirs = app.trakt.get(f"/shows/{trakt_id}/seasons/{episode.season}/episodes/{episode.number}") or {}
    except TraktError as error:
        if error.kind == "not_found":
            return False, "Trakt has no episode with that number"
        return False, f"couldn't check: {error}"
    their_tmdb = (theirs.get("ids") or {}).get("tmdb")
    if their_tmdb:
        if their_tmdb == episode.tmdb_id:
            return True, "Trakt's episode with that number is the same one"
        return False, f"Trakt's episode with that number is a different one ({theirs.get('title')!r}), so not sent"
    if episode.title and _plain(theirs.get("title")) == _plain(episode.title):
        return True, "Trakt's episode with that number has the same title"
    return False, f"Trakt's episode with that number has a different title ({theirs.get('title')!r}), so not sent"


def _plain(title):
    return re.sub(r"[^a-z0-9]", "", (title or "").lower())
