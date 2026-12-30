"""
Tests for logsaga.trakt.service.commit_import() and undo_import().

Uses in-memory SQLite — no live DB, no file I/O beyond the temporary ZIP files
needed to exercise commit_import (which must re-parse the export from disk).
All fixtures are synthetic (no real titles, no real personal history).
"""

from __future__ import annotations

import io
import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from logsaga.models import (
    Base,
    CompletionReason,
    KodiShow,
    KodiState,
    MediaItem,
    SessionSource,
    SessionStatus,
    TraktImportBatch,
    TraktImportSession,
    WatchSession,
)
from logsaga.trakt.models import TraktPlay
from logsaga.trakt.service import (
    _enrich_unmatched_plays,
    commit_import,
    undo_import,
)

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
# DB helpers
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime(2024, 1, 1, 12, 0, 0)


def _make_movie(db, tmdb_id: str | None = None, imdb_id: str | None = None) -> MediaItem:
    item = MediaItem(
        media_type="movie",
        title="Test Movie",
        kodi_state=KodiState.unwatched,
        tmdb_id=tmdb_id,
        imdb_id=imdb_id,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(item)
    db.flush()
    return item


def _make_show(db, tmdb_id: str | None = None) -> KodiShow:
    show = KodiShow(
        title="Test Show",
        kodi_state=KodiState.unwatched,
        tmdb_id=tmdb_id,
        created_at=_now(),
        updated_at=_now(),
    )
    db.add(show)
    db.flush()
    return show


def _make_session(
    db,
    item: MediaItem,
    source: str = "poll",
    started_at: datetime | None = None,
    trakt_history_id: int | None = None,
    status: str = "completed",
    completion_reason: str | None = None,
) -> WatchSession:
    ws = WatchSession(
        media_item_id=item.id,
        source=source,
        started_at=started_at or _now(),
        last_activity_at=started_at or _now(),
        status=status,
        completion_reason=completion_reason,
        trakt_history_id=trakt_history_id,
    )
    db.add(ws)
    db.flush()
    return ws


def _make_batch(db, engine, upload_id: str = "test-uid") -> TraktImportBatch:
    batch = TraktImportBatch(
        upload_id=upload_id,
        status="pending",
        started_at=_now(),
    )
    db.add(batch)
    db.commit()
    db.refresh(batch)
    return batch


# ---------------------------------------------------------------------------
# ZIP helper — builds a minimal valid Trakt export ZIP
# ---------------------------------------------------------------------------

def _movie_entry(
    history_id: int,
    watched_at: str,
    tmdb_id: int = 100,
    imdb_id: str = "tt0000001",
) -> dict:
    return {
        "id": history_id,
        "watched_at": watched_at,
        "action": "scrobble",
        "type": "movie",
        "movie": {
            "title": "Test Movie",
            "year": 2024,
            "ids": {
                "tmdb": tmdb_id,
                "imdb": imdb_id,
                "trakt": history_id * 10,
                "slug": "test-movie",
            },
        },
    }


def _make_zip(plays: list[dict], username: str = "testuser") -> Path:
    """Create a minimal Trakt export ZIP on disk and return its Path."""
    buf = io.BytesIO()
    folder = f"trakt-export-{username}/"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for page_num, start in enumerate(range(0, max(len(plays), 1), 250), 1):
            chunk = plays[start: start + 250]
            zf.writestr(f"{folder}watched-history-{page_num}.json", json.dumps(chunk))
        zf.writestr(f"{folder}user-profile.json", json.dumps({"username": username}))
    fd, name = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    tmp = Path(name)
    tmp.write_bytes(buf.getvalue())
    return tmp


def _stage_zip(engine, plays: list[dict], upload_id: str) -> Path:
    """
    Place a ZIP in the trakt-imports directory the engine would use,
    and return the path.
    """
    from logsaga.trakt.service import _engine_db_path, _trakt_imports_dir
    db_path = _engine_db_path(engine)
    import_dir = _trakt_imports_dir(db_path)
    zip_path = import_dir / f"{upload_id}.zip"
    tmp = _make_zip(plays)
    # shutil.move handles cross-drive moves on Windows (os.rename cannot)
    shutil.move(str(tmp), zip_path)
    return zip_path


# ---------------------------------------------------------------------------
# Tests — commit actions
# ---------------------------------------------------------------------------

class TestCommitNewSession:
    def test_creates_watch_session(self, engine, db):
        """new_session play inserts a WatchSession with source=trakt."""
        item = _make_movie(db, tmdb_id="100")
        db.commit()
        uid = "uid-new-sess"
        plays = [_movie_entry(1, "2024-03-01T20:00:00.000Z", tmdb_id=100)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            sessions = db.query(WatchSession).filter_by(media_item_id=item.id).all()
            assert len(sessions) == 1
            ws = sessions[0]
            assert ws.source == SessionSource.trakt
            assert ws.status == SessionStatus.completed
            assert ws.completion_reason == CompletionReason.trakt
            assert ws.trakt_history_id == 1
        finally:
            zip_path.unlink(missing_ok=True)

    def test_audit_row_recorded(self, engine, db):
        """new_session creates a TraktImportSession(is_created=True)."""
        _make_movie(db, tmdb_id="200")
        db.commit()
        uid = "uid-audit-new"
        plays = [_movie_entry(2, "2024-03-02T20:00:00.000Z", tmdb_id=200)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            rows = db.query(TraktImportSession).filter_by(batch_id=batch.id).all()
            assert len(rows) == 1
            assert rows[0].action == "new_session"
            assert bool(rows[0].is_created)  # SQLite stores as int 1
        finally:
            zip_path.unlink(missing_ok=True)


class TestCommitMerge:
    def test_sets_trakt_history_id(self, engine, db):
        """merge play sets trakt_history_id on the existing session."""
        item = _make_movie(db, tmdb_id="300")
        ws = _make_session(db, item, started_at=datetime(2024, 3, 1, 19, 0))
        db.commit()
        ws_id = ws.id
        uid = "uid-merge"
        plays = [_movie_entry(5, "2024-03-01T20:00:00.000Z", tmdb_id=300)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            updated = db.get(WatchSession, ws_id)
            assert updated.trakt_history_id == 5
        finally:
            zip_path.unlink(missing_ok=True)

    def test_audit_row_recorded(self, engine, db):
        """merge records TraktImportSession(action=merge, orig_trakt_history_id=None)."""
        item = _make_movie(db, tmdb_id="400")
        _make_session(db, item, started_at=datetime(2024, 3, 1, 19, 0))
        db.commit()
        uid = "uid-merge-audit"
        plays = [_movie_entry(6, "2024-03-01T20:00:00.000Z", tmdb_id=400)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            rows = db.query(TraktImportSession).filter_by(batch_id=batch.id).all()
            assert len(rows) == 1
            row = rows[0]
            assert row.action == "merge"
            assert not bool(row.is_created)  # SQLite stores as int 0
            assert row.orig_trakt_history_id is None
        finally:
            zip_path.unlink(missing_ok=True)


class TestCommitReplacePlaceholder:
    def test_updates_session_fields(self, engine, db):
        """replace_placeholder updates source, started_at, trakt_history_id, completion_reason."""
        item = _make_movie(db, imdb_id="tt1111111")
        ws = _make_session(
            db, item,
            source="backfill_prior",
            started_at=datetime(1970, 1, 1),
            status="completed",
        )
        db.commit()
        ws_id = ws.id
        uid = "uid-replace"
        plays = [_movie_entry(7, "2019-05-10T20:00:00.000Z", imdb_id="tt1111111")]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            updated = db.get(WatchSession, ws_id)
            assert updated.source == SessionSource.trakt
            assert updated.trakt_history_id == 7
            assert updated.completion_reason == CompletionReason.trakt
            assert updated.started_at.year == 2019
        finally:
            zip_path.unlink(missing_ok=True)

    def test_orig_values_saved(self, engine, db):
        """replace_placeholder stores original field values in TraktImportSession."""
        item = _make_movie(db, imdb_id="tt2222222")
        _make_session(
            db, item,
            source="backfill_prior",
            started_at=datetime(1970, 1, 1),
            status="completed",
        )
        db.commit()
        uid = "uid-replace-orig"
        plays = [_movie_entry(8, "2019-05-11T20:00:00.000Z", imdb_id="tt2222222")]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            rows = db.query(TraktImportSession).filter_by(batch_id=batch.id).all()
            assert len(rows) == 1
            row = rows[0]
            assert row.action == "replace_placeholder"
            assert row.orig_source == "backfill_prior"
            assert row.orig_started_at == datetime(1970, 1, 1)
            assert row.orig_trakt_history_id is None
        finally:
            zip_path.unlink(missing_ok=True)


class TestCommitSkip:
    def test_skip_not_recorded_in_import_session(self, engine, db):
        """Already-imported plays (trakt_history_id match) don't create TraktImportSession rows."""
        item = _make_movie(db, tmdb_id="500")
        _make_session(db, item, trakt_history_id=99)
        db.commit()
        uid = "uid-skip"
        plays = [_movie_entry(99, "2024-03-01T20:00:00.000Z", tmdb_id=500)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            rows = db.query(TraktImportSession).filter_by(batch_id=batch.id).all()
            assert rows == []
            updated = db.get(TraktImportBatch, batch.id)
            assert updated.sessions_skip == 1
        finally:
            zip_path.unlink(missing_ok=True)


class TestCommitBulkCluster:
    def test_bulk_cluster_started_at_1970(self, engine, db):
        """Bulk-cluster plays create new_sessions with started_at = datetime(1970, 1, 1).

        Bulk clustering is per-timestamp across ALL plays (not per-item).
        Dedup removes same-timestamp plays for the SAME item, so we need 5 different
        items all watched at the same timestamp to trigger the bulk-cluster flag.
        """
        # 5 different movies — each with one play at the same timestamp
        same_ts = "2024-01-15T10:00:00.000Z"
        tmdb_ids = [601, 602, 603, 604, 605]
        items = [_make_movie(db, tmdb_id=str(tid)) for tid in tmdb_ids]
        db.commit()
        uid = "uid-bulk"
        plays = [
            _movie_entry(i + 1, same_ts, tmdb_id=tmdb_ids[i])
            for i in range(5)
        ]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            # All 5 plays are bulk-cluster → all new_sessions get started_at = 1970-01-01
            for item in items:
                sessions = db.query(WatchSession).filter_by(media_item_id=item.id).all()
                assert len(sessions) == 1
                assert sessions[0].started_at == datetime(1970, 1, 1), (
                    f"Expected 1970 sentinel for item {item.tmdb_id}, "
                    f"got {sessions[0].started_at}"
                )
        finally:
            zip_path.unlink(missing_ok=True)


class TestCommitBatchStatus:
    def test_batch_status_done_on_success(self, engine, db):
        """batch.status is set to 'done' after successful commit."""
        _make_movie(db, tmdb_id="700")
        db.commit()
        uid = "uid-status-done"
        plays = [_movie_entry(10, "2024-04-01T12:00:00.000Z", tmdb_id=700)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            updated = db.get(TraktImportBatch, batch.id)
            assert updated.status == "done"
            assert updated.finished_at is not None
        finally:
            zip_path.unlink(missing_ok=True)

    def test_batch_status_failed_if_zip_missing(self, engine, db):
        """batch.status is set to 'failed' if the ZIP file does not exist."""
        db.commit()
        batch = _make_batch(db, engine, "nonexistent-uid")
        commit_import(batch.id, "nonexistent-uid", engine)
        db.expire_all()
        updated = db.get(TraktImportBatch, batch.id)
        assert updated.status == "failed"
        assert updated.error is not None
        assert updated.finished_at is not None


# ---------------------------------------------------------------------------
# Tests — undo
# ---------------------------------------------------------------------------

class TestUndo:
    def test_undo_new_session_deleted(self, engine, db):
        """undo deletes the WatchSession created by new_session."""
        item = _make_movie(db, tmdb_id="800")
        db.commit()
        uid = "uid-undo-new"
        plays = [_movie_entry(20, "2024-05-01T18:00:00.000Z", tmdb_id=800)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            sessions_before = db.query(WatchSession).filter_by(media_item_id=item.id).count()
            assert sessions_before == 1
            undo_import(batch.id, db)
            db.expire_all()
            sessions_after = db.query(WatchSession).filter_by(media_item_id=item.id).count()
            assert sessions_after == 0
        finally:
            zip_path.unlink(missing_ok=True)

    def test_undo_merge_restored(self, engine, db):
        """undo clears trakt_history_id back to NULL for merged sessions."""
        item = _make_movie(db, tmdb_id="900")
        ws = _make_session(db, item, started_at=datetime(2024, 5, 1, 17, 30))
        db.commit()
        ws_id = ws.id
        uid = "uid-undo-merge"
        plays = [_movie_entry(21, "2024-05-01T18:00:00.000Z", tmdb_id=900)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            # Confirm merge happened
            merged = db.get(WatchSession, ws_id)
            assert merged.trakt_history_id == 21
            undo_import(batch.id, db)
            db.expire_all()
            restored = db.get(WatchSession, ws_id)
            assert restored.trakt_history_id is None
        finally:
            zip_path.unlink(missing_ok=True)

    def test_undo_replace_placeholder_restored(self, engine, db):
        """undo restores orig_started_at, orig_source, orig_completion_reason."""
        item = _make_movie(db, imdb_id="tt3333333")
        ws = _make_session(
            db, item,
            source="backfill_prior",
            started_at=datetime(1970, 1, 1),
            status="completed",
        )
        db.commit()
        ws_id = ws.id
        uid = "uid-undo-replace"
        plays = [_movie_entry(22, "2015-06-20T20:00:00.000Z", imdb_id="tt3333333")]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            undo_import(batch.id, db)
            db.expire_all()
            restored = db.get(WatchSession, ws_id)
            assert restored.source == SessionSource.backfill_prior
            assert restored.started_at == datetime(1970, 1, 1)
            assert restored.trakt_history_id is None
        finally:
            zip_path.unlink(missing_ok=True)

    def test_undo_batch_status_undone(self, engine, db):
        """batch.status is set to 'undone' after successful undo."""
        _make_movie(db, tmdb_id="1000")
        db.commit()
        uid = "uid-undo-status"
        plays = [_movie_entry(30, "2024-06-01T18:00:00.000Z", tmdb_id=1000)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            updated = db.get(TraktImportBatch, batch.id)
            assert updated.status == "done"
            undo_import(batch.id, db)
            db.expire_all()
            after = db.get(TraktImportBatch, batch.id)
            assert after.status == "undone"
        finally:
            zip_path.unlink(missing_ok=True)

    def test_undo_wrong_status_raises(self, db):
        """undo raises ValueError if batch.status is not 'done'."""
        batch = TraktImportBatch(
            upload_id="x",
            status="running",
            started_at=_now(),
        )
        db.add(batch)
        db.commit()
        with pytest.raises(ValueError, match="cannot be undone"):
            undo_import(batch.id, db)

    def test_undo_all_skips_safe(self, engine, db):
        """A batch containing only skips can be 'undone' (0 rows, status=undone)."""
        item = _make_movie(db, tmdb_id="1100")
        _make_session(db, item, trakt_history_id=50)
        db.commit()
        uid = "uid-skip-only"
        plays = [_movie_entry(50, "2024-07-01T18:00:00.000Z", tmdb_id=1100)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            commit_import(batch.id, uid, engine)
            db.expire_all()
            updated = db.get(TraktImportBatch, batch.id)
            assert updated.status == "done"
            assert updated.sessions_skip == 1
            count = undo_import(batch.id, db)
            assert count == 0
            db.expire_all()
            after = db.get(TraktImportBatch, batch.id)
            assert after.status == "undone"
        finally:
            zip_path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# Tests — Phase 5: TMDB enrichment for unmatched plays
#
# These tests call _enrich_unmatched_plays() directly with synthetic TMDB data
# dicts, avoiding real HTTP calls to TMDB.
# ---------------------------------------------------------------------------

def _synthetic_movie_data(title: str = "New Movie", tmdb_id: int = 500) -> dict:
    """Minimal TMDB movie detail dict (like what movie_detail() returns)."""
    return {
        "id": tmdb_id,
        "title": title,
        "overview": "A test movie.",
        "release_date": "2020-05-01",
        "runtime": 120,
        "genres": [{"id": 28, "name": "Action"}],
        "poster_path": "/poster.jpg",
        "backdrop_path": "/backdrop.jpg",
        "imdb_id": "tt9999001",
        "credits": {
            "crew": [
                {"job": "Director", "name": "Test Director"},
            ]
        },
    }


def _synthetic_tv_data(title: str = "New Show", tmdb_id: int = 600) -> dict:
    """Minimal TMDB TV show detail dict."""
    return {
        "id": tmdb_id,
        "name": title,
        "overview": "A test show.",
        "first_air_date": "2019-01-01",
        "status": "Ended",
        "genres": [{"id": 18, "name": "Drama"}],
        "poster_path": "/tvposter.jpg",
        "backdrop_path": "/tvbackdrop.jpg",
    }


def _synthetic_season_data(show_tmdb_id: int, season: int, ep_count: int = 3) -> dict:
    """Minimal TMDB season detail dict with ep_count episodes."""
    return {
        "id": show_tmdb_id * 100 + season,
        "season_number": season,
        "episodes": [
            {
                "episode_number": ep_num,
                "name": f"Episode {ep_num}",
                "overview": f"Overview of episode {ep_num}.",
                "air_date": f"2019-0{ep_num}-01",
                "runtime": 45,
                "still_path": f"/still_s{season}e{ep_num}.jpg",
            }
            for ep_num in range(1, ep_count + 1)
        ],
    }


def _make_unmatched_movie_play(history_id: int, tmdb_id: int = 500) -> TraktPlay:
    """Build a TraktPlay for an unmatched movie (not in DB)."""
    return TraktPlay(
        history_id=history_id,
        watched_at=datetime(2024, 4, 1, 20, 0, 0),
        action="scrobble",
        media_type="movie",
        movie_tmdb_id=tmdb_id,
        movie_imdb_id="tt9999001",
        movie_trakt_id=history_id * 10,
        movie_slug="new-movie-2020",
        movie_title="New Movie",
        movie_year=2020,
    )


def _make_unmatched_episode_play(
    history_id: int,
    show_tmdb_id: int = 600,
    season: int = 1,
    episode: int = 2,
) -> TraktPlay:
    """Build a TraktPlay for an unmatched episode (not in DB)."""
    return TraktPlay(
        history_id=history_id,
        watched_at=datetime(2024, 4, 2, 21, 0, 0),
        action="scrobble",
        media_type="episode",
        show_tmdb_id=show_tmdb_id,
        show_imdb_id="tt0000600",
        show_trakt_id=show_tmdb_id * 10,
        show_slug="new-show",
        show_title="New Show",
        show_year=2019,
        episode_season=season,
        episode_number=episode,
        episode_trakt_id=history_id * 100,
        episode_imdb_id=f"tt000060{season}{episode:02d}",
    )


class TestEnrichUnmatched:
    """Tests for _enrich_unmatched_plays() — Phase 5 TMDB enrichment."""

    def test_enrich_new_movie_creates_item_and_session(self, db):
        """A movie play with TMDB data creates a new MediaItem and WatchSession."""
        play = _make_unmatched_movie_play(history_id=101, tmdb_id=501)
        movie_data = {501: _synthetic_movie_data("Alpha Movie", tmdb_id=501)}
        batch = TraktImportBatch(upload_id="x", status="running", started_at=_now())
        db.add(batch)
        db.flush()

        counts = {"skip": 0, "merge": 0, "replace_placeholder": 0, "new_session": 0}
        items_created = _enrich_unmatched_plays(
            db, [play], movie_data, {}, {}, batch.id, counts
        )

        assert items_created == 1
        assert counts["new_session"] == 1

        # MediaItem was created
        item = db.query(MediaItem).filter_by(media_type="movie", tmdb_id="501").first()
        assert item is not None
        assert item.title == "Alpha Movie"
        assert item.trakt_id == 1010  # history_id * 10
        assert item.trakt_slug == "new-movie-2020"
        assert item.imdb_id == "tt9999001"
        assert item.runtime_s == 7200  # 120 min
        assert item.kodi_state == KodiState.watched

        # WatchSession was created
        sessions = db.query(WatchSession).filter_by(media_item_id=item.id).all()
        assert len(sessions) == 1
        ws = sessions[0]
        assert ws.source == SessionSource.trakt
        assert ws.completion_reason == CompletionReason.trakt
        assert ws.trakt_history_id == 101

        # Audit row recorded
        audit = db.query(TraktImportSession).filter_by(batch_id=batch.id).first()
        assert audit is not None
        assert audit.action == "new_session"
        assert bool(audit.is_created) is True

    def test_enrich_movie_no_tmdb_data_skipped(self, db):
        """If no TMDB data is available for a play, it is silently skipped."""
        play = _make_unmatched_movie_play(history_id=102, tmdb_id=502)
        # movie_data is empty — no entry for tmdb_id 502
        batch = TraktImportBatch(upload_id="x2", status="running", started_at=_now())
        db.add(batch)
        db.flush()

        counts = {"skip": 0, "merge": 0, "replace_placeholder": 0, "new_session": 0}
        items_created = _enrich_unmatched_plays(
            db, [play], {}, {}, {}, batch.id, counts
        )

        assert items_created == 0
        assert counts["new_session"] == 0
        assert db.query(MediaItem).filter_by(media_type="movie", tmdb_id="502").first() is None

    def test_enrich_new_episode_creates_show_item_session(self, db):
        """An episode play with TMDB data creates KodiShow + MediaItem + WatchSession."""
        play = _make_unmatched_episode_play(history_id=103, show_tmdb_id=601, season=1, episode=2)
        show_data = {601: _synthetic_tv_data("Beta Show", tmdb_id=601)}
        season_data = {(601, 1): _synthetic_season_data(601, 1, ep_count=3)}
        batch = TraktImportBatch(upload_id="x3", status="running", started_at=_now())
        db.add(batch)
        db.flush()

        counts = {"skip": 0, "merge": 0, "replace_placeholder": 0, "new_session": 0}
        items_created = _enrich_unmatched_plays(
            db, [play], {}, show_data, season_data, batch.id, counts
        )

        assert items_created == 1
        assert counts["new_session"] == 1

        # KodiShow created
        show = db.query(KodiShow).filter_by(tmdb_id="601").first()
        assert show is not None
        assert show.title == "Beta Show"
        assert show.trakt_id == 6010

        # MediaItem created
        item = db.query(MediaItem).filter_by(
            media_type="episode", tmdb_id="601", season=1, episode=2
        ).first()
        assert item is not None
        assert item.show_id == show.id
        assert item.imdb_id == play.episode_imdb_id

        # WatchSession
        ws = db.query(WatchSession).filter_by(media_item_id=item.id).first()
        assert ws is not None
        assert ws.trakt_history_id == 103

    def test_enrich_episode_ep_not_in_season_skipped(self, db):
        """If the episode number is not in the season data, the play is skipped."""
        # Season data has episodes 1-2 only; play asks for episode 9
        play = _make_unmatched_episode_play(history_id=104, show_tmdb_id=602, season=1, episode=9)
        show_data = {602: _synthetic_tv_data("Gamma Show", tmdb_id=602)}
        season_data = {(602, 1): _synthetic_season_data(602, 1, ep_count=2)}
        batch = TraktImportBatch(upload_id="x4", status="running", started_at=_now())
        db.add(batch)
        db.flush()

        counts = {"skip": 0, "merge": 0, "replace_placeholder": 0, "new_session": 0}
        items_created = _enrich_unmatched_plays(
            db, [play], {}, show_data, season_data, batch.id, counts
        )

        assert items_created == 0
        assert counts["new_session"] == 0

    def test_enrich_existing_item_not_counted_as_new(self, db):
        """If the item already exists (previous import), items_created is 0."""
        # Create the item first
        existing = MediaItem(
            media_type="movie",
            title="Pre-existing",
            tmdb_id="503",
            kodi_state=KodiState.unwatched,
            created_at=_now(),
            updated_at=_now(),
        )
        db.add(existing)
        db.flush()

        play = _make_unmatched_movie_play(history_id=105, tmdb_id=503)
        movie_data = {503: _synthetic_movie_data("Pre-existing", tmdb_id=503)}
        batch = TraktImportBatch(upload_id="x5", status="running", started_at=_now())
        db.add(batch)
        db.flush()

        counts = {"skip": 0, "merge": 0, "replace_placeholder": 0, "new_session": 0}
        items_created = _enrich_unmatched_plays(
            db, [play], movie_data, {}, {}, batch.id, counts
        )

        # Session is still created (counts as new_session), but item was not created
        assert items_created == 0
        assert counts["new_session"] == 1

    def test_commit_without_tmdb_key_unmatched_not_enriched(self, engine, db):
        """commit_import without tmdb_api_key leaves unmatched plays unprocessed."""
        # No MediaItem for tmdb_id=9999 — the play will be unmatched
        uid = "uid-no-tmdb"
        plays = [_movie_entry(201, "2024-08-01T18:00:00.000Z", tmdb_id=9999)]
        zip_path = _stage_zip(engine, plays, uid)
        try:
            batch = _make_batch(db, engine, uid)
            # No tmdb_api_key → enrichment disabled
            commit_import(batch.id, uid, engine)
            db.expire_all()
            updated = db.get(TraktImportBatch, batch.id)
            assert updated.status == "done"
            assert updated.sessions_new_session == 0
            assert updated.items_created == 0
            # No MediaItem was created
            assert db.query(MediaItem).filter_by(tmdb_id="9999").first() is None
        finally:
            zip_path.unlink(missing_ok=True)
