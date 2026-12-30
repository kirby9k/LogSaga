"""
Trakt export parser — reads JSON files and returns structured data.

Two entry points:
  parse_export(path)         — read a ZIP or unzipped export directory
  parse_history_entries(raw) — pure function; converts list[dict] → list[TraktPlay]
  parse_rating_entries(raw)  — pure function; converts list[dict] → list[TraktRating]

Post-processing (called automatically by parse_export):
  dedup_plays(plays)         — remove within-60-min Trakt duplicates for the same item
  flag_bulk_clusters(plays)  — set is_bulk_cluster=True where ≥ 5 plays share one second
"""

from __future__ import annotations

import json
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from logsaga.trakt.models import (
    BULK_CLUSTER_THRESHOLD,
    DEDUP_WINDOW_MINUTES,
    TraktExport,
    TraktPlay,
    TraktRating,
)


# ---------------------------------------------------------------------------
# Timestamp parsing
# ---------------------------------------------------------------------------

def _parse_utc(s: str) -> datetime:
    """Parse an ISO 8601 UTC timestamp to a naive UTC datetime.

    Trakt format: "2026-11-16T19:53:00.000Z"
    Python 3.11+ fromisoformat handles the Z suffix directly.
    """
    dt = datetime.fromisoformat(s)
    # fromisoformat on Python 3.11+ returns an aware datetime when Z/+00:00 present
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


# ---------------------------------------------------------------------------
# Pure parsing functions (no file I/O)
# ---------------------------------------------------------------------------

def parse_history_entries(entries: list[dict]) -> list[TraktPlay]:
    """Convert raw watched-history JSON dicts to TraktPlay dataclasses.

    Unknown/missing ID fields are stored as None.
    Entries with an unrecognised 'type' are silently skipped.
    """
    plays: list[TraktPlay] = []

    for entry in entries:
        media_type = entry.get("type")
        if media_type not in ("movie", "episode"):
            continue

        try:
            history_id = int(entry["id"])
            watched_at = _parse_utc(entry["watched_at"])
        except (KeyError, ValueError):
            continue

        action = entry.get("action", "")

        if media_type == "movie":
            movie = entry.get("movie") or {}
            ids = movie.get("ids") or {}
            plays.append(TraktPlay(
                history_id=history_id,
                watched_at=watched_at,
                action=action,
                media_type="movie",
                movie_tmdb_id=_to_int(ids.get("tmdb")),
                movie_imdb_id=_nonempty(ids.get("imdb")),
                movie_trakt_id=_to_int(ids.get("trakt")),
                movie_slug=_nonempty(ids.get("slug")),
                movie_title=movie.get("title") or "",
                movie_year=_to_int(movie.get("year")),
            ))

        else:  # episode
            ep = entry.get("episode") or {}
            ep_ids = ep.get("ids") or {}
            show = entry.get("show") or {}
            show_ids = show.get("ids") or {}
            plays.append(TraktPlay(
                history_id=history_id,
                watched_at=watched_at,
                action=action,
                media_type="episode",
                episode_tmdb_id=_to_int(ep_ids.get("tmdb")),
                episode_imdb_id=_nonempty(ep_ids.get("imdb")),
                episode_trakt_id=_to_int(ep_ids.get("trakt")),
                episode_season=_to_int(ep.get("season")),
                episode_number=_to_int(ep.get("number")),
                show_tmdb_id=_to_int(show_ids.get("tmdb")),
                show_imdb_id=_nonempty(show_ids.get("imdb")),
                show_tvdb_id=_to_int(show_ids.get("tvdb")),
                show_trakt_id=_to_int(show_ids.get("trakt")),
                show_slug=_nonempty(show_ids.get("slug")),
                show_title=show.get("title") or "",
                show_year=_to_int(show.get("year")),
            ))

    return plays


