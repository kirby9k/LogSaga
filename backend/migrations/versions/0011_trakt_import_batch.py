"""Trakt import batch tracking

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-30

Adds two tables to track Trakt import attempts and support undo:

  trakt_import_batch
      One row per import attempt. Tracks status (pending/running/done/failed/undone),
      timestamps, aggregate counts, and an optional pre-import backup filename.

  trakt_import_session
      One row per watch_session affected by an import (merge, replace_placeholder,
      or new_session). Stores original field values so the import can be undone.
      "skip" actions are counted in the batch row but NOT stored here.

No existing columns are modified. Downgrade drops both tables.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers
revision: str = "0011"
down_revision: Union[str, None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "trakt_import_batch",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("upload_id", sa.String(36), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("started_at", sa.DateTime(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("backup_filename", sa.String(200), nullable=True),
        sa.Column("sessions_skip", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sessions_merge", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "sessions_replace_placeholder", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("sessions_new_session", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "trakt_import_session",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "batch_id",
            sa.Integer(),
            sa.ForeignKey("trakt_import_batch.id"),
            nullable=False,
        ),
        # Intentionally not a FK to watch_session: new_session rows have their session
        # deleted on undo, and an enforced FK would cause integrity errors.
        sa.Column("session_id", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(30), nullable=False),
        sa.Column("is_created", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("orig_started_at", sa.DateTime(), nullable=True),
        sa.Column("orig_source", sa.String(30), nullable=True),
        sa.Column("orig_status", sa.String(20), nullable=True),
        sa.Column("orig_completion_reason", sa.String(30), nullable=True),
        sa.Column("orig_trakt_history_id", sa.Integer(), nullable=True),
    )
    op.create_index(
        "ix_trakt_import_session_batch_id", "trakt_import_session", ["batch_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_trakt_import_session_batch_id", table_name="trakt_import_session")
    op.drop_table("trakt_import_session")
    op.drop_table("trakt_import_batch")
