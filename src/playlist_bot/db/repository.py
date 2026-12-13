"""Database repository layer."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from playlist_bot.db.models import (
    Playlist,
    PlaylistStatus,
    ProcessingCheckpoint,
    SubscriptionEvent,
    SubscriptionEventType,
    Track,
    TrackDeliveryStatus,
    TrackMatchStatus,
    User,
)

# A playlist whose job was lost (crash, broker flush) would stay "pending"
# forever and block its owner. Only recent jobs count as active.
ACTIVE_PLAYLIST_WINDOW = timedelta(hours=24)


def _active_playlist_filters() -> tuple:
    return (
        Playlist.status.in_([PlaylistStatus.PENDING, PlaylistStatus.PROCESSING]),
        Playlist.created_at >= datetime.now(UTC) - ACTIVE_PLAYLIST_WINDOW,
    )


class UserRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_or_create(
        self, user_id: int, username: str | None = None, first_name: str | None = None
    ) -> User:
        user = await self.session.get(User, user_id)
        if user is None:
            user = User(id=user_id, username=username, first_name=first_name)
            self.session.add(user)
            await self.session.flush()
        else:
            if username:
                user.username = username
            if first_name:
                user.first_name = first_name
        return user

    async def set_subscribed(self, user_id: int, subscribed: bool) -> None:
        user = await self.session.get(User, user_id)
        if user is None:
            return
        user.is_subscribed = subscribed
        if subscribed and user.subscribed_at is None:
            user.subscribed_at = datetime.now(UTC)
        event_type = SubscriptionEventType.SUBSCRIBED if subscribed else SubscriptionEventType.UNSUBSCRIBED
        self.session.add(SubscriptionEvent(user_id=user_id, event_type=event_type))

    async def increment_stats(self, user_id: int, playlists: int = 0, tracks: int = 0) -> None:
        user = await self.session.get(User, user_id)
        if user:
            user.playlists_processed += playlists
            user.tracks_processed += tracks


class PlaylistRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def create(
        self,
        user_id: int,
        source_service: str,
        source_playlist_id: str,
        source_url: str,
        title: str,
        author: str,
        track_count: int,
        chat_id: int,
    ) -> Playlist:
        playlist_id = uuid.uuid4()
        playlist = Playlist(
            id=playlist_id,
            user_id=user_id,
            source_service=source_service,
            source_playlist_id=source_playlist_id,
            source_url=source_url,
            title=title,
            author=author,
            track_count=track_count,
            chat_id=chat_id,
        )
        self.session.add(playlist)
        self.session.add(ProcessingCheckpoint(playlist_id=playlist_id, last_processed_position=0))
        await self.session.flush()
        return playlist

    async def get(self, playlist_id: uuid.UUID) -> Playlist | None:
        result = await self.session.execute(
            select(Playlist)
            .options(selectinload(Playlist.tracks), selectinload(Playlist.checkpoint))
            .where(Playlist.id == playlist_id)
        )
        return result.scalar_one_or_none()

    async def list_by_user(self, user_id: int, limit: int = 10) -> list[Playlist]:
        result = await self.session.execute(
            select(Playlist)
            .where(Playlist.user_id == user_id)
            .order_by(Playlist.created_at.desc())
            .limit(limit)
        )
        return list(result.scalars().all())

    async def count_active_by_user(self, user_id: int) -> int:
        result = await self.session.execute(
            select(func.count(Playlist.id)).where(
                Playlist.user_id == user_id,
                *_active_playlist_filters(),
            )
        )
        return result.scalar() or 0

    async def count_global_active(self) -> int:
        """Count all playlists currently pending or processing across all users."""
        result = await self.session.execute(
            select(func.count(Playlist.id)).where(*_active_playlist_filters())
        )
        return result.scalar() or 0


    async def update_status(
        self,
        playlist_id: uuid.UUID,
        status: PlaylistStatus,
        error_message: str | None = None,
    ) -> None:
        playlist = await self.session.get(Playlist, playlist_id)
        if playlist:
            playlist.status = status
            if error_message:
                playlist.error_message = error_message
            if status == PlaylistStatus.COMPLETED:
                playlist.completed_at = datetime.now(UTC)

    async def update_progress(
        self,
        playlist_id: uuid.UUID,
        found_count: int,
        not_found_count: int,
        error_count: int,
    ) -> None:
        playlist = await self.session.get(Playlist, playlist_id)
        if playlist:
            playlist.found_count = found_count
            playlist.not_found_count = not_found_count
            playlist.error_count = error_count

    async def set_progress_message(self, playlist_id: uuid.UUID, message_id: int) -> None:
        playlist = await self.session.get(Playlist, playlist_id)
        if playlist:
            playlist.progress_message_id = message_id

    async def bulk_add_tracks(self, tracks: list[Track]) -> None:
        self.session.add_all(tracks)
        await self.session.flush()


class TrackRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def update_match(
        self,
        track_id: uuid.UUID,
        status: TrackMatchStatus,
        confidence: float | None = None,
        match_url: str | None = None,
        match_title: str | None = None,
        match_artist: str | None = None,
        match_source: str | None = None,
        delivery_status: TrackDeliveryStatus | None = None,
        error_message: str | None = None,
    ) -> None:
        track = await self.session.get(Track, track_id)
        if track:
            track.match_status = status
            track.match_confidence = confidence
            track.match_url = match_url
            track.match_title = match_title
            track.match_artist = match_artist
            track.match_source = match_source
            if delivery_status is not None:
                track.delivery_status = delivery_status
            track.error_message = error_message
            track.processed_at = datetime.now(UTC)

    async def update_delivery(
        self,
        track_id: uuid.UUID,
        status: TrackDeliveryStatus,
        error_message: str | None = None,
    ) -> None:
        track = await self.session.get(Track, track_id)
        if track:
            track.delivery_status = status
            track.delivery_error_message = error_message


class CheckpointRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_position(self, playlist_id: uuid.UUID) -> int:
        cp = await self.session.get(ProcessingCheckpoint, playlist_id)
        return cp.last_processed_position if cp else 0

    async def save_position(self, playlist_id: uuid.UUID, position: int) -> None:
        cp = await self.session.get(ProcessingCheckpoint, playlist_id)
        if cp:
            cp.last_processed_position = position
            cp.updated_at = datetime.now(UTC)


class AdminStatsRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def get_stats(self) -> dict:
        now = datetime.now(UTC)
        day_ago = now - timedelta(days=1)
        week_ago = now - timedelta(days=7)
        month_ago = now - timedelta(days=30)

        total_users = await self._scalar(select(func.count(User.id)))
        new_day = await self._scalar(select(func.count(User.id)).where(User.first_seen_at >= day_ago))
        new_week = await self._scalar(select(func.count(User.id)).where(User.first_seen_at >= week_ago))
        new_month = await self._scalar(
            select(func.count(User.id)).where(User.first_seen_at >= month_ago)
        )

        total_playlists = await self._scalar(select(func.count(Playlist.id)))
        completed = await self._scalar(
            select(func.count(Playlist.id)).where(Playlist.status == PlaylistStatus.COMPLETED)
        )
        failed = await self._scalar(
            select(func.count(Playlist.id)).where(Playlist.status == PlaylistStatus.FAILED)
        )
        total_tracks = await self._scalar(select(func.coalesce(func.sum(Playlist.track_count), 0)))
        avg_size = await self._scalar(select(func.coalesce(func.avg(Playlist.track_count), 0)))

        subscribed = await self._scalar(select(func.count(User.id)).where(User.is_subscribed.is_(True)))

        found_total = await self._scalar(select(func.coalesce(func.sum(Playlist.found_count), 0)))
        not_found_total = await self._scalar(
            select(func.coalesce(func.sum(Playlist.not_found_count), 0))
        )

        return {
            "total_users": total_users,
            "new_users_day": new_day,
            "new_users_week": new_week,
            "new_users_month": new_month,
            "total_playlists": total_playlists,
            "completed_playlists": completed,
            "failed_playlists": failed,
            "total_tracks": int(total_tracks or 0),
            "avg_playlist_size": round(float(avg_size or 0), 1),
            "subscribed_users": subscribed,
            "found_tracks": int(found_total or 0),
            "not_found_tracks": int(not_found_total or 0),
            "conversion_start_to_sub": round(
                (subscribed / total_users * 100) if total_users else 0, 1
            ),
        }

    async def _scalar(self, stmt):
        result = await self.session.execute(stmt)
        return result.scalar() or 0
