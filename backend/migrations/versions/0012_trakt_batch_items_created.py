"""Trakt import batch: add items_created column

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-30

Adds items_created to trakt_import_batch so the UI can show how many new
MediaItem rows were created from TMDB data during a Trakt import.

No existing columns are modified. Downgrade drops the column.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers
revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("trakt_import_batch") as batch_op:
        batch_op.add_column(
            sa.Column(
                "items_created",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )


def downgrade() -> None:
    with op.batch_alter_table("trakt_import_batch") as batch_op:
        batch_op.drop_column("items_created")
