import enum
import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class PlaylistStatus(str, enum.Enum):
    PENDING = "pending"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TrackMatchStatus(str, enum.Enum):
    PENDING = "pending"
    FOUND = "found"
    NOT_FOUND = "not_found"
    ERROR = "error"


class TrackDeliveryStatus(str, enum.Enum):
    NOT_REQUESTED = "not_requested"
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class SubscriptionEventType(str, enum.Enum):
    CHECKED = "checked"
    SUBSCRIBED = "subscribed"
    UNSUBSCRIBED = "unsubscribed"


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str | None] = mapped_column(String(255))
    first_name: Mapped[str | None] = mapped_column(String(255))
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    is_subscribed: Mapped[bool] = mapped_column(Boolean, default=False)
    subscribed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    playlists_processed: Mapped[int] = mapped_column(Integer, default=0)
    tracks_processed: Mapped[int] = mapped_column(Integer, default=0)

    playlists: Mapped[list["Playlist"]] = relationship(back_populates="user")


class Playlist(Base):
    __tablename__ = "playlists"
    __table_args__ = (
        Index("ix_playlists_user_status_created", "user_id", "status", "created_at"),
        Index("ix_playlists_status_created", "status", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), index=True)
    source_service: Mapped[str] = mapped_column(String(50))
    source_playlist_id: Mapped[str] = mapped_column(String(255))
    source_url: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(500), default="")
    author: Mapped[str] = mapped_column(String(255), default="")
    track_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[PlaylistStatus] = mapped_column(
        Enum(
            PlaylistStatus,
            values_callable=lambda enum_type: [member.value for member in enum_type],
        ),
        default=PlaylistStatus.PENDING,
        index=True,
    )
    found_count: Mapped[int] = mapped_column(Integer, default=0)
    not_found_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    progress_message_id: Mapped[int | None] = mapped_column(BigInteger)
    chat_id: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped["User"] = relationship(back_populates="playlists")
    tracks: Mapped[list["Track"]] = relationship(back_populates="playlist", order_by="Track.position")
    checkpoint: Mapped["ProcessingCheckpoint | None"] = relationship(back_populates="playlist", uselist=False)


class Track(Base):
    __tablename__ = "tracks"
    __table_args__ = (
        UniqueConstraint("playlist_id", "position", name="uq_track_playlist_position"),
        Index("ix_tracks_playlist_status", "playlist_id", "match_status"),
        Index("ix_tracks_match_status_processed_at", "match_status", "processed_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    playlist_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("playlists.id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(500))
    artist: Mapped[str] = mapped_column(String(500))
    album: Mapped[str | None] = mapped_column(String(500))
    source_track_id: Mapped[str] = mapped_column(String(255), default="")
    match_status: Mapped[TrackMatchStatus] = mapped_column(
        Enum(
            TrackMatchStatus,
            values_callable=lambda enum_type: [member.value for member in enum_type],
        ),
        default=TrackMatchStatus.PENDING,
    )
    match_confidence: Mapped[float | None] = mapped_column(Float)
    match_url: Mapped[str | None] = mapped_column(Text)
    match_title: Mapped[str | None] = mapped_column(String(500))
    match_artist: Mapped[str | None] = mapped_column(String(500))
    match_source: Mapped[str | None] = mapped_column(String(50))
    delivery_status: Mapped[TrackDeliveryStatus] = mapped_column(
        String(20),
        default=TrackDeliveryStatus.NOT_REQUESTED,
        server_default=TrackDeliveryStatus.NOT_REQUESTED.value,
    )
    delivery_error_message: Mapped[str | None] = mapped_column(Text)
    error_message: Mapped[str | None] = mapped_column(Text)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    playlist: Mapped["Playlist"] = relationship(back_populates="tracks")


class ProcessingCheckpoint(Base):
    __tablename__ = "processing_checkpoints"
    __table_args__ = (
        Index("ix_processing_checkpoints_updated", "playlist_id", "updated_at"),
    )

    playlist_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("playlists.id"), primary_key=True
    )
    last_processed_position: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    playlist: Mapped["Playlist"] = relationship(back_populates="checkpoint")


class SubscriptionEvent(Base):
    __tablename__ = "subscription_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id"), index=True)
    event_type: Mapped[SubscriptionEventType] = mapped_column(
        Enum(
            SubscriptionEventType,
            values_callable=lambda enum_type: [member.value for member in enum_type],
        )
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
