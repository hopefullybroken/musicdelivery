"""Track audio delivery outcomes.

Revision ID: 005
Revises: 004
Create Date: 2026-09-27
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "005"
down_revision: str | None = "004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tracks",
        sa.Column(
            "delivery_status",
            sa.String(length=20),
            server_default="not_requested",
            nullable=False,
        ),
    )
    op.add_column(
        "tracks",
        sa.Column("delivery_error_message", sa.Text(), nullable=True),
    )
    op.execute(
        """
        UPDATE tracks
        SET delivery_status = 'pending'
        WHERE CAST(match_status AS TEXT) IN ('found', 'FOUND')
          AND playlist_id IN (
              SELECT id FROM playlists
              WHERE CAST(status AS TEXT) IN ('pending', 'processing', 'PENDING', 'PROCESSING')
                AND chat_id IS NOT NULL
          )
        """
    )


def downgrade() -> None:
    op.drop_column("tracks", "delivery_error_message")
    op.drop_column("tracks", "delivery_status")
