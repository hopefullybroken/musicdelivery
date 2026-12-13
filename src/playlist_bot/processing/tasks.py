import asyncio
import uuid

from celery import Celery
from sqlalchemy import select

from playlist_bot.config import get_settings
from playlist_bot.db.models import Playlist
from playlist_bot.db.session import dispose_engine, get_session_factory
from playlist_bot.logging_setup import get_logger, setup_logging
from playlist_bot.processing.runner import process_playlist

setup_logging()
logger = get_logger(__name__)
settings = get_settings()

celery_app = Celery("playlist_bot", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_default_retry_delay=30,
    task_max_retries=3,
)


async def _process_with_user_lock(playlist_id: uuid.UUID) -> dict:
    """Run the playlist and release this task's database connections."""
    try:
        return await _process_locked(playlist_id)
    finally:
        await dispose_engine()


async def _process_locked(playlist_id: uuid.UUID) -> dict:
    """Run one playlist per user when Celery has multiple workers."""
    import redis.asyncio as aioredis

    factory = get_session_factory()
    async with factory() as session:
        user_id = await session.scalar(
            select(Playlist.user_id).where(Playlist.id == playlist_id)
        )

    if user_id is None:
        return {"error": "playlist_not_found"}

    redis = aioredis.from_url(settings.redis_url, decode_responses=True)
    lock = redis.lock(
        f"playlist-processing:user:{user_id}",
        timeout=24 * 60 * 60,
    )
    acquired = False
    try:
        acquired = await lock.acquire(blocking=True)
        return await process_playlist(playlist_id)
    finally:
        if acquired:
            try:
                await lock.release()
            except Exception as exc:
                logger.warning("playlist_user_lock_release_failed", error=str(exc))
        await redis.aclose()


@celery_app.task(bind=True, name="process_playlist", max_retries=3)
def process_playlist_task(self, playlist_id: str) -> dict:
    """Celery entrypoint — delegates to the async runner.

    asyncio.run() is invoked exactly once here, at the task boundary. The
    processing runner creates and closes its own aiogram Bot session for each
    playlist invocation, so no Telegram client survives the event loop.

    ``process_playlist`` already marks the playlist as FAILED and re-raises
    on error, so we only need to translate that into a Celery retry here.
    """
    pid = uuid.UUID(playlist_id)

    try:
        try:
            return asyncio.run(_process_with_user_lock(pid))
        finally:
            # Clear the event loop from the thread-local so that the next task
            # in this worker process creates a fresh loop instead of reusing a dead one
            asyncio.set_event_loop(None)
            # session.py keeps one engine per event loop; _process_with_user_lock
            # disposes it before asyncio.run() closes this task's loop, so the
            # next task never reuses connections bound to a dead loop.
    except Exception as exc:
        logger.error("playlist_processing_failed", playlist_id=str(pid), error=str(exc))
        raise self.retry(exc=exc) from exc
