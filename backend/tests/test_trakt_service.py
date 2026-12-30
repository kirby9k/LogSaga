"""
Tests for logsaga.trakt.service.run_dry_run().

Uses in-memory SQLite — no live DB, no file I/O, no uploads.
All fixtures are synthetic (no real titles, no real personal history).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from logsaga.models import Base, KodiShow, KodiState, MediaItem, WatchSession, SessionSource
from logsaga.trakt.models import (
    TraktDryRunResult,
    TraktExport,
    TraktPlay,
    TraktRating,
)
from logsaga.trakt.service import run_dry_run


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def engine():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(eng)
    return eng


@pytest.fixture
def db(engine):
    SessionLocal = sessionmaker(bind=engine)
    with SessionLocal() as session:
        yield session


# ---------------------------------------------------------------------------
# DB helpers — create minimal rows
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime(2024, 1, 1, 0, 0, 0)


def _make_movie(db, tmdb_id: Optional[str] = None, imdb_id: Optional[str] = None,
                trakt_id: Optional[int] = None) -> MediaItem:
    item = MediaItem(
        media_type="movie",
        title="Test Movie",
        kodi_state=KodiState.unwatched,
        tmdb_id=tmdb_id,
        imdb_id=imdb_id,
        trakt_id=trakt_id,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(item)
    db.flush()
    return item


def _make_show(db, tmdb_id: Optional[str] = None, imdb_id: Optional[str] = None) -> KodiShow:
    show = KodiShow(
        title="Test Show",
        kodi_state=KodiState.unwatched,
        tmdb_id=tmdb_id,
        imdb_id=imdb_id,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(show)
    db.flush()
    return show


def _make_episode(db, show_id: int, season: int = 1, episode: int = 1,
                  imdb_id: Optional[str] = None) -> MediaItem:
    item = MediaItem(
        media_type="episode",
        title="Test Episode",
        show_title="Test Show",
        season=season,
        episode=episode,
        show_id=show_id,
        imdb_id=imdb_id,
        kodi_state=KodiState.unwatched,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(item)
    db.flush()
    return item


def _make_session(db, item: MediaItem, source: str = "poll",
                  started_at: Optional[datetime] = None,
                  trakt_history_id: Optional[int] = None) -> WatchSession:
    ws = WatchSession(
        media_item_id=item.id,
        source=source,
        started_at=started_at or _now(),
        last_activity_at=started_at or _now(),
        status="completed",
    )
    if trakt_history_id is not None:
        ws.trakt_history_id = trakt_history_id
    db.add(ws)
    db.flush()
    return ws


# ---------------------------------------------------------------------------
# Export helpers — synthetic TraktExport objects (no file I/O)
# ---------------------------------------------------------------------------

def _movie_play(history_id: int, watched_at: datetime,
                tmdb_id: Optional[int] = None, imdb_id: Optional[str] = None) -> TraktPlay:
    return TraktPlay(
        history_id=history_id,
        watched_at=watched_at,
        action="scrobble",
        media_type="movie",
        movie_tmdb_id=tmdb_id,
        movie_imdb_id=imdb_id,
    )


def _ep_play(history_id: int, watched_at: datetime,
             show_tmdb_id: Optional[int] = None,
             episode_imdb_id: Optional[str] = None,
             season: int = 1, episode: int = 1) -> TraktPlay:
    return TraktPlay(
        history_id=history_id,
        watched_at=watched_at,
        action="scrobble",
        media_type="episode",
        show_tmdb_id=show_tmdb_id,
        episode_imdb_id=episode_imdb_id,
        episode_season=season,
        episode_number=episode,
    )


def _export(plays: list[TraktPlay], ratings: Optional[list[TraktRating]] = None) -> TraktExport:
    return TraktExport(
        username="testuser",
        plays=plays,
        ratings=ratings or [],
        plays_raw_count=len(plays),
        plays_deduplicated_count=0,
        plays_bulk_flagged_count=0,
    )


def _rating(media_type: str) -> TraktRating:
    return TraktRating(
        rated_at=datetime(2024, 1, 1),
        rating=8,
        media_type=media_type,
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestRunDryRunBasic:
    def test_empty_export_empty_db(self, db):
        result = run_dry_run(_export([]), db)
        assert isinstance(result, TraktDryRunResult)
        assert result.items_matched == 0
        assert result.items_unmatched == 0
        assert result.sessions_new_session == 0

    def test_all_matched(self, db):
        """All plays match existing items → items_unmatched == 0."""
        item = _make_movie(db, tmdb_id="100")
        base = datetime(2024, 3, 1, 10, 0)
        plays = [_movie_play(i + 1, base + timedelta(days=i), tmdb_id=100) for i in range(3)]
        result = run_dry_run(_export(plays), db)
        assert result.items_matched == 3
        assert result.items_unmatched == 0

    def test_none_matched_empty_db(self, db):
        """No items in DB → all plays unmatched."""
        plays = [_movie_play(1, datetime(2024, 1, 1), tmdb_id=999)]
        result = run_dry_run(_export(plays), db)
        assert result.items_matched == 0
        assert result.items_unmatched == 1

    def test_mixed_matched_and_unmatched(self, db):
        _make_movie(db, tmdb_id="100")
        plays = [
            _movie_play(1, datetime(2024, 1, 1), tmdb_id=100),   # matched
            _movie_play(2, datetime(2024, 1, 2), tmdb_id=999),   # unmatched
            _movie_play(3, datetime(2024, 1, 3), tmdb_id=100),   # matched
        ]
        result = run_dry_run(_export(plays), db)
        assert result.items_matched == 2
        assert result.items_unmatched == 1

    def test_upload_id_passthrough(self, db):
        """upload_id parameter is passed through to the result."""
        result = run_dry_run(_export([]), db, upload_id="abc-123")
        assert result.upload_id == "abc-123"

    def test_export_stats_passthrough(self, db):
        """plays_raw_count, dedup, bulk are taken from the export, not recomputed."""
        export = TraktExport(
            username="myuser",
            plays=[],
            ratings=[],
            plays_raw_count=500,
            plays_deduplicated_count=10,
            plays_bulk_flagged_count=25,
        )
        result = run_dry_run(export, db)
        assert result.username == "myuser"
        assert result.plays_raw_count == 500
        assert result.plays_deduplicated_count == 10
        assert result.plays_bulk_flagged_count == 25


class TestRunDryRunSessionCounts:
    """Session matching tallied correctly for matched items."""

    def test_already_imported_skip(self, db):
        item = _make_movie(db, tmdb_id="100")
        # Session already has the trakt_history_id from a previous import
        _make_session(db, item, trakt_history_id=42)
        play = _movie_play(42, datetime(2024, 1, 1), tmdb_id=100)
        result = run_dry_run(_export([play]), db)
        assert result.sessions_skip == 1
        assert result.sessions_merge == 0
        assert result.sessions_new_session == 0

    def test_merge_into_existing_session(self, db):
        """Play within 6h of an existing session → merge."""
        item = _make_movie(db, tmdb_id="200")
        sess_at = datetime(2024, 5, 10, 20, 0, 0)
        _make_session(db, item, started_at=sess_at)
        # Trakt play 2h later — within 6h gap → merge
        play = _movie_play(1, sess_at + timedelta(hours=2), tmdb_id=200)
        result = run_dry_run(_export([play]), db)
        assert result.sessions_merge == 1
        assert result.sessions_new_session == 0

    def test_replace_placeholder(self, db):
        """Play vs a backfill_prior session → replace_placeholder."""
        item = _make_movie(db, imdb_id="tt1111111")
        _make_session(db, item, source="backfill_prior",
                      started_at=datetime(1970, 1, 1))
        play = _movie_play(1, datetime(2019, 3, 2, 20, 0), imdb_id="tt1111111")
        result = run_dry_run(_export([play]), db)
        assert result.sessions_replace_placeholder == 1
        assert result.sessions_new_session == 0

    def test_new_session_no_existing_sessions(self, db):
        """Item exists but has no sessions → new_session."""
        _make_movie(db, tmdb_id="300")
        play = _movie_play(1, datetime(2024, 2, 1), tmdb_id=300)
        result = run_dry_run(_export([play]), db)
        assert result.sessions_new_session == 1

    def test_mixed_session_kinds(self, db):
        """5 plays, 3 sessions — 3 merges + 2 new_sessions."""
        item = _make_movie(db, tmdb_id="400")
        base = datetime(2024, 3, 1, 10, 0)
        # 3 sessions close to plays 0,1,2
        for i in range(3):
            _make_session(db, item, started_at=base + timedelta(days=i, minutes=5))
        plays = [_movie_play(i + 1, base + timedelta(days=i), tmdb_id=400) for i in range(5)]
        result = run_dry_run(_export(plays), db)
        assert result.sessions_merge == 3
        assert result.sessions_new_session == 2

    def test_episode_matching_via_show_tmdb(self, db):
        """Episodes matched via show tmdb_id + season + episode."""
        show = _make_show(db, tmdb_id="500")
        ep = _make_episode(db, show.id, season=1, episode=3)
        play = _ep_play(1, datetime(2024, 1, 1), show_tmdb_id=500, season=1, episode=3)
        result = run_dry_run(_export([play]), db)
        assert result.items_matched == 1
        assert result.items_unmatched == 0
        assert result.sessions_new_session == 1

    def test_episode_matching_via_imdb(self, db):
        """Episodes matched via episode imdb_id."""
        show = _make_show(db, tmdb_id="600")
        _make_episode(db, show.id, imdb_id="tt9999999")
        play = _ep_play(1, datetime(2024, 1, 1), episode_imdb_id="tt9999999")
        result = run_dry_run(_export([play]), db)
        assert result.items_matched == 1

    def test_multiple_items_sessions_isolated(self, db):
        """Session matching is per-item — sessions from one item don't affect another."""
        item_a = _make_movie(db, tmdb_id="1")
        item_b = _make_movie(db, tmdb_id="2")
        base = datetime(2024, 1, 1, 12, 0)
        _make_session(db, item_a, started_at=base)
        _make_session(db, item_b, started_at=base)
        plays = [
            _movie_play(1, base + timedelta(minutes=5), tmdb_id=1),
            _movie_play(2, base + timedelta(minutes=5), tmdb_id=2),
        ]
        result = run_dry_run(_export(plays), db)
        assert result.sessions_merge == 2
        assert result.sessions_new_session == 0


