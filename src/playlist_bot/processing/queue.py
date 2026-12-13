import asyncio
import uuid
import weakref
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from playlist_bot.config import get_settings
from playlist_bot.db.models import Playlist, PlaylistStatus
from playlist_bot.db.session import get_session_factory
from playlist_bot.logging_setup import get_logger
from playlist_bot.processing.runner import process_playlist

logger = get_logger(__name__)

# Playlists older than this are not resumed after a restart; they are marked
# as failed so they stop counting against the user's active-playlist limit.
RESUME_MAX_AGE = timedelta(hours=24)

# Inline mode keeps one processing lock per user. The lock is scoped to the
# event loop so Celery's asyncio.run() calls never reuse an asyncio primitive
# from a closed loop.
_USER_LOCKS: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[int, asyncio.Lock]
] = weakref.WeakKeyDictionary()

# Strong references to running inline tasks: asyncio only keeps weak
# references, so an unreferenced task can be garbage-collected mid-run.
_INLINE_TASKS: set[asyncio.Task] = set()


def _get_user_lock(user_id: int) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    locks = _USER_LOCKS.setdefault(loop, {})
    lock = locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        locks[user_id] = lock
    return lock


def _start_inline(pid: uuid.UUID, user_id: int | None) -> None:
    task = asyncio.create_task(_run_inline(pid, user_id))
    _INLINE_TASKS.add(task)
    task.add_done_callback(_INLINE_TASKS.discard)
    task.add_done_callback(_log_task_result)


def enqueue_playlist(playlist_id: str, user_id: int | None = None) -> None:
    """Queue playlist for processing — inline asyncio or Celery."""
    settings = get_settings()
    pid = uuid.UUID(playlist_id)

    if settings.use_inline_worker:
        _start_inline(pid, user_id)
        logger.info("playlist_enqueued_inline", playlist_id=playlist_id, user_id=user_id)
        return

    try:
        from playlist_bot.processing.tasks import process_playlist_task

        process_playlist_task.delay(playlist_id)
        logger.info("playlist_enqueued_celery", playlist_id=playlist_id)
    except Exception as exc:
        # Broker (Redis) is down or misconfigured. Processing in the bot
        # process is slower but far better than a playlist that never starts.
        logger.error(
            "celery_enqueue_failed_running_inline",
            playlist_id=playlist_id,
            error=str(exc),
        )
        _start_inline(pid, user_id)


async def recover_interrupted_playlists(now: datetime | None = None) -> int:
    """Resume inline playlists that were interrupted by a restart.

    Returns the number of playlists that were queued again.
    """
    now = now or datetime.now(UTC)
    factory = get_session_factory()
    to_resume: list[tuple[uuid.UUID, int]] = []

    async with factory() as session:
        playlists = (
            await session.scalars(
                select(Playlist)
                .where(
                    Playlist.status.in_([PlaylistStatus.PENDING, PlaylistStatus.PROCESSING])
                )
                .order_by(Playlist.created_at)
            )
        ).all()

        for playlist in playlists:
            created_at = playlist.created_at
            if created_at is not None and created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=UTC)  # SQLite drops tzinfo
            if created_at is not None and now - created_at > RESUME_MAX_AGE:
                playlist.status = PlaylistStatus.FAILED
                playlist.error_message = "Обработка прервана перезапуском бота"
            else:
                to_resume.append((playlist.id, playlist.user_id))
        await session.commit()

    for playlist_id, user_id in to_resume:
        enqueue_playlist(str(playlist_id), user_id=user_id)
    return len(to_resume)


async def _run_inline(playlist_id: uuid.UUID, user_id: int | None = None) -> None:
    try:
        if user_id is None:
            await process_playlist(playlist_id)
            return

        # Every playlist task is created immediately, but only one task per
        # user may enter the processor at a time. Waiting tasks form the queue.
        async with _get_user_lock(user_id):
            await process_playlist(playlist_id)
    except Exception as exc:
        logger.error("inline_processing_failed", playlist_id=str(playlist_id), error=str(exc))


def _log_task_result(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc:
        logger.error("inline_task_exception", error=str(exc))
