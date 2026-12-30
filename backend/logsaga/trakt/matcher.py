"""
Trakt import matcher — pure functions, no DB / I/O.

TraktMatcher.match_item()
    Given a TraktPlay, finds the matching LogSAGA MediaItem using the
    three-step episode matching strategy discovered in Phase 0.

match_sessions_for_item()
    Given a list of Trakt plays and LogSAGA sessions for one item,
    determines how each play should be handled (merge / replace_placeholder /
    new_session / skip). Enforces one-to-one play-to-session matching.

match_rating()
    Given a TraktRating and the current LogSAGA userrating, returns whether
    the rating would change and to what. Trakt wins when both are set.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Optional

from logsaga.trakt.models import (
    DEFAULT_SESSION_GAP_HOURS,
    ItemMatchMethod,
    ItemRecord,
    MatchedItem,
    RatingMatch,
    SessionMatch,
    SessionMatchKind,
    SessionRecord,
    ShowRecord,
    TraktPlay,
    TraktRating,
)


class TraktMatcher:
    """Stateless item matcher built from pre-loaded DB records.

    Construct once per import batch, then call match_item() for each TraktPlay.

    Three-step episode matching order (discovered in Phase 0 analysis):
      Step 1: episode.ids.imdb  → media_item.imdb_id
      Step 2: show.ids.tmdb + season + ep  → kodi_show.tmdb_id + season + ep
      Step 3: show.ids.imdb + season + ep  → kodi_show.imdb_id + season + ep

    Movie matching order:
      Step 1: movie.ids.tmdb  → media_item.tmdb_id
      Step 2: movie.ids.imdb  → media_item.imdb_id
      Step 3: movie.ids.trakt → media_item.trakt_id
    """

    def __init__(
        self,
        items: list[ItemRecord],
        shows: list[ShowRecord],
    ) -> None:
        # --- movie indexes ---
        self._movie_by_tmdb: dict[str, int] = {}      # tmdb_id str → item_id
        self._movie_by_imdb: dict[str, int] = {}      # imdb_id str → item_id
        self._movie_by_trakt: dict[int, int] = {}     # trakt_id int → item_id

        # --- episode indexes ---
        self._ep_by_imdb: dict[str, int] = {}                     # imdb_id → item_id
        self._ep_by_show_tmdb: dict[tuple[str, int, int], int] = {}  # (show_tmdb, s, e) → item_id
        self._ep_by_show_imdb: dict[tuple[str, int, int], int] = {}  # (show_imdb, s, e) → item_id

        # Build show lookup
        show_by_id: dict[int, ShowRecord] = {s.id: s for s in shows}

        for item in items:
            if item.media_type == "movie":
                if item.tmdb_id:
                    self._movie_by_tmdb[item.tmdb_id] = item.id
                if item.imdb_id:
                    self._movie_by_imdb[item.imdb_id] = item.id
                if item.trakt_id is not None:
                    self._movie_by_trakt[item.trakt_id] = item.id

            elif item.media_type == "episode":
                if item.imdb_id:
                    self._ep_by_imdb[item.imdb_id] = item.id

                if (
                    item.show_id is not None
                    and item.season is not None
                    and item.episode is not None
                ):
                    show = show_by_id.get(item.show_id)
                    if show:
                        s, e = item.season, item.episode
                        if show.tmdb_id:
                            self._ep_by_show_tmdb[(show.tmdb_id, s, e)] = item.id
                        if show.imdb_id:
                            self._ep_by_show_imdb[(show.imdb_id, s, e)] = item.id

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def match_item(self, play: TraktPlay) -> Optional[MatchedItem]:
        """Return the best LogSAGA MediaItem match for this TraktPlay, or None."""
        if play.media_type == "movie":
            return self._match_movie(play)
        return self._match_episode(play)

    # ------------------------------------------------------------------
    # Internal matchers
    # ------------------------------------------------------------------

    def _match_movie(self, play: TraktPlay) -> Optional[MatchedItem]:
        # Step 1 — TMDB id
        if play.movie_tmdb_id is not None:
            tmdb_str = str(play.movie_tmdb_id)
            item_id = self._movie_by_tmdb.get(tmdb_str)
            if item_id is not None:
                return MatchedItem(item_id=item_id, method=ItemMatchMethod.tmdb)

        # Step 2 — IMDb id
        if play.movie_imdb_id:
            item_id = self._movie_by_imdb.get(play.movie_imdb_id)
            if item_id is not None:
                return MatchedItem(item_id=item_id, method=ItemMatchMethod.imdb)

        # Step 3 — Trakt id
        if play.movie_trakt_id is not None:
            item_id = self._movie_by_trakt.get(play.movie_trakt_id)
            if item_id is not None:
                return MatchedItem(item_id=item_id, method=ItemMatchMethod.trakt)

        return None

    def _match_episode(self, play: TraktPlay) -> Optional[MatchedItem]:
        # Step 1 — episode IMDb id
        if play.episode_imdb_id:
            item_id = self._ep_by_imdb.get(play.episode_imdb_id)
            if item_id is not None:
                return MatchedItem(item_id=item_id, method=ItemMatchMethod.imdb)

        # Step 2 — show TMDB id + season + episode number
        if (
            play.show_tmdb_id is not None
            and play.episode_season is not None
            and play.episode_number is not None
        ):
            show_tmdb_str = str(play.show_tmdb_id)
            key = (show_tmdb_str, play.episode_season, play.episode_number)
            item_id = self._ep_by_show_tmdb.get(key)
            if item_id is not None:
                return MatchedItem(item_id=item_id, method=ItemMatchMethod.show_tmdb_ep)

        # Step 3 — show IMDb id + season + episode number
        if (
            play.show_imdb_id
            and play.episode_season is not None
            and play.episode_number is not None
        ):
            key = (play.show_imdb_id, play.episode_season, play.episode_number)
            item_id = self._ep_by_show_imdb.get(key)
            if item_id is not None:
                return MatchedItem(item_id=item_id, method=ItemMatchMethod.show_imdb_ep)

        return None


# ---------------------------------------------------------------------------
# Session matching
# ---------------------------------------------------------------------------

def match_sessions_for_item(
    plays: list[TraktPlay],
    sessions: list[SessionRecord],
    gap_hours: float = DEFAULT_SESSION_GAP_HOURS,
) -> list[tuple[TraktPlay, SessionMatch]]:
    """Match Trakt plays against LogSAGA sessions for a single item.

    Rules (applied in order for each play, sorted oldest first):
      1. skip           — play.history_id already stored (trakt_history_id match)
      2. merge          — a non-placeholder session exists within gap_hours
      3. replace_placeholder — only backfill_prior sessions available within the item
                               (backfill_prior has 1970-01-01; never within gap_hours
                               of a real timestamp — but we match it contextually)
      4. new_session    — no session of any kind matches

    One-to-one: once a session is matched, it is removed from the candidate pool.
    Plays sorted oldest-first so earlier plays get first pick.
    """
    gap_delta = timedelta(hours=gap_hours)
    already_imported_ids = {
        s.trakt_history_id for s in sessions if s.trakt_history_id is not None
    }

    # Separate candidates by type for priority handling
    live_sessions = [
        s for s in sessions if s.source != "backfill_prior"
    ]
    placeholder_sessions = [
        s for s in sessions if s.source == "backfill_prior"
    ]

    results: list[tuple[TraktPlay, SessionMatch]] = []

    for play in sorted(plays, key=lambda p: p.watched_at):
        # Rule 1 — already imported
        if play.history_id in already_imported_ids:
            results.append((play, SessionMatch(
                kind=SessionMatchKind.skip,
                session_id=None,
                gap_seconds=None,
            )))
            continue

        # Rule 2 — find closest live (non-placeholder) session within gap
        best_live, best_gap = _closest_within_gap(play.watched_at, live_sessions, gap_delta)
        if best_live is not None:
            live_sessions.remove(best_live)
            results.append((play, SessionMatch(
                kind=SessionMatchKind.merge,
                session_id=best_live.id,
                gap_seconds=best_gap,
            )))
            continue

        # Rule 3 — consume a placeholder if any remain
        if placeholder_sessions:
            ph = placeholder_sessions.pop(0)
            results.append((play, SessionMatch(
                kind=SessionMatchKind.replace_placeholder,
                session_id=ph.id,
                gap_seconds=None,
            )))
            continue

        # Rule 4 — new session
        results.append((play, SessionMatch(
            kind=SessionMatchKind.new_session,
            session_id=None,
            gap_seconds=None,
        )))

    return results


def _closest_within_gap(
    watched_at,
    candidates: list[SessionRecord],
    gap_delta: timedelta,
) -> tuple[Optional[SessionRecord], Optional[float]]:
    """Return (session, gap_seconds) for the candidate closest in time within gap_delta.

    Returns (None, None) if no candidate is within the gap.
    """
    best: Optional[SessionRecord] = None
    best_gap: float = float("inf")

    gap_seconds = gap_delta.total_seconds()

    for sess in candidates:
        g = abs((watched_at - sess.started_at).total_seconds())
        if g <= gap_seconds and g < best_gap:
            best = sess
            best_gap = g

    if best is None:
        return None, None
    return best, best_gap


# ---------------------------------------------------------------------------
# Rating matching
# ---------------------------------------------------------------------------

def match_rating(
    rating: TraktRating,
    current_userrating: Optional[int],
) -> RatingMatch:
    """Compare a Trakt rating against the current LogSAGA userrating.

    Trakt wins when both have a value: the Trakt rating would replace LogSAGA's.
    If only LogSAGA has a rating (no Trakt rating for this item), it is unchanged.
    If only Trakt has a rating, it is a new rating.
    """
    new_value = rating.rating
    would_change = current_userrating != new_value
    return RatingMatch(
        would_change=would_change,
        current_value=current_userrating,
        new_value=new_value,
    )