def parse_rating_entries(entries: list[dict], media_type: str) -> list[TraktRating]:
    """Convert raw ratings-*.json dicts to TraktRating dataclasses.

    media_type must be "movie", "episode", or "show".
    """
    if media_type not in ("movie", "episode", "show"):
        raise ValueError(f"Unknown rating media_type: {media_type!r}")

    ratings: list[TraktRating] = []

    for entry in entries:
        rating_val = _to_int(entry.get("rating"))
        if rating_val is None:
            continue
        try:
            rated_at = _parse_utc(entry["rated_at"])
        except (KeyError, ValueError):
            continue

        if media_type == "movie":
            movie = entry.get("movie") or {}
            ids = movie.get("ids") or {}
            ratings.append(TraktRating(
                rated_at=rated_at,
                rating=rating_val,
                media_type="movie",
                movie_tmdb_id=_to_int(ids.get("tmdb")),
                movie_trakt_id=_to_int(ids.get("trakt")),
                movie_slug=_nonempty(ids.get("slug")),
            ))

        elif media_type == "episode":
            ep = entry.get("episode") or {}
            ep_ids = ep.get("ids") or {}
            show = entry.get("show") or {}
            show_ids = show.get("ids") or {}
            ratings.append(TraktRating(
                rated_at=rated_at,
                rating=rating_val,
                media_type="episode",
                episode_tmdb_id=_to_int(ep_ids.get("tmdb")),
                episode_imdb_id=_nonempty(ep_ids.get("imdb")),
                episode_trakt_id=_to_int(ep_ids.get("trakt")),
                episode_season=_to_int(ep.get("season")),
                episode_number=_to_int(ep.get("number")),
                show_tmdb_id=_to_int(show_ids.get("tmdb")),
                show_trakt_id=_to_int(show_ids.get("trakt")),
                show_slug=_nonempty(show_ids.get("slug")),
            ))

        else:  # show
            show = entry.get("show") or {}
            ids = show.get("ids") or {}
            ratings.append(TraktRating(
                rated_at=rated_at,
                rating=rating_val,
                media_type="show",
                show_tmdb_id=_to_int(ids.get("tmdb")),
                show_trakt_id=_to_int(ids.get("trakt")),
                show_slug=_nonempty(ids.get("slug")),
            ))

    return ratings


# ---------------------------------------------------------------------------
# Post-processing — pure functions
# ---------------------------------------------------------------------------

def _item_key(play: TraktPlay) -> tuple:
    """Hashable identity key for one media item, used for dedup grouping."""
    if play.media_type == "movie":
        # Prefer tmdb_id, then imdb_id, then trakt_id; last resort: title+year
        return ("movie", play.movie_tmdb_id or play.movie_imdb_id or play.movie_trakt_id
                or (play.movie_title.lower(), play.movie_year))
    # Episode
    if play.episode_imdb_id:
        return ("ep_imdb", play.episode_imdb_id)
    return ("ep_show", play.show_tmdb_id or play.show_imdb_id or play.show_trakt_id,
            play.episode_season, play.episode_number)


def dedup_plays(plays: list[TraktPlay]) -> tuple[list[TraktPlay], int]:
    """Remove Trakt's own duplicate scrobbles.

    Within plays for the same item, any entry within DEDUP_WINDOW_MINUTES of
    the most recently KEPT entry is discarded (keep the earlier one).

    Returns (deduplicated_plays, removed_count).
    """
    groups: dict[tuple, list[TraktPlay]] = defaultdict(list)
    for play in plays:
        groups[_item_key(play)].append(play)

    kept: list[TraktPlay] = []
    removed = 0
    window = timedelta(minutes=DEDUP_WINDOW_MINUTES)

    for group in groups.values():
        group.sort(key=lambda p: p.watched_at)
        last_kept_at: Optional[datetime] = None
        for play in group:
            if last_kept_at is None or (play.watched_at - last_kept_at) > window:
                kept.append(play)
                last_kept_at = play.watched_at
            else:
                removed += 1

    return kept, removed


