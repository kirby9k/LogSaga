"""
Trakt import service layer.

run_dry_run(export, db)
    Pure matching function: given a TraktExport and a DB session, matches
    every play against existing LogSAGA items and sessions, then returns
    aggregate counts as a TraktDryRunResult. No DB writes.

analyze_upload(file, db, cfg)
    Async entry point for the API endpoint: saves the uploaded ZIP to
    <db_dir>/trakt-imports/<uuid>.zip, calls parse_export(), calls
    run_dry_run(), and returns a TraktDryRunResult with upload_id set.
    The ZIP stays on disk so Phase 4 can commit without a re-upload.
"""

from __future__ import annotations

import os
import shutil
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from logsaga.models import (
    CompletionReason,
    KodiShow,
    MediaItem,
    SessionSource,
    SessionStatus,
    TraktImportBatch,
    TraktImportSession,
    WatchSession,
)
from logsaga.trakt.matcher import TraktMatcher, match_sessions_for_item
from logsaga.trakt.models import (
    ItemRecord,
    SessionMatchKind,
    SessionRecord,
    SessionMatch,
    ShowRecord,
    TraktDryRunResult,
    TraktExport,
    TraktPlay,
)
from logsaga.trakt.parser import parse_export

if TYPE_CHECKING:
    from fastapi import UploadFile
    from logsaga.config import Settings


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _trakt_imports_dir(logsaga_db_path: str) -> Path:
    """Return (and create if necessary) the directory for staged Trakt ZIPs."""
    d = Path(logsaga_db_path).parent / "trakt-imports"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _cleanup_stale(import_dir: Path, max_age_hours: float = 24.0) -> None:
    """Delete any *.zip files older than max_age_hours (best-effort)."""
    cutoff = datetime.utcnow().timestamp() - max_age_hours * 3600
    for f in import_dir.glob("*.zip"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
        except OSError:
            pass


def _str(value: object) -> str:
    """Return the .value of a str-enum, or str(value). Handles both enum and plain str."""
    return value.value if hasattr(value, "value") else str(value)  # type: ignore[union-attr]


# ---------------------------------------------------------------------------
# Core dry-run logic (pure — no file I/O, no upload_id)
# ---------------------------------------------------------------------------

def run_dry_run(export: TraktExport, db: Session, upload_id: str = "") -> TraktDryRunResult:
    """
    Match every play in `export` against the live DB and return aggregate counts.

    No rows are inserted, updated, or deleted.

    Args:
        export:    Fully parsed and post-processed TraktExport.
        db:        Read-only SQLAlchemy Session against the LogSAGA SQLite DB.
        upload_id: UUID of the stored ZIP (set by analyze_upload; empty in tests).

    Returns:
        TraktDryRunResult with counts for items/sessions/ratings.
    """
    # ----- Load DB records (three lightweight selects) -----

    item_rows = db.execute(
        select(
            MediaItem.id,
            MediaItem.media_type,
            MediaItem.imdb_id,
            MediaItem.tmdb_id,
            MediaItem.trakt_id,
            MediaItem.season,
            MediaItem.episode,
            MediaItem.show_id,
        )
    ).all()

    show_rows = db.execute(
        select(
            KodiShow.id,
            KodiShow.tmdb_id,
            KodiShow.imdb_id,
            KodiShow.trakt_id,
        )
    ).all()

    session_rows = db.execute(
        select(
            WatchSession.id,
            WatchSession.media_item_id,
            WatchSession.source,
            WatchSession.started_at,
            WatchSession.trakt_history_id,
        )
    ).all()

    # ----- Convert rows to plain dataclasses -----

    item_records = [
        ItemRecord(
            id=r.id,
            media_type=_str(r.media_type),
            imdb_id=r.imdb_id,
            tmdb_id=r.tmdb_id,
            trakt_id=r.trakt_id,
            season=r.season,
            episode=r.episode,
            show_id=r.show_id,
        )
        for r in item_rows
    ]

    show_records = [
        ShowRecord(
            id=r.id,
            tmdb_id=r.tmdb_id,
            imdb_id=r.imdb_id,
            trakt_id=r.trakt_id,
        )
        for r in show_rows
    ]

    session_records = [
        SessionRecord(
            id=r.id,
            media_item_id=r.media_item_id,
            source=_str(r.source),
            started_at=r.started_at,
            trakt_history_id=r.trakt_history_id,
        )
        for r in session_rows
    ]

    # ----- Build matcher and session index -----

    matcher = TraktMatcher(item_records, show_records)

    sessions_by_item: dict[int, list[SessionRecord]] = defaultdict(list)
    for s in session_records:
        sessions_by_item[s.media_item_id].append(s)

    # ----- Match plays: group by matched item_id -----

    plays_by_item: dict[int, list] = defaultdict(list)
    items_matched = 0
    items_unmatched = 0

    for play in export.plays:
        result = matcher.match_item(play)
        if result is None:
            items_unmatched += 1
        else:
            items_matched += 1
            plays_by_item[result.item_id].append(play)

    # ----- Session matching: tally per item -----

    sessions_skip = 0
    sessions_merge = 0
    sessions_replace_placeholder = 0
    sessions_new_session = 0

    for item_id, plays in plays_by_item.items():
        item_sessions = sessions_by_item.get(item_id, [])
        for _, sm in match_sessions_for_item(plays, item_sessions):
            if sm.kind == SessionMatchKind.skip:
                sessions_skip += 1
            elif sm.kind == SessionMatchKind.merge:
                sessions_merge += 1
            elif sm.kind == SessionMatchKind.replace_placeholder:
                sessions_replace_placeholder += 1
            else:  # new_session
                sessions_new_session += 1

    # ----- Rating totals (full diff deferred to Phase 6) -----

    movie_ratings_count = sum(1 for r in export.ratings if r.media_type == "movie")
    episode_ratings_count = sum(1 for r in export.ratings if r.media_type == "episode")
    show_ratings_count = sum(1 for r in export.ratings if r.media_type == "show")

    return TraktDryRunResult(
        upload_id=upload_id,
        username=export.username,
        plays_raw_count=export.plays_raw_count,
        plays_deduplicated_count=export.plays_deduplicated_count,
        plays_bulk_flagged_count=export.plays_bulk_flagged_count,
        items_matched=items_matched,
        items_unmatched=items_unmatched,
        sessions_skip=sessions_skip,
        sessions_merge=sessions_merge,
        sessions_replace_placeholder=sessions_replace_placeholder,
        sessions_new_session=sessions_new_session,
        movie_ratings_count=movie_ratings_count,
        episode_ratings_count=episode_ratings_count,
        show_ratings_count=show_ratings_count,
    )


# ---------------------------------------------------------------------------
# Upload entry point (called by the API endpoint)
# ---------------------------------------------------------------------------

async def analyze_upload(
    file: "UploadFile",
    db: Session,
    cfg: "Settings",
) -> TraktDryRunResult:
    """
    Save the uploaded Trakt export ZIP, parse it, and dry-run it.

    The ZIP is stored at <db_dir>/trakt-imports/<upload_id>.zip so Phase 4
    can commit without requiring a re-upload. Stale ZIPs (>24 h) are removed
    at the start of each call.

    Returns TraktDryRunResult with upload_id set.
    """
    import_dir = _trakt_imports_dir(cfg.logsaga_db_path)
    _cleanup_stale(import_dir)

    upload_id = str(uuid4())
    zip_path = import_dir / f"{upload_id}.zip"

    try:
        with zip_path.open("wb") as f:
            shutil.copyfileobj(file.file, f)
    except Exception:
        zip_path.unlink(missing_ok=True)
        raise

    export = parse_export(zip_path)
    return run_dry_run(export, db, upload_id=upload_id)


# ---------------------------------------------------------------------------
# Commit helpers
# ---------------------------------------------------------------------------

_EPOCH = datetime(1970, 1, 1)


def _engine_db_path(engine: object) -> str:
    """Extract the SQLite file path from an Engine URL."""
    url = str(engine.url)  # type: ignore[union-attr]
    return url.replace("sqlite:///", "")


def _apply_play(
    play: TraktPlay,
    sm: SessionMatch,
    item_id: int,
    db: Session,
) -> "TraktImportSession | None":
    """
    Apply one (play, SessionMatch) to the DB and return an audit row.

    Returns None for skip (noop). The caller must call db.flush() before
    reading the id of a newly created WatchSession.
    """
    started_at = _EPOCH if play.is_bulk_cluster else play.watched_at

    if sm.kind == SessionMatchKind.skip:
        return None

    if sm.kind == SessionMatchKind.merge:
        assert sm.session_id is not None
        session = db.get(WatchSession, sm.session_id)
        if session is None:
            return None
        orig_history_id = session.trakt_history_id
        session.trakt_history_id = play.history_id
        return TraktImportSession(
            session_id=sm.session_id,
            action="merge",
            is_created=False,
            orig_trakt_history_id=orig_history_id,
        )

    if sm.kind == SessionMatchKind.replace_placeholder:
        assert sm.session_id is not None
        session = db.get(WatchSession, sm.session_id)
        if session is None:
            return None
        orig = TraktImportSession(
            session_id=sm.session_id,
            action="replace_placeholder",
            is_created=False,
            orig_started_at=session.started_at,
            orig_source=_str(session.source),
            orig_status=_str(session.status),
            orig_completion_reason=(
                _str(session.completion_reason)
                if session.completion_reason is not None
                else None
            ),
            orig_trakt_history_id=session.trakt_history_id,
        )
        session.started_at = started_at
        session.last_activity_at = started_at
        session.source = SessionSource.trakt
        session.trakt_history_id = play.history_id
        session.completion_reason = CompletionReason.trakt
        return orig

    # new_session
    new_ws = WatchSession(
        media_item_id=item_id,
        source=SessionSource.trakt,
        started_at=started_at,
        last_activity_at=play.watched_at,
        status=SessionStatus.completed,
        completion_reason=CompletionReason.trakt,
        trakt_history_id=play.history_id,
    )
    db.add(new_ws)
    db.flush()  # populate new_ws.id
    return TraktImportSession(
        session_id=new_ws.id,
        action="new_session",
        is_created=True,
    )


# ---------------------------------------------------------------------------
# Commit entry point (called from background thread)
# ---------------------------------------------------------------------------

def commit_import(batch_id: int, upload_id: str, engine: object) -> None:
    """
    Execute the actual import: apply matched plays to the DB.

    Called via asyncio.to_thread from the route handler. Opens its own SQLAlchemy
    session so it can run safely in a background thread.

    Updates batch.status to "running" at the start, then "done" or "failed" at the end.
    """
    import logging as _logging

    from sqlalchemy.orm import sessionmaker

    log = _logging.getLogger(__name__)
    SessionLocal = sessionmaker(bind=engine)  # type: ignore[call-overload]

    # Mark as running
    with SessionLocal() as db:
        batch = db.get(TraktImportBatch, batch_id)
        if batch is None:
            return
        batch.status = "running"
        db.commit()

    try:
        db_path = _engine_db_path(engine)
        zip_path = _trakt_imports_dir(db_path) / f"{upload_id}.zip"
        if not zip_path.exists():
            raise FileNotFoundError(f"ZIP not found: {zip_path}")

        export = parse_export(zip_path)

        with SessionLocal() as db:
            # ----- Load DB records (same 3 selects as run_dry_run) -----
            item_rows = db.execute(
                select(
                    MediaItem.id,
                    MediaItem.media_type,
                    MediaItem.imdb_id,
                    MediaItem.tmdb_id,
                    MediaItem.trakt_id,
                    MediaItem.season,
                    MediaItem.episode,
                    MediaItem.show_id,
                )
            ).all()
            show_rows = db.execute(
                select(
                    KodiShow.id,
                    KodiShow.tmdb_id,
                    KodiShow.imdb_id,
                    KodiShow.trakt_id,
                )
            ).all()
            session_rows = db.execute(
                select(
                    WatchSession.id,
                    WatchSession.media_item_id,
                    WatchSession.source,
                    WatchSession.started_at,
                    WatchSession.trakt_history_id,
                )
            ).all()

            item_records = [
                ItemRecord(
                    id=r.id,
                    media_type=_str(r.media_type),
                    imdb_id=r.imdb_id,
                    tmdb_id=r.tmdb_id,
                    trakt_id=r.trakt_id,
                    season=r.season,
                    episode=r.episode,
                    show_id=r.show_id,
                )
                for r in item_rows
            ]
            show_records = [
                ShowRecord(
                    id=r.id,
                    tmdb_id=r.tmdb_id,
                    imdb_id=r.imdb_id,
                    trakt_id=r.trakt_id,
                )
                for r in show_rows
            ]
            session_records = [
                SessionRecord(
                    id=r.id,
                    media_item_id=r.media_item_id,
                    source=_str(r.source),
                    started_at=r.started_at,
                    trakt_history_id=r.trakt_history_id,
                )
                for r in session_rows
            ]

            matcher = TraktMatcher(item_records, show_records)
            sessions_by_item: dict[int, list[SessionRecord]] = defaultdict(list)
            for s in session_records:
                sessions_by_item[s.media_item_id].append(s)

            # Match plays → group by item_id
            plays_by_item: dict[int, list[TraktPlay]] = defaultdict(list)
            for play in export.plays:
                result = matcher.match_item(play)
                if result is not None:
                    plays_by_item[result.item_id].append(play)

            # Apply each play and collect audit rows
            audit_rows: list[TraktImportSession] = []
            counts = {
                "skip": 0,
                "merge": 0,
                "replace_placeholder": 0,
                "new_session": 0,
            }
            for item_id, plays in plays_by_item.items():
                item_sessions = sessions_by_item.get(item_id, [])
                for play, sm in match_sessions_for_item(plays, item_sessions):
                    if sm.kind == SessionMatchKind.skip:
                        counts["skip"] += 1
                        continue
                    audit = _apply_play(play, sm, item_id, db)
                    if audit is not None:
                        audit.batch_id = batch_id
                        audit_rows.append(audit)
                        counts[sm.kind.value] += 1

            db.add_all(audit_rows)

            # Update batch
            batch = db.get(TraktImportBatch, batch_id)
            if batch is not None:
                batch.status = "done"
                batch.finished_at = datetime.utcnow()
                batch.sessions_skip = counts["skip"]
                batch.sessions_merge = counts["merge"]
                batch.sessions_replace_placeholder = counts["replace_placeholder"]
                batch.sessions_new_session = counts["new_session"]

            db.commit()
            log.info(
                "trakt commit_import batch=%d done: skip=%d merge=%d replace=%d new=%d",
                batch_id,
                counts["skip"],
                counts["merge"],
                counts["replace_placeholder"],
                counts["new_session"],
            )

    except Exception as exc:
        log.exception("trakt commit_import batch=%d failed: %s", batch_id, exc)
        with SessionLocal() as db:
            batch = db.get(TraktImportBatch, batch_id)
            if batch is not None:
                batch.status = "failed"
                batch.error = str(exc)
                batch.finished_at = datetime.utcnow()
                db.commit()


# ---------------------------------------------------------------------------
# Undo entry point
# ---------------------------------------------------------------------------

def undo_import(batch_id: int, db: Session) -> int:
    """
    Reverse all DB changes from a previous import.

    Returns the number of trakt_import_session rows reversed.
    Raises ValueError if the batch is not in 'done' status.
    """
    batch = db.get(TraktImportBatch, batch_id)
    if batch is None or batch.status != "done":
        raise ValueError(
            f"Batch {batch_id} cannot be undone (status={batch.status if batch else 'not found'})"
        )

    rows = db.query(TraktImportSession).filter_by(batch_id=batch_id).all()
    for row in rows:
        session = db.get(WatchSession, row.session_id)
        if row.is_created:
            if session is not None:
                db.delete(session)
        elif session is not None:
            if row.action == "merge":
                session.trakt_history_id = row.orig_trakt_history_id
            elif row.action == "replace_placeholder":
                session.started_at = row.orig_started_at
                session.last_activity_at = row.orig_started_at
                session.source = row.orig_source
                session.status = row.orig_status
                session.completion_reason = row.orig_completion_reason
                session.trakt_history_id = row.orig_trakt_history_id

    batch.status = "undone"
    batch.finished_at = datetime.utcnow()
    db.commit()
    return len(rows)