class TestRunDryRunRatings:
    """Rating totals from the export."""

    def test_movie_ratings_counted(self, db):
        ratings = [_rating("movie") for _ in range(5)]
        result = run_dry_run(_export([], ratings=ratings), db)
        assert result.movie_ratings_count == 5
        assert result.episode_ratings_count == 0
        assert result.show_ratings_count == 0

    def test_episode_ratings_counted(self, db):
        ratings = [_rating("episode") for _ in range(3)]
        result = run_dry_run(_export([], ratings=ratings), db)
        assert result.episode_ratings_count == 3

    def test_show_ratings_counted(self, db):
        ratings = [_rating("show") for _ in range(7)]
        result = run_dry_run(_export([], ratings=ratings), db)
        assert result.show_ratings_count == 7

    def test_mixed_ratings(self, db):
        ratings = (
            [_rating("movie")] * 10
            + [_rating("episode")] * 20
            + [_rating("show")] * 5
        )
        result = run_dry_run(_export([], ratings=ratings), db)
        assert result.movie_ratings_count == 10
        assert result.episode_ratings_count == 20
        assert result.show_ratings_count == 5

    def test_no_ratings(self, db):
        result = run_dry_run(_export([]), db)
        assert result.movie_ratings_count == 0
        assert result.episode_ratings_count == 0
        assert result.show_ratings_count == 0


class TestRunDryRunBulkCluster:
    """Bulk-flagged plays are reflected in plays_bulk_flagged_count."""

    def test_bulk_flagged_count_from_export(self, db):
        """plays_bulk_flagged_count comes from TraktExport, not recomputed."""
        export = TraktExport(
            username="u",
            plays=[],
            ratings=[],
            plays_raw_count=50,
            plays_deduplicated_count=0,
            plays_bulk_flagged_count=15,
        )
        result = run_dry_run(export, db)
        assert result.plays_bulk_flagged_count == 15