def flag_bulk_clusters(plays: list[TraktPlay]) -> int:
    """Set is_bulk_cluster=True on plays that share a watched_at second with
    BULK_CLUSTER_THRESHOLD or more other plays.

    These mass mark-watched events have unreliable dates and are treated as
    "date unknown" (like backfill_prior) during import.

    Returns the number of plays flagged.
    """
    ts_counts: Counter[datetime] = Counter(p.watched_at for p in plays)
    flagged = 0
    for play in plays:
        if ts_counts[play.watched_at] >= BULK_CLUSTER_THRESHOLD:
            play.is_bulk_cluster = True
            flagged += 1
    return flagged


# ---------------------------------------------------------------------------
# File I/O helpers
# ---------------------------------------------------------------------------

def _read_json(path: Path) -> list[dict]:
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, list) else []


def _find_export_root(directory: Path) -> Path:
    """Return the export root inside `directory`.

    When extracting a Trakt ZIP the structure is:
      extracted_dir/
        trakt-export-{username}/
          user-profile.json
          watched-history-1.json
          ...

    If `directory` itself contains user-profile.json it is already the root.
    Otherwise look one level deeper for the first trakt-export-* subdirectory.
    """
    if (directory / "user-profile.json").exists():
        return directory
    for child in sorted(directory.iterdir()):
        if child.is_dir() and child.name.startswith("trakt-export-"):
            if (child / "user-profile.json").exists():
                return child
    # Fallback: just use the directory as-is
    return directory


def _read_username(export_dir: Path) -> str:
    profile_path = export_dir / "user-profile.json"
    if not profile_path.exists():
        return "unknown"
    try:
        data = json.loads(profile_path.read_text(encoding="utf-8"))
        return str(data.get("username") or "unknown")
    except Exception:
        return "unknown"


def _read_history(export_dir: Path) -> list[TraktPlay]:
    plays: list[TraktPlay] = []
    for json_file in sorted(export_dir.glob("watched-history-*.json")):
        entries = _read_json(json_file)
        plays.extend(parse_history_entries(entries))
    return plays


def _read_ratings(export_dir: Path) -> list[TraktRating]:
    ratings: list[TraktRating] = []
    for json_file in sorted(export_dir.glob("ratings-movies*.json")):
        ratings.extend(parse_rating_entries(_read_json(json_file), "movie"))
    for json_file in sorted(export_dir.glob("ratings-shows*.json")):
        ratings.extend(parse_rating_entries(_read_json(json_file), "show"))
    for json_file in sorted(export_dir.glob("ratings-episodes*.json")):
        ratings.extend(parse_rating_entries(_read_json(json_file), "episode"))
    return ratings


def _parse_directory(export_dir: Path) -> TraktExport:
    root = _find_export_root(export_dir)
    username = _read_username(root)
    plays_raw = _read_history(root)
    ratings = _read_ratings(root)

    plays_raw_count = len(plays_raw)
    plays, removed = dedup_plays(plays_raw)
    flagged = flag_bulk_clusters(plays)

    # Sort newest first for display
    plays.sort(key=lambda p: p.watched_at, reverse=True)

    return TraktExport(
        username=username,
        plays=plays,
        ratings=ratings,
        plays_raw_count=plays_raw_count,
        plays_deduplicated_count=removed,
        plays_bulk_flagged_count=flagged,
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def parse_export(path: Path) -> TraktExport:
    """Parse a Trakt export ZIP or unzipped directory.

    Accepts:
      - path to a .zip file (Trakt export as downloaded)
      - path to the export root directory (trakt-export-{username}/ or parent)

    The ZIP is extracted to a temporary directory that is deleted on return.
    Real uploads should be deleted by the caller after import.
    """
    path = Path(path)
    if path.suffix.lower() == ".zip":
        with tempfile.TemporaryDirectory() as tmpdir:
            with zipfile.ZipFile(path) as zf:
                # Basic security: skip absolute paths and path-traversal entries
                for member in zf.infolist():
                    if member.filename.startswith("/") or ".." in member.filename:
                        continue
                    zf.extract(member, tmpdir)
            return _parse_directory(Path(tmpdir))
    return _parse_directory(path)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_int(value) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _nonempty(value) -> Optional[str]:
    """Return the string value if non-empty, else None."""
    if value is None:
        return None
    s = str(value).strip()
    return s if s else None
