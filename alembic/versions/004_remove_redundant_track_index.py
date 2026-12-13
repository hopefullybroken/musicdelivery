"""Remove redundant playlist-position track index.

Revision ID: 004
Revises: 003
Create Date: 2026-09-27
"""

from typing import Sequence, Union

from alembic import op

revision: str = "004"
down_revision: Union[str, None] = "003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_index("ix_tracks_playlist_position", table_name="tracks")


def downgrade() -> None:
    op.create_index(
        "ix_tracks_playlist_position",
        "tracks",
        ["playlist_id", "position"],
    )
