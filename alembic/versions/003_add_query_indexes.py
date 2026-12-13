"""Add indexes for playlist and track queries.

Revision ID: 003
Revises: 002
Create Date: 2026-09-27
"""

from typing import Sequence, Union

from alembic import op

revision: str = "003"
down_revision: Union[str, None] = "002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_playlists_user_status_created",
        "playlists",
        ["user_id", "status", "created_at"],
    )
    op.create_index(
        "ix_playlists_status_created",
        "playlists",
        ["status", "created_at"],
    )
    op.create_index(
        "ix_tracks_playlist_position",
        "tracks",
        ["playlist_id", "position"],
    )
    op.create_index(
        "ix_tracks_playlist_status",
        "tracks",
        ["playlist_id", "match_status"],
    )
    op.create_index(
        "ix_tracks_match_status_processed_at",
        "tracks",
        ["match_status", "processed_at"],
    )
    op.create_index(
        "ix_processing_checkpoints_updated",
        "processing_checkpoints",
        ["playlist_id", "updated_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_processing_checkpoints_updated", table_name="processing_checkpoints")
    op.drop_index("ix_tracks_match_status_processed_at", table_name="tracks")
    op.drop_index("ix_tracks_playlist_status", table_name="tracks")
    op.drop_index("ix_tracks_playlist_position", table_name="tracks")
    op.drop_index("ix_playlists_status_created", table_name="playlists")
    op.drop_index("ix_playlists_user_status_created", table_name="playlists")
