"""Sync database helpers for Celery workers."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from playlist_bot.db.models import (
    Playlist,
    PlaylistStatus,
    ProcessingCheckpoint,
    Track,
    TrackMatchStatus,
    User,
)
from playlist_bot.providers.base import SourceTrack


def get_playlist(session: Session, playlist_id: uuid.UUID) -> Playlist | None:
    return session.get(Playlist, playlist_id)


def get_tracks(session: Session, playlist_id: uuid.UUID) -> list[Track]:
    return list(
        session.scalars(
            select(Track).where(Track.playlist_id == playlist_id).order_by(Track.position)
        ).all()
    )


def add_tracks(session: Session, playlist_id: uuid.UUID, source_tracks: list[SourceTrack]) -> None:
    for t in source_tracks:
        session.add(
            Track(
                playlist_id=playlist_id,
                position=t.position,
                title=t.title,
                artist=t.artist,
                album=t.album,
                source_track_id=t.source_track_id,
            )
        )


def get_checkpoint_position(session: Session, playlist_id: uuid.UUID) -> int:
    cp = session.get(ProcessingCheckpoint, playlist_id)
    return cp.last_processed_position if cp else 0


def save_checkpoint(session: Session, playlist_id: uuid.UUID, position: int) -> None:
    cp = session.get(ProcessingCheckpoint, playlist_id)
    if cp:
        cp.last_processed_position = position
        cp.updated_at = datetime.now(UTC)


def update_playlist_counts(
    session: Session,
    playlist: Playlist,
    found: int,
    not_found: int,
    errors: int,
) -> None:
    playlist.found_count = found
    playlist.not_found_count = not_found
    playlist.error_count = errors


def increment_user_stats(session: Session, user_id: int, playlists: int, tracks: int) -> None:
    user = session.get(User, user_id)
    if user:
        user.playlists_processed += playlists
        user.tracks_processed += tracks


def set_playlist_status(
    session: Session,
    playlist: Playlist,
    status: PlaylistStatus,
    error_message: str | None = None,
) -> None:
    playlist.status = status
    if error_message:
        playlist.error_message = error_message
    if status == PlaylistStatus.COMPLETED:
        playlist.completed_at = datetime.now(UTC)


def apply_match_result(session: Session, track: Track, result, found: bool) -> None:
    track.processed_at = datetime.now(UTC)
    if found:
        track.match_status = TrackMatchStatus.FOUND
        track.match_confidence = result.confidence
        track.match_url = result.url
        track.match_title = result.title
        track.match_artist = result.artist
    else:
        track.match_status = TrackMatchStatus.NOT_FOUND
        track.match_confidence = result.confidence
    # Always record which service was tried so the export label is accurate
    track.match_source = getattr(result, "source", None)
