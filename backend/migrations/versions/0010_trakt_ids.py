"""Trakt import — IDs and history entry dedup key

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-30

Adds columns needed for the Trakt history import feature:

  watch_session.trakt_history_id  INTEGER nullable
      Unique Trakt history entry ID from watched-history-*.json.
      Used to skip already-imported plays on re-import.
      Partial unique index (WHERE trakt_history_id IS NOT NULL).

  media_item.trakt_id             INTEGER nullable
      Trakt movie or episode item ID (movie.ids.trakt / episode.ids.trakt).
      Used to link back to the Trakt item page.

  media_item.trakt_slug           VARCHAR(200) nullable
      Trakt URL slug (movie.ids.slug). NULL for episodes, which use the
      parent show's slug for URL construction.

  kodi_show.trakt_id              INTEGER nullable
      Trakt show ID (show.ids.trakt).

  kodi_show.trakt_slug            VARCHAR(200) nullable
      Trakt show URL slug (show.ids.slug).

Indexes added:
  ix_watch_session_trakt_history_id  — unique partial index on watch_session
  ix_media_item_trakt_id             — lookup index on media_item
  ix_kodi_show_trakt_id              — lookup index on kodi_show

No existing columns are modified. Downgrade drops all added columns and indexes.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers
revision: str = "0010"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # watch_session — per-play Trakt history entry ID for re-import dedup
    op.add_column("watch_session", sa.Column("trakt_history_id", sa.Integer(), nullable=True))
    op.create_index(
        "ix_watch_session_trakt_history_id",
        "watch_session",
        ["trakt_history_id"],
        unique=True,
        sqlite_where=sa.text("trakt_history_id IS NOT NULL"),
    )

    # media_item — Trakt item ID and slug (movies: both; episodes: id only)
    op.add_column("media_item", sa.Column("trakt_id", sa.Integer(), nullable=True))
    op.add_column("media_item", sa.Column("trakt_slug", sa.String(200), nullable=True))
    op.create_index("ix_media_item_trakt_id", "media_item", ["trakt_id"])

    # kodi_show — Trakt show ID and slug
    op.add_column("kodi_show", sa.Column("trakt_id", sa.Integer(), nullable=True))
    op.add_column("kodi_show", sa.Column("trakt_slug", sa.String(200), nullable=True))
    op.create_index("ix_kodi_show_trakt_id", "kodi_show", ["trakt_id"])


def downgrade() -> None:
    op.drop_index("ix_kodi_show_trakt_id", table_name="kodi_show")
    op.drop_column("kodi_show", "trakt_slug")
    op.drop_column("kodi_show", "trakt_id")

    op.drop_index("ix_media_item_trakt_id", table_name="media_item")
    op.drop_column("media_item", "trakt_slug")
    op.drop_column("media_item", "trakt_id")

    op.drop_index("ix_watch_session_trakt_history_id", table_name="watch_session")
    op.drop_column("watch_session", "trakt_history_id")
