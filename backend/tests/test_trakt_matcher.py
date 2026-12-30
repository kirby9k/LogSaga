"""
Tests for logsaga.trakt.matcher — TraktMatcher, match_sessions_for_item, match_rating.

All fixtures are synthetic (no real titles, no real personal history).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

import pytest

from logsaga.trakt.matcher import (
    TraktMatcher,
    _closest_within_gap,
    match_rating,
    match_sessions_for_item,
)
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


# ---------------------------------------------------------------------------
# Helpers — synthetic data builders (no real content)
# ---------------------------------------------------------------------------

def _item_movie(
    item_id: int,
    tmdb_id: Optional[str] = None,
    imdb_id: Optional[str] = None,
    trakt_id: Optional[int] = None,
) -> ItemRecord:
    return ItemRecord(
        id=item_id,
        media_type="movie",
        imdb_id=imdb_id,
        tmdb_id=tmdb_id,
        trakt_id=trakt_id,
        season=None,
        episode=None,
        show_id=None,
    )


def _item_episode(
    item_id: int,
    imdb_id: Optional[str] = None,
    season: int = 1,
    episode: int = 1,
    show_id: int = 10,
) -> ItemRecord:
    return ItemRecord(
        id=item_id,
        media_type="episode",
        imdb_id=imdb_id,
        tmdb_id=None,
        trakt_id=None,
        season=season,
        episode=episode,
        show_id=show_id,
    )


def _show(
    show_id: int,
    tmdb_id: Optional[str] = None,
    imdb_id: Optional[str] = None,
    trakt_id: Optional[int] = None,
) -> ShowRecord:
    return ShowRecord(
        id=show_id,
        tmdb_id=tmdb_id,
        imdb_id=imdb_id,
        trakt_id=trakt_id,
    )


def _movie_play(
    history_id: int = 1,
    watched_at: datetime = datetime(2024, 1, 1, 12, 0, 0),
    tmdb_id: Optional[int] = None,
    imdb_id: Optional[str] = None,
    trakt_id: Optional[int] = None,
) -> TraktPlay:
    return TraktPlay(
        history_id=history_id,
        watched_at=watched_at,
        action="scrobble",
        media_type="movie",
        movie_tmdb_id=tmdb_id,
        movie_imdb_id=imdb_id,
        movie_trakt_id=trakt_id,
    )


def _ep_play(
    history_id: int = 1,
    watched_at: datetime = datetime(2024, 1, 1, 12, 0, 0),
    episode_imdb_id: Optional[str] = None,
    show_tmdb_id: Optional[int] = None,
    show_imdb_id: Optional[str] = None,
    season: int = 1,
    episode: int = 1,
) -> TraktPlay:
    return TraktPlay(
        history_id=history_id,
        watched_at=watched_at,
        action="scrobble",
        media_type="episode",
        episode_imdb_id=episode_imdb_id,
        show_tmdb_id=show_tmdb_id,
        show_imdb_id=show_imdb_id,
        episode_season=season,
        episode_number=episode,
    )


def _session(
    session_id: int,
    started_at: datetime = datetime(2024, 1, 1, 12, 0, 0),
    source: str = "poll",
    trakt_history_id: Optional[int] = None,
) -> SessionRecord:
    return SessionRecord(
        id=session_id,
        source=source,
        started_at=started_at,
        trakt_history_id=trakt_history_id,
    )


def _placeholder(session_id: int) -> SessionRecord:
    """backfill_prior placeholder — started_at 1970-01-01 (date unknown)."""
    return SessionRecord(
        id=session_id,
        source="backfill_prior",
        started_at=datetime(1970, 1, 1, 0, 0, 0),
        trakt_history_id=None,
    )


# ---------------------------------------------------------------------------
# TraktMatcher — movie matching
# ---------------------------------------------------------------------------

class TestTraktMatcherMovies:
    """Movie matching order: tmdb → imdb → trakt."""

    def _matcher(self, items, shows=None):
        return TraktMatcher(items, shows or [])

    def test_match_by_tmdb(self):
        item = _item_movie(1, tmdb_id="12345")
        m = self._matcher([item])
        result = m.match_item(_movie_play(tmdb_id=12345))
        assert result == MatchedItem(item_id=1, method=ItemMatchMethod.tmdb)

    def test_match_by_imdb(self):
        item = _item_movie(2, imdb_id="tt1234567")
        m = self._matcher([item])
        result = m.match_item(_movie_play(imdb_id="tt1234567"))
        assert result == MatchedItem(item_id=2, method=ItemMatchMethod.imdb)

    def test_match_by_trakt(self):
        item = _item_movie(3, trakt_id=99999)
        m = self._matcher([item])
        result = m.match_item(_movie_play(trakt_id=99999))
        assert result == MatchedItem(item_id=3, method=ItemMatchMethod.trakt)

    def test_tmdb_wins_over_imdb(self):
        """When both tmdb and imdb match different items, tmdb wins."""
        item_tmdb = _item_movie(1, tmdb_id="100")
        item_imdb = _item_movie(2, imdb_id="tt0000002")
        m = self._matcher([item_tmdb, item_imdb])
        result = m.match_item(_movie_play(tmdb_id=100, imdb_id="tt0000002"))
        assert result == MatchedItem(item_id=1, method=ItemMatchMethod.tmdb)

    def test_imdb_wins_over_trakt(self):
        """When tmdb misses, imdb match takes priority over trakt."""
        item_imdb = _item_movie(2, imdb_id="tt0000002")
        item_trakt = _item_movie(3, trakt_id=99999)
        m = self._matcher([item_imdb, item_trakt])
        result = m.match_item(_movie_play(imdb_id="tt0000002", trakt_id=99999))
        assert result == MatchedItem(item_id=2, method=ItemMatchMethod.imdb)

    def test_no_match_wrong_ids(self):
        item = _item_movie(1, tmdb_id="999")
        m = self._matcher([item])
        result = m.match_item(_movie_play(tmdb_id=1, imdb_id="tt9999999"))
        assert result is None

    def test_no_ids_on_play(self):
        item = _item_movie(1, tmdb_id="100")
        m = self._matcher([item])
        result = m.match_item(_movie_play())  # play has no IDs
        assert result is None

    def test_empty_matcher(self):
        m = self._matcher([])
        result = m.match_item(_movie_play(tmdb_id=100))
        assert result is None

    def test_tmdb_id_stored_as_string_matched_from_int(self):
        """ItemRecord stores tmdb_id as str; play provides int — must still match."""
        item = _item_movie(1, tmdb_id="54321")
        m = self._matcher([item])
        result = m.match_item(_movie_play(tmdb_id=54321))
        assert result is not None
        assert result.item_id == 1


# ---------------------------------------------------------------------------
# TraktMatcher — episode matching
# ---------------------------------------------------------------------------

class TestTraktMatcherEpisodes:
    """Episode matching order: episode_imdb → show_tmdb+s+e → show_imdb+s+e."""

    def _matcher(self, items, shows):
        return TraktMatcher(items, shows)

    def test_match_by_episode_imdb(self):
        show = _show(10, tmdb_id="500")
        ep = _item_episode(1, imdb_id="tt1111111", season=1, episode=3, show_id=10)
        m = self._matcher([ep], [show])
        result = m.match_item(_ep_play(episode_imdb_id="tt1111111"))
        assert result == MatchedItem(item_id=1, method=ItemMatchMethod.imdb)

    def test_match_by_show_tmdb_and_coords(self):
        show = _show(10, tmdb_id="500")
        ep = _item_episode(2, season=1, episode=3, show_id=10)
        m = self._matcher([ep], [show])
        result = m.match_item(_ep_play(show_tmdb_id=500, season=1, episode=3))
        assert result == MatchedItem(item_id=2, method=ItemMatchMethod.show_tmdb_ep)

    def test_match_by_show_imdb_and_coords(self):
        show = _show(10, imdb_id="tt5555555")
        ep = _item_episode(3, season=2, episode=5, show_id=10)
        m = self._matcher([ep], [show])
        result = m.match_item(_ep_play(show_imdb_id="tt5555555", season=2, episode=5))
        assert result == MatchedItem(item_id=3, method=ItemMatchMethod.show_imdb_ep)

    def test_episode_imdb_wins_over_show_coords(self):
        """Step 1 (episode imdb) wins over steps 2 and 3."""
        show = _show(10, tmdb_id="500", imdb_id="tt5555555")
        ep_by_imdb = _item_episode(1, imdb_id="tt1111111", season=1, episode=3, show_id=10)
        ep_by_coords = _item_episode(2, season=1, episode=3, show_id=10)
        m = self._matcher([ep_by_imdb, ep_by_coords], [show])
        result = m.match_item(_ep_play(
            episode_imdb_id="tt1111111",
            show_tmdb_id=500,
            show_imdb_id="tt5555555",
            season=1,
            episode=3,
        ))
        assert result == MatchedItem(item_id=1, method=ItemMatchMethod.imdb)

    def test_show_tmdb_wins_over_show_imdb(self):
        """Step 2 (show tmdb) wins over step 3 (show imdb)."""
        show = _show(10, tmdb_id="500", imdb_id="tt5555555")
        ep = _item_episode(1, season=1, episode=1, show_id=10)
        m = self._matcher([ep], [show])
        result = m.match_item(_ep_play(
            show_tmdb_id=500, show_imdb_id="tt5555555", season=1, episode=1
        ))
        assert result == MatchedItem(item_id=1, method=ItemMatchMethod.show_tmdb_ep)

    def test_wrong_season_no_match(self):
        show = _show(10, tmdb_id="500")
        ep = _item_episode(1, season=1, episode=3, show_id=10)
        m = self._matcher([ep], [show])
        result = m.match_item(_ep_play(show_tmdb_id=500, season=2, episode=3))
        assert result is None

    def test_wrong_episode_no_match(self):
        show = _show(10, tmdb_id="500")
        ep = _item_episode(1, season=1, episode=3, show_id=10)
        m = self._matcher([ep], [show])
        result = m.match_item(_ep_play(show_tmdb_id=500, season=1, episode=4))
        assert result is None

    def test_season_zero_matches(self):
        """Season 0 (specials) must match correctly — not treated as missing."""
        show = _show(10, tmdb_id="500")
        ep = _item_episode(1, season=0, episode=1, show_id=10)
        m = self._matcher([ep], [show])
        result = m.match_item(_ep_play(show_tmdb_id=500, season=0, episode=1))
        assert result == MatchedItem(item_id=1, method=ItemMatchMethod.show_tmdb_ep)

    def test_no_show_record_no_match_via_coords(self):
        """Episode with show_id but show not in shows list → coords index not built."""
        ep = _item_episode(1, season=1, episode=1, show_id=99)
        m = self._matcher([ep], [])  # shows list empty
        result = m.match_item(_ep_play(show_tmdb_id=500, season=1, episode=1))
        assert result is None

    def test_no_match_at_all(self):
        show = _show(10, tmdb_id="500")
        ep = _item_episode(1, season=1, episode=3, show_id=10)
        m = self._matcher([ep], [show])
        result = m.match_item(_ep_play())  # no IDs on play
        assert result is None

    def test_multiple_episodes_distinct_matches(self):
        show = _show(10, tmdb_id="500")
        ep1 = _item_episode(1, season=1, episode=1, show_id=10)
        ep2 = _item_episode(2, season=1, episode=2, show_id=10)
        ep3 = _item_episode(3, season=2, episode=1, show_id=10)
        m = self._matcher([ep1, ep2, ep3], [show])
        assert m.match_item(_ep_play(show_tmdb_id=500, season=1, episode=1)).item_id == 1
        assert m.match_item(_ep_play(show_tmdb_id=500, season=1, episode=2)).item_id == 2
        assert m.match_item(_ep_play(show_tmdb_id=500, season=2, episode=1)).item_id == 3

    def test_movie_item_not_matched_as_episode(self):
        """Movie items in the index are never returned for episode plays."""
        item = _item_movie(1, tmdb_id="100")
        m = self._matcher([item], [])
        result = m.match_item(_ep_play(show_tmdb_id=100, season=1, episode=1))
        assert result is None

    def test_episode_play_not_matched_by_movie_matcher(self):
        """Episode TraktPlay does not trigger movie matching."""
        item = _item_movie(1, imdb_id="tt1234567")
        m = self._matcher([item], [])
        ep_play = _ep_play(episode_imdb_id="tt1234567")
        result = m.match_item(ep_play)
        assert result is None


# ---------------------------------------------------------------------------
# match_sessions_for_item — worked examples from the plan
# ---------------------------------------------------------------------------

class TestMatchSessionsWorkedExamples:
    """The specific worked examples from the plan prompt."""

    def test_trakt_5_logsaga_3_all_match_add_2(self):
        """Trakt 5 plays, LogSAGA 3 sessions, all 3 match by date → keep 3, add 2."""
        base = datetime(2024, 3, 1, 10, 0, 0)
        plays = [
            TraktPlay(
                history_id=i + 1,
                watched_at=base + timedelta(days=i),
                action="scrobble",
                media_type="episode",
            )
            for i in range(5)
        ]
        sessions = [
            _session(i + 1, started_at=base + timedelta(days=i, minutes=5))
            for i in range(3)
        ]
        results = match_sessions_for_item(plays, sessions)
        kinds = [r[1].kind for r in results]
        assert len(results) == 5
        assert kinds.count(SessionMatchKind.merge) == 3
        assert kinds.count(SessionMatchKind.new_session) == 2

    def test_trakt_3_logsaga_3_all_match_no_change(self):
        """Trakt 3, LogSAGA 3, all match → no change."""
        base = datetime(2024, 3, 1, 10, 0, 0)
        plays = [
            TraktPlay(
                history_id=i + 1,
                watched_at=base + timedelta(days=i),
                action="scrobble",
                media_type="episode",
            )
            for i in range(3)
        ]
        sessions = [
            _session(i + 1, started_at=base + timedelta(days=i, minutes=5))
            for i in range(3)
        ]
        results = match_sessions_for_item(plays, sessions)
        kinds = [r[1].kind for r in results]
        assert len(results) == 3
        assert all(k == SessionMatchKind.merge for k in kinds)

    def test_trakt_2_logsaga_3_two_matches(self):
        """Trakt 2, LogSAGA 3 → merge the 2 matches; the 3rd session has no entry."""
        base = datetime(2024, 3, 1, 10, 0, 0)
        plays = [
            TraktPlay(
                history_id=i + 1,
                watched_at=base + timedelta(days=i),
                action="scrobble",
                media_type="episode",
            )
            for i in range(2)
        ]
        sessions = [
            _session(i + 1, started_at=base + timedelta(days=i, minutes=5))
            for i in range(3)
        ]
        results = match_sessions_for_item(plays, sessions)
        assert len(results) == 2  # one result per play; session 3 is untouched
        assert all(r[1].kind == SessionMatchKind.merge for r in results)
        matched_session_ids = {r[1].session_id for r in results}
        assert matched_session_ids == {1, 2}

    def test_pst_utc_15min_gap_merges(self):
        """
        LogSAGA 9:40 PM PST = 05:40 UTC next day.
        Trakt 05:55 UTC = 15-min gap → merge (well within 6h).

        LogSAGA converts lastPlayed PST→UTC when building sessions;
        both sides are naive UTC by the time they reach the matcher.
        """
        # LogSAGA stored 05:40 UTC (what was 9:40 PM PST)
        session_at = datetime(2024, 1, 2, 5, 40, 0)
        # Trakt says 05:55 UTC
        trakt_at = datetime(2024, 1, 2, 5, 55, 0)

        play = TraktPlay(history_id=1, watched_at=trakt_at, action="scrobble", media_type="episode")
        sess = _session(1, started_at=session_at)

        results = match_sessions_for_item([play], [sess])
        sm = results[0][1]
        assert sm.kind == SessionMatchKind.merge
        assert sm.gap_seconds == pytest.approx(15 * 60)

    def test_pdt_utc_15min_gap_merges(self):
        """
        LogSAGA 9:40 PM PDT (July) = 04:40 UTC next day.
        Trakt 04:55 UTC = 15-min gap → merge.

        PDT = UTC-7 (one hour less offset than PST UTC-8), so UTC is an hour
        earlier compared to PST for the same wall-clock time.
        """
        session_at = datetime(2024, 7, 2, 4, 40, 0)
        trakt_at = datetime(2024, 7, 2, 4, 55, 0)

        play = TraktPlay(history_id=1, watched_at=trakt_at, action="scrobble", media_type="episode")
        sess = _session(1, started_at=session_at)

        results = match_sessions_for_item([play], [sess])
        sm = results[0][1]
        assert sm.kind == SessionMatchKind.merge
        assert sm.gap_seconds == pytest.approx(15 * 60)

    def test_placeholder_replaced_by_dated_play(self):
        """
        LogSAGA 'Date unknown' placeholder (backfill_prior, started_at=1970-01-01)
        + Trakt play with a real date → replace_placeholder.
        """
        play = TraktPlay(
            history_id=1,
            watched_at=datetime(2019, 3, 2, 20, 0, 0),
            action="scrobble",
            media_type="episode",
        )
        ph = _placeholder(1)

        results = match_sessions_for_item([play], [ph])
        sm = results[0][1]
        assert sm.kind == SessionMatchKind.replace_placeholder
        assert sm.session_id == 1
        assert sm.gap_seconds is None

    def test_live_session_trakt_2h_later_merges(self):
        """
        Item watched live by LogSAGA, Trakt play 2h later → same play,
        LogSAGA date kept (the merge points to the existing session's id).
        """
        session_at = datetime(2024, 5, 10, 20, 0, 0)
        trakt_at = session_at + timedelta(hours=2)

        play = TraktPlay(history_id=1, watched_at=trakt_at, action="scrobble", media_type="episode")
        sess = _session(42, started_at=session_at)

        results = match_sessions_for_item([play], [sess])
        sm = results[0][1]
        assert sm.kind == SessionMatchKind.merge
        assert sm.session_id == 42
        assert sm.gap_seconds == pytest.approx(2 * 3600)


# ---------------------------------------------------------------------------
# match_sessions_for_item — rule-level unit tests
# ---------------------------------------------------------------------------

class TestMatchSessionsRules:
    """Unit-level tests for each session matching rule and edge cases."""

    def test_skip_already_imported(self):
        """Play with history_id already stored in a session → skip."""
        play = TraktPlay(
            history_id=99, watched_at=datetime(2024, 1, 1, 12, 0),
            action="scrobble", media_type="episode",
        )
        sess = _session(1, started_at=datetime(2024, 1, 1, 12, 0), trakt_history_id=99)
        results = match_sessions_for_item([play], [sess])
        assert results[0][1].kind == SessionMatchKind.skip
        assert results[0][1].session_id is None
        assert results[0][1].gap_seconds is None

    def test_multiple_already_imported_all_skipped(self):
        """Multiple plays already imported are all skipped."""
        base = datetime(2024, 1, 1)
        plays = [
            TraktPlay(history_id=i + 1, watched_at=base + timedelta(days=i),
                      action="scrobble", media_type="movie")
            for i in range(3)
        ]
        sessions = [
            _session(i + 1, started_at=base + timedelta(days=i), trakt_history_id=i + 1)
            for i in range(3)
        ]
        results = match_sessions_for_item(plays, sessions)
        assert all(r[1].kind == SessionMatchKind.skip for r in results)

    def test_merge_closest_live_session(self):
        """When two live sessions are both within gap, pick the closest."""
        play_at = datetime(2024, 1, 1, 12, 0, 0)
        far = _session(1, started_at=play_at - timedelta(hours=5))
        close = _session(2, started_at=play_at - timedelta(minutes=10))
        play = TraktPlay(history_id=1, watched_at=play_at, action="scrobble", media_type="episode")

        results = match_sessions_for_item([play], [far, close])
        sm = results[0][1]
        assert sm.kind == SessionMatchKind.merge
        assert sm.session_id == 2  # closer session wins

    def test_merge_outside_gap_new_session(self):
        """Live session more than gap_hours away → new_session."""
        play_at = datetime(2024, 1, 2, 0, 0, 0)
        sess = _session(1, started_at=play_at - timedelta(hours=7))
        play = TraktPlay(history_id=1, watched_at=play_at, action="scrobble", media_type="episode")

        results = match_sessions_for_item([play], [sess])
        assert results[0][1].kind == SessionMatchKind.new_session

    def test_exactly_at_gap_boundary_merges(self):
        """Play exactly gap_hours from session → merge (gap rule is ≤)."""
        gap_hours = DEFAULT_SESSION_GAP_HOURS
        play_at = datetime(2024, 1, 2, 0, 0, 0)
        sess = _session(1, started_at=play_at - timedelta(hours=gap_hours))
        play = TraktPlay(history_id=1, watched_at=play_at, action="scrobble", media_type="episode")

        results = match_sessions_for_item([play], [sess])
        assert results[0][1].kind == SessionMatchKind.merge

    def test_one_second_past_gap_new_session(self):
        """One second past gap boundary → new_session."""
        gap_hours = DEFAULT_SESSION_GAP_HOURS
        play_at = datetime(2024, 1, 2, 0, 0, 1)
        sess = _session(1, started_at=play_at - timedelta(hours=gap_hours, seconds=1))
        play = TraktPlay(history_id=1, watched_at=play_at, action="scrobble", media_type="episode")

        results = match_sessions_for_item([play], [sess])
        assert results[0][1].kind == SessionMatchKind.new_session

    def test_replace_placeholder_when_no_live_session(self):
        """With only a placeholder available, play uses replace_placeholder."""
        play = TraktPlay(
            history_id=1,
            watched_at=datetime(2024, 1, 1, 12, 0),
            action="scrobble",
            media_type="movie",
        )
        ph = _placeholder(5)
        results = match_sessions_for_item([play], [ph])
        sm = results[0][1]
        assert sm.kind == SessionMatchKind.replace_placeholder
        assert sm.session_id == 5
        assert sm.gap_seconds is None

    def test_live_session_preferred_over_placeholder(self):
        """Live session within gap takes priority over a placeholder."""
        play_at = datetime(2024, 1, 1, 12, 0)
        play = TraktPlay(history_id=1, watched_at=play_at, action="scrobble", media_type="episode")
        live = _session(10, started_at=play_at - timedelta(hours=1))
        ph = _placeholder(20)

        results = match_sessions_for_item([play], [live, ph])
        assert results[0][1].kind == SessionMatchKind.merge
        assert results[0][1].session_id == 10

    def test_placeholder_consumed_when_no_live_session_in_gap(self):
        """Live session exists but outside gap → placeholder is used instead."""
        play_at = datetime(2024, 1, 1, 12, 0)
        play = TraktPlay(history_id=1, watched_at=play_at, action="scrobble", media_type="episode")
        live_outside = _session(10, started_at=play_at - timedelta(hours=8))
        ph = _placeholder(20)

        results = match_sessions_for_item([play], [live_outside, ph])
        assert results[0][1].kind == SessionMatchKind.replace_placeholder
        assert results[0][1].session_id == 20

    def test_no_sessions_new_session(self):
        """No sessions at all → new_session."""
        play = TraktPlay(
            history_id=1, watched_at=datetime(2024, 1, 1),
            action="scrobble", media_type="episode",
        )
        results = match_sessions_for_item([play], [])
        assert results[0][1].kind == SessionMatchKind.new_session
        assert results[0][1].session_id is None

    def test_placeholder_consumed_one_to_one(self):
        """Each placeholder is consumed by at most one play."""
        base = datetime(2024, 1, 1)
        plays = [
            TraktPlay(
                history_id=i + 1, watched_at=base + timedelta(days=i),
                action="scrobble", media_type="episode",
            )
            for i in range(3)
        ]
        # Only 2 placeholders; the 3rd play gets new_session
        placeholders = [_placeholder(i + 1) for i in range(2)]
        results = match_sessions_for_item(plays, placeholders)
        kinds = [r[1].kind for r in results]
        assert kinds.count(SessionMatchKind.replace_placeholder) == 2
        assert kinds.count(SessionMatchKind.new_session) == 1

    def test_one_to_one_session_not_double_matched(self):
        """Once a live session is merged, a second play cannot merge to it."""
        play_at = datetime(2024, 1, 1, 12, 0)
        play1 = TraktPlay(history_id=1, watched_at=play_at, action="scrobble", media_type="episode")
        play2 = TraktPlay(
            history_id=2, watched_at=play_at + timedelta(minutes=5),
            action="scrobble", media_type="episode",
        )
        sess = _session(1, started_at=play_at)

        results = match_sessions_for_item([play1, play2], [sess])
        kinds = [r[1].kind for r in results]
        assert kinds.count(SessionMatchKind.merge) == 1
        assert kinds.count(SessionMatchKind.new_session) == 1

    def test_plays_matched_oldest_first(self):
        """Plays are sorted oldest-first; earliest play gets first pick of sessions."""
        base = datetime(2024, 1, 1, 12, 0)
        play_old = TraktPlay(history_id=1, watched_at=base, action="scrobble", media_type="episode")
        play_new = TraktPlay(
            history_id=2, watched_at=base + timedelta(hours=1),
            action="scrobble", media_type="episode",
        )
        sess = _session(1, started_at=base + timedelta(minutes=5))

        # Pass in reverse order to confirm sorting happens
        results = match_sessions_for_item([play_new, play_old], [sess])
        result_map = {r[0].history_id: r[1] for r in results}
        assert result_map[1].kind == SessionMatchKind.merge
        assert result_map[1].session_id == 1
        assert result_map[2].kind == SessionMatchKind.new_session

    def test_empty_plays(self):
        """Empty plays list → empty results."""
        sess = _session(1, started_at=datetime(2024, 1, 1))
        results = match_sessions_for_item([], [sess])
        assert results == []

    def test_gap_seconds_reported_on_merge(self):
        """SessionMatch carries the absolute gap in seconds for merge."""
        sess_at = datetime(2024, 1, 1, 10, 0, 0)
        play_at = sess_at + timedelta(minutes=90)
        sess = _session(1, started_at=sess_at)
        play = TraktPlay(history_id=1, watched_at=play_at, action="scrobble", media_type="episode")

        results = match_sessions_for_item([play], [sess])
        assert results[0][1].gap_seconds == pytest.approx(90 * 60)

    def test_custom_gap_hours_respected(self):
        """The gap_hours parameter overrides the default."""
        play_at = datetime(2024, 1, 1, 12, 0)
        # 2h gap; default 6h would merge, but custom 1h would not
        sess = _session(1, started_at=play_at - timedelta(hours=2))
        play = TraktPlay(history_id=1, watched_at=play_at, action="scrobble", media_type="episode")

        result_default = match_sessions_for_item([play], [sess], gap_hours=6.0)
        result_narrow = match_sessions_for_item([play], [sess], gap_hours=1.0)
        assert result_default[0][1].kind == SessionMatchKind.merge
        assert result_narrow[0][1].kind == SessionMatchKind.new_session

    def test_result_order_matches_input_plays(self):
        """Results list includes one entry per play (order corresponds to sorted plays)."""
        base = datetime(2024, 1, 1)
        plays = [
            TraktPlay(history_id=i + 1, watched_at=base + timedelta(days=i),
                      action="scrobble", media_type="episode")
            for i in range(4)
        ]
        results = match_sessions_for_item(plays, [])
        assert len(results) == 4
        assert all(isinstance(r[0], TraktPlay) for r in results)
        assert all(isinstance(r[1], SessionMatch) for r in results)


# ---------------------------------------------------------------------------
# match_rating
# ---------------------------------------------------------------------------

class TestMatchRating:
    """match_rating() — Trakt wins when both are set."""

    def _rating(self, value: int, media_type: str = "movie") -> TraktRating:
        return TraktRating(
            rated_at=datetime(2024, 1, 1),
            rating=value,
            media_type=media_type,
        )

    def test_trakt_wins_when_both_set(self):
        """
        Applying Trakt ratings: LogSAGA 8, Trakt 6 → would change to 6.

        Note: "would_change=True" means the importer WOULD apply the Trakt
        rating. The user can skip ratings import to keep their LogSAGA rating.
        """
        result = match_rating(self._rating(6), current_userrating=8)
        assert result.would_change is True
        assert result.current_value == 8
        assert result.new_value == 6

    def test_same_rating_no_change(self):
        """Both have the same rating → would_change is False."""
        result = match_rating(self._rating(7), current_userrating=7)
        assert result.would_change is False
        assert result.current_value == 7
        assert result.new_value == 7

    def test_no_logsaga_rating_new_rating(self):
        """LogSAGA has no rating (None), Trakt has one → would_change is True."""
        result = match_rating(self._rating(9), current_userrating=None)
        assert result.would_change is True
        assert result.current_value is None
        assert result.new_value == 9

    def test_trakt_1_replaces_10(self):
        """Full 1–10 range: 1 replaces 10."""
        result = match_rating(self._rating(1), current_userrating=10)
        assert result.would_change is True
        assert result.new_value == 1

    def test_trakt_10_replaces_1(self):
        """Full 1–10 range: 10 replaces 1."""
        result = match_rating(self._rating(10), current_userrating=1)
        assert result.would_change is True
        assert result.new_value == 10

    def test_returns_rating_match_dataclass(self):
        """Return type is RatingMatch with all expected fields."""
        result = match_rating(self._rating(5), current_userrating=3)
        assert isinstance(result, RatingMatch)
        assert hasattr(result, "would_change")
        assert hasattr(result, "current_value")
        assert hasattr(result, "new_value")

    def test_episode_rating(self):
        """Episode ratings work the same way as movie ratings."""
        rating = TraktRating(
            rated_at=datetime(2024, 1, 1),
            rating=8,
            media_type="episode",
            episode_imdb_id="tt1234567",
        )
        result = match_rating(rating, current_userrating=5)
        assert result.would_change is True
        assert result.new_value == 8

    def test_show_rating(self):
        """Show ratings work the same way."""
        rating = TraktRating(
            rated_at=datetime(2024, 1, 1),
            rating=9,
            media_type="show",
            show_tmdb_id=12345,
        )
        result = match_rating(rating, current_userrating=None)
        assert result.would_change is True
        assert result.new_value == 9


# ---------------------------------------------------------------------------
# _closest_within_gap helper (internal function, exposed for unit testing)
# ---------------------------------------------------------------------------

class TestClosestWithinGap:
    """Unit tests for the _closest_within_gap utility."""

    def test_returns_none_when_no_candidates(self):
        result, gap = _closest_within_gap(
            datetime(2024, 1, 1, 12, 0),
            [],
            timedelta(hours=6),
        )
        assert result is None
        assert gap is None

    def test_returns_closest_within_gap(self):
        base = datetime(2024, 1, 1, 12, 0)
        s1 = _session(1, started_at=base - timedelta(hours=5))
        s2 = _session(2, started_at=base - timedelta(hours=1))
        result, gap = _closest_within_gap(base, [s1, s2], timedelta(hours=6))
        assert result is s2
        assert gap == pytest.approx(3600)

    def test_returns_none_when_all_outside_gap(self):
        base = datetime(2024, 1, 1, 12, 0)
        s1 = _session(1, started_at=base - timedelta(hours=10))
        result, gap = _closest_within_gap(base, [s1], timedelta(hours=6))
        assert result is None
        assert gap is None

    def test_exactly_at_boundary_included(self):
        """Gap is ≤ — session exactly at boundary is included."""
        base = datetime(2024, 1, 1, 12, 0)
        s1 = _session(1, started_at=base - timedelta(hours=6))
        result, gap = _closest_within_gap(base, [s1], timedelta(hours=6))
        assert result is s1
        assert gap == pytest.approx(6 * 3600)

    def test_one_second_past_boundary_excluded(self):
        base = datetime(2024, 1, 1, 12, 0, 1)
        s1 = _session(1, started_at=base - timedelta(hours=6, seconds=1))
        result, gap = _closest_within_gap(base, [s1], timedelta(hours=6))
        assert result is None

    def test_future_session_within_gap_included(self):
        """Gap is absolute — a session starting after the play's time is included."""
        base = datetime(2024, 1, 1, 12, 0)
        s1 = _session(1, started_at=base + timedelta(hours=2))
        result, gap = _closest_within_gap(base, [s1], timedelta(hours=6))
        assert result is s1
        assert gap == pytest.approx(2 * 3600)

    def test_single_candidate_returned(self):
        base = datetime(2024, 1, 1, 12, 0)
        s1 = _session(1, started_at=base - timedelta(minutes=30))
        result, gap = _closest_within_gap(base, [s1], timedelta(hours=6))
        assert result is s1
        assert gap == pytest.approx(30 * 60)
