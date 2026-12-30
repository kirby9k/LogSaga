"""
Trakt import — data models (pure dataclasses, no DB / I/O).

Three layers of types:
  TraktPlay / TraktRating / TraktExport  — parsed from the Trakt export files
  ItemRecord / ShowRecord / SessionRecord — lightweight snapshots of DB rows
  MatchedItem / SessionMatch / RatingMatch — matcher output
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Trakt plays sharing this many or more identical watched_at seconds are
# considered a bulk "mark as watched" import — their date is unreliable.
BULK_CLUSTER_THRESHOLD: int = 5

# Trakt scrobbles for the same item within this window are duplicates (keep one).
DEDUP_WINDOW_MINUTES: int = 60

# Session merge / placeholder-replacement window (hours).
# Must match SESSION_GAP_HOURS in LogSAGA session rules.
DEFAULT_SESSION_GAP_HOURS: float = 6.0


# ---------------------------------------------------------------------------
# Parsed Trakt data
# ---------------------------------------------------------------------------

@dataclass
class TraktPlay:
    """One entry from watched-history-*.json, after UTC normalisation."""

    history_id: int           # unique per-play Trakt ID; dedup key for re-import
    watched_at: datetime      # UTC naive
    action: str               # "scrobble" | "watch" | "checkin"
    media_type: str           # "movie" | "episode"

    # Movie fields — populated when media_type == "movie"
    movie_tmdb_id: Optional[int] = None
    movie_imdb_id: Optional[str] = None
    movie_trakt_id: Optional[int] = None
    movie_slug: Optional[str] = None      # Trakt URL slug, e.g. "the-dark-knight-2008"
    movie_title: str = ""
    movie_year: Optional[int] = None

    # Episode fields — populated when media_type == "episode"
    episode_tmdb_id: Optional[int] = None
    episode_imdb_id: Optional[str] = None
    episode_trakt_id: Optional[int] = None
    episode_season: Optional[int] = None
    episode_number: Optional[int] = None

    # Show fields — populated when media_type == "episode"
    show_tmdb_id: Optional[int] = None
    show_imdb_id: Optional[str] = None
    show_tvdb_id: Optional[int] = None
    show_trakt_id: Optional[int] = None
    show_slug: Optional[str] = None       # Trakt URL slug, e.g. "modern-family"
    show_title: str = ""
    show_year: Optional[int] = None

    # Set by post-processing — not from raw JSON
    is_bulk_cluster: bool = False


@dataclass
class TraktRating:
    """One entry from ratings-*.json."""

    rated_at: datetime        # UTC naive
    rating: int               # 1–10; Trakt export uses same scale as LogSAGA userrating
    media_type: str           # "movie" | "episode" | "show"

    # Movie
    movie_tmdb_id: Optional[int] = None
    movie_trakt_id: Optional[int] = None
    movie_slug: Optional[str] = None

    # Episode
    episode_tmdb_id: Optional[int] = None
    episode_imdb_id: Optional[str] = None
    episode_trakt_id: Optional[int] = None
    episode_season: Optional[int] = None
    episode_number: Optional[int] = None

    # Show (present for both show-ratings and episode-ratings)
    show_tmdb_id: Optional[int] = None
    show_trakt_id: Optional[int] = None
    show_slug: Optional[str] = None


@dataclass
class TraktExport:
    """Fully parsed and post-processed Trakt export."""

    username: str
    plays: list[TraktPlay]      # sorted watched_at DESC; deduplicated; bulk-flagged
    ratings: list[TraktRating]

    # Processing stats
    plays_raw_count: int        # entries in watched-history before dedup
    plays_deduplicated_count: int   # entries discarded as within-60-min duplicates
    plays_bulk_flagged_count: int   # entries flagged is_bulk_cluster=True


# ---------------------------------------------------------------------------
# Lightweight DB snapshots — passed into the matcher (no ORM imports here)
# ---------------------------------------------------------------------------

@dataclass
class ItemRecord:
    """Read-only snapshot of one media_item row for matching."""
    id: int
    media_type: str           # "movie" | "episode"
    imdb_id: Optional[str]
    tmdb_id: Optional[str]    # NOTE: populated for movies; almost never for episodes
    trakt_id: Optional[int]
    season: Optional[int]     # episodes only
    episode: Optional[int]    # episodes only
    show_id: Optional[int]    # FK → kodi_show; episodes only


@dataclass
class ShowRecord:
    """Read-only snapshot of one kodi_show row for matching."""
    id: int
    tmdb_id: Optional[str]
    imdb_id: Optional[str]
    trakt_id: Optional[int]


@dataclass
class SessionRecord:
    """Read-only snapshot of one watch_session row for matching."""
    id: int
    source: str               # "poll" | "backfill" | "backfill_prior" | "manual" | "trakt"
    started_at: datetime      # UTC naive
    trakt_history_id: Optional[int]
    media_item_id: int = 0    # FK → media_item; 0 when not relevant (pure session tests)


# ---------------------------------------------------------------------------
# Match results
# ---------------------------------------------------------------------------

class ItemMatchMethod(str, enum.Enum):
    tmdb            = "tmdb"             # matched by tmdb_id (movies and rare episodes)
    imdb            = "imdb"             # matched by imdb_id (movies or episodes)
    trakt           = "trakt"            # matched by trakt_id
    show_tmdb_ep    = "show_tmdb_ep"     # episode: show.tmdb_id + season + ep_number
    show_imdb_ep    = "show_imdb_ep"     # episode: show.imdb_id + season + ep_number


@dataclass
class MatchedItem:
    item_id: int
    method: ItemMatchMethod


class SessionMatchKind(str, enum.Enum):
    skip                = "skip"               # trakt_history_id already in DB
    merge               = "merge"              # within gap of non-placeholder session
    replace_placeholder = "replace_placeholder"  # within gap only of a backfill_prior session
    new_session         = "new_session"        # no session within gap


@dataclass
class SessionMatch:
    kind: SessionMatchKind
    session_id: Optional[int]       # matched session's DB id; None for new_session
    gap_seconds: Optional[float]    # |play.watched_at - session.started_at| in s; None for placeholder/new


@dataclass
class RatingMatch:
    """Result of comparing a TraktRating against the current LogSAGA userrating."""
    would_change: bool          # True if applying this rating changes the stored value
    current_value: Optional[int]  # current LogSAGA userrating (None if not set)
    new_value: int              # Trakt rating (always 1–10)


# ---------------------------------------------------------------------------
# Dry-run result
# ---------------------------------------------------------------------------

@dataclass
class TraktDryRunResult:
    """Aggregate counts returned by run_dry_run(). No DB writes are made."""

    upload_id: str              # UUID pointing to the saved ZIP on disk (Phase 4 uses this)

    # Export stats (from TraktExport)
    username: str
    plays_raw_count: int
    plays_deduplicated_count: int
    plays_bulk_flagged_count: int

    # Item matching
    items_matched: int          # plays that matched an existing LogSAGA MediaItem
    items_unmatched: int        # plays with no match (new items — Phase 5 creates via TMDB)

    # Session matching (for matched items only)
    sessions_skip: int               # already imported (trakt_history_id already in DB)
    sessions_merge: int              # would merge into an existing non-placeholder session
    sessions_replace_placeholder: int  # would replace a backfill_prior placeholder
    sessions_new_session: int        # would create a brand-new session

    # Rating totals from the export (full diff deferred to Phase 6)
    movie_ratings_count: int
    episode_ratings_count: int
    show_ratings_count: int
