import asyncio
import os
import tempfile
import time
import uuid
import weakref
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramRetryAfter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from playlist_bot.config import Settings, get_settings
from playlist_bot.db.models import (
    Playlist,
    PlaylistStatus,
    Track,
    TrackDeliveryStatus,
    TrackMatchStatus,
)
from playlist_bot.db.repository import (
    CheckpointRepository,
    PlaylistRepository,
    TrackRepository,
    UserRepository,
)
from playlist_bot.db.session import PROCESSING, get_session_factory
from playlist_bot.logging_setup import get_logger
from playlist_bot.matching.matcher import TrackMatcher
from playlist_bot.processing.progress import (
    build_export_messages,
    format_completed_message,
    format_processing_message,
)
from playlist_bot.processing.ytdlp_utils import (
    build_audio_send_kwargs,
    cleanup_temp,
    download_audio,
)
from playlist_bot.providers import get_provider
from playlist_bot.providers.base import SourceTrack
from playlist_bot.targets.soundcloud import SoundCloudMatchTarget
from playlist_bot.targets.youtube import YouTubeMatchTarget

logger = get_logger(__name__)

# Defaults for the hot path.
_PROGRESS_EDIT_INTERVAL = 5.0
_DOWNLOAD_CONCURRENCY = 30
_DOWNLOAD_EXECUTOR_WORKERS = 30
_TELEGRAM_CHAT_MESSAGE_INTERVAL = 1.1
_AUDIO_DOWNLOAD_TIMEOUT_SECONDS = 300

# In inline mode this caps yt-dlp processes across playlists and users in the
# bot loop. Celery creates a fresh loop per task, so the semaphore must too.
_DOWNLOAD_SEMAPHORES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, asyncio.Semaphore
] = weakref.WeakKeyDictionary()

# Persistent ThreadPoolExecutor for offloading blocking yt-dlp downloads.
# Passing None to run_in_executor() uses the loop's default executor, which
# can be torn down between calls and lead to "Event loop is closed" errors
# when subsequent async code (e.g. Telegram sends) races with its shutdown.
# Sized to cover the max concurrent downloads allowed by _GLOBAL_DOWNLOAD_SEM.
_DOWNLOAD_EXECUTOR = ThreadPoolExecutor(
    max_workers=_DOWNLOAD_EXECUTOR_WORKERS,
    thread_name_prefix="ytdlp-download",
)


# Telegram limits messages to the same chat. Playlist downloads finish in
# parallel, but their audio messages must be serialized or only the first
# message may arrive before Telegram returns HTTP 429.
class _ChatSendState:
    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.last_sent_at = 0.0


_CHAT_SEND_STATES: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[int, _ChatSendState]
] = weakref.WeakKeyDictionary()


@dataclass(frozen=True)
class AudioDeliveryOutcome:
    track_id: uuid.UUID
    sent: bool
    error: str | None = None


@dataclass
class TrackWorkItem:
    id: uuid.UUID
    position: int
    title: str
    artist: str
    album: str | None
    source_track_id: str
    match_status: TrackMatchStatus
    match_url: str | None
    delivery_status: TrackDeliveryStatus


def _snapshot_track(track: Track) -> TrackWorkItem:
    return TrackWorkItem(
        id=track.id,
        position=track.position,
        title=track.title,
        artist=track.artist,
        album=track.album,
        source_track_id=track.source_track_id,
        match_status=track.match_status,
        match_url=track.match_url,
        delivery_status=track.delivery_status,
    )


async def _await_download_tasks(
    tasks: dict[asyncio.Task[AudioDeliveryOutcome], uuid.UUID],
) -> list[AudioDeliveryOutcome]:
    task_list = list(tasks)
    results = await asyncio.gather(*task_list, return_exceptions=True)
    outcomes: list[AudioDeliveryOutcome] = []
    for task, result in zip(task_list, results):
        if isinstance(result, asyncio.CancelledError):
            raise result
        if isinstance(result, Exception):
            track_id = tasks[task]
            logger.error(
                "download_task_exception",
                track_id=str(track_id),
                error=str(result),
            )
            outcomes.append(AudioDeliveryOutcome(track_id, False, str(result)[:500]))
        elif isinstance(result, AudioDeliveryOutcome):
            outcomes.append(result)
        else:
            raise TypeError(f"Unexpected audio delivery result: {result!r}")
    return outcomes


def _get_chat_send_state(chat_id: int) -> _ChatSendState:
    """Return send state scoped to the current event loop and chat."""
    loop = asyncio.get_running_loop()
    states = _CHAT_SEND_STATES.setdefault(loop, {})
    state = states.get(chat_id)
    if state is None:
        state = _ChatSendState()
        states[chat_id] = state
    return state


def _get_download_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    semaphore = _DOWNLOAD_SEMAPHORES.get(loop)
    if semaphore is None:
        semaphore = asyncio.Semaphore(_DOWNLOAD_CONCURRENCY)
        _DOWNLOAD_SEMAPHORES[loop] = semaphore
    return semaphore


def _delivery_counts(tracks: list[Track | TrackWorkItem]) -> tuple[int, int]:
    sent = sum(track.delivery_status == TrackDeliveryStatus.SENT for track in tracks)
    failed = sum(track.delivery_status == TrackDeliveryStatus.FAILED for track in tracks)
    return sent, failed


async def _send_audio_rate_limited(bot: Bot, chat_id: int, send_kwargs: dict) -> None:
    """Send audio without exceeding Telegram's per-chat rate limit."""
    state = _get_chat_send_state(chat_id)

    async with state.lock:
        for attempt in range(5):
            wait_for = _TELEGRAM_CHAT_MESSAGE_INTERVAL - (
                time.monotonic() - state.last_sent_at
            )
            if wait_for > 0:
                await asyncio.sleep(wait_for)

            try:
                await bot.send_audio(**send_kwargs)
                state.last_sent_at = time.monotonic()
                return
            except TelegramRetryAfter as exc:
                if attempt == 4:
                    raise
                await asyncio.sleep(max(float(exc.retry_after), 1.0))


async def _download_and_send_audio(
    bot: Bot, chat_id: int, artist: str, title: str, match_url: str | None = None
) -> tuple[bool, str | None]:
    """Download audio with cover art and send to Telegram chat."""
    query = match_url if match_url else f"ytsearch1:{artist} {title}"
    is_url = match_url is not None
    temp_dir = tempfile.mkdtemp()

    def cleanup_late_download(future: asyncio.Future) -> None:
        if not future.cancelled():
            error = future.exception()
            if error:
                logger.warning("timed_out_download_task_failed", error=str(error))
        cleanup_temp(temp_dir)

    loop = asyncio.get_running_loop()
    download_future = loop.run_in_executor(
        _DOWNLOAD_EXECUTOR,
        lambda: download_audio(
            query,
            artist=artist,
            title=title,
            is_url=is_url,
            temp_dir=temp_dir,
        ),
    )
    try:
        file_path, temp_dir, res_title, res_artist, thumb_path = await asyncio.wait_for(
            asyncio.shield(download_future),
            timeout=_AUDIO_DOWNLOAD_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        logger.error(
            "audio_download_timed_out",
            artist=artist,
            title=title,
            timeout_seconds=_AUDIO_DOWNLOAD_TIMEOUT_SECONDS,
        )
        # The synchronous yt-dlp call cannot be interrupted safely; clean its
        # temporary files when its bounded network retries eventually finish.
        download_future.add_done_callback(cleanup_late_download)
        return False, "audio download timed out"
    except asyncio.CancelledError:
        download_future.add_done_callback(cleanup_late_download)
        raise

    try:
        if not file_path or not os.path.exists(file_path):
            logger.warning(
                "audio_download_skipped",
                artist=artist,
                title=title,
                match_url=match_url,
            )
            return False, "download produced no audio file"

        send_kwargs = build_audio_send_kwargs(
            chat_id, file_path, res_title, res_artist, thumb_path
        )
        try:
            await _send_audio_rate_limited(bot, chat_id, send_kwargs)
            return True, None
        except Exception as exc:
            if "thumbnail" in send_kwargs:
                logger.warning("telegram_send_audio_retry_without_thumb", error=str(exc))
                send_kwargs.pop("thumbnail", None)
                try:
                    await _send_audio_rate_limited(bot, chat_id, send_kwargs)
                    return True, None
                except Exception as exc2:
                    logger.error("telegram_send_audio_failed", error=str(exc2))
                    return False, str(exc2)[:500]
            else:
                logger.error("telegram_send_audio_failed", error=str(exc))
                return False, str(exc)[:500]
    finally:
        cleanup_temp(temp_dir)


async def process_playlist(playlist_id: uuid.UUID) -> dict:
    settings = get_settings()
    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    try:
        return await _process_playlist(playlist_id, settings, bot)
    finally:
        try:
            await bot.session.close()
        except Exception as exc:
            logger.warning("telegram_bot_session_close_failed", error=str(exc))


async def _process_playlist(
    playlist_id: uuid.UUID, settings: Settings, bot: Bot
) -> dict:
    factory = get_session_factory(PROCESSING)
    download_tasks: dict[asyncio.Task[AudioDeliveryOutcome], uuid.UUID] = {}

    try:
        async with factory() as session:
            playlist = await _load_playlist(session, playlist_id)
            if playlist is None:
                return {"error": "playlist_not_found"}
            if playlist.status == PlaylistStatus.CANCELLED:
                delivered, delivery_failed = _delivery_counts(playlist.tracks)
                return {
                    "found": playlist.found_count,
                    "not_found": playlist.not_found_count,
                    "errors": playlist.error_count,
                    "delivered": delivered,
                    "delivery_failed": delivery_failed,
                    "cancelled": True,
                }

            playlist_repo = PlaylistRepository(session)
            track_repo = TrackRepository(session)
            checkpoint_repo = CheckpointRepository(session)
            user_repo = UserRepository(session)

            if not playlist.tracks and playlist.status == PlaylistStatus.PENDING:
                provider = get_provider(playlist.source_service)
                info = await provider.fetch_playlist(playlist.source_playlist_id)
                playlist.title = info.title
                playlist.author = info.author
                playlist.track_count = info.track_count
                for t in info.tracks:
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
                await session.commit()
                playlist = await _load_playlist(session, playlist_id)

            await playlist_repo.update_status(playlist_id, PlaylistStatus.PROCESSING)
            await session.commit()

            tracks = sorted(playlist.tracks, key=lambda t: t.position)
            work_items = [_snapshot_track(track) for track in tracks]
            chat_id = playlist.chat_id
            playlist_title = playlist.title
            progress_message_id = playlist.progress_message_id
            user_id = playlist.user_id

            matcher = TrackMatcher(
                [YouTubeMatchTarget(), SoundCloudMatchTarget()],
                settings.match_confidence_threshold,
            )

            found = playlist.found_count
            not_found = playlist.not_found_count
            errors = playlist.error_count

            async def _bounded_download(
                track_id: uuid.UUID, t_artist: str, t_title: str, url: str | None
            ) -> AudioDeliveryOutcome:
                try:
                    async with _get_download_semaphore():
                        sent, error = await _download_and_send_audio(
                            bot,
                            chat_id,
                            t_artist,
                            t_title,
                            url,
                        )
                except Exception as exc:
                    sent = False
                    error = str(exc)[:500]
                if not sent:
                    logger.error(
                        "audio_delivery_failed",
                        track_id=str(track_id),
                        artist=t_artist,
                        title=t_title,
                        error=error or "audio download or send failed",
                    )
                return AudioDeliveryOutcome(track_id, sent, error)

            def _queue_audio_delivery(
                track: TrackWorkItem, url: str | None
            ) -> None:
                task = asyncio.create_task(
                    _bounded_download(track.id, track.artist, track.title, url)
                )
                task.add_done_callback(
                    lambda t: logger.error(
                        "download_task_exception", error=str(t.exception())
                    ) if not t.cancelled() and t.exception() else None
                )
                download_tasks[task] = track.id

            BATCH_SIZE = 4
            match_sem = asyncio.Semaphore(BATCH_SIZE)
            BATCH_COMMIT_EVERY = settings.match_batch_commit_every
            _progress_lock = asyncio.Lock()
            _last_progress_edit: float = 0.0

            async def _push_progress(
                current_pos: int, current_track_label: str | None = None
            ) -> None:
                nonlocal _last_progress_edit
                if not (chat_id and progress_message_id):
                    return
                async with _progress_lock:
                    now = time.monotonic()
                    if now - _last_progress_edit < settings.progress_update_interval:
                        return
                    _last_progress_edit = now
                msg = format_processing_message(
                    playlist_title,
                    current_pos,
                    len(work_items),
                    found,
                    not_found,
                    errors,
                    current_track=current_track_label,
                )
                await _update_telegram_progress(
                    bot,
                    chat_id,
                    progress_message_id,
                    msg,
                )

            db_lock = asyncio.Lock()

            async def _match_one(track: TrackWorkItem) -> None:
                nonlocal found, not_found, errors

                async with match_sem:
                    async with db_lock:
                        await session.refresh(playlist)
                        if playlist.status == PlaylistStatus.CANCELLED:
                            return

                    current_label = f"{track.artist} — {track.title}"
                    await _push_progress(track.position, current_label)

                    match_error: str | None = None
                    result = None
                    try:
                        source = SourceTrack(
                            position=track.position,
                            title=track.title,
                            artist=track.artist,
                            album=track.album,
                            source_track_id=track.source_track_id,
                        )
                        result = await matcher.match(source)
                    except Exception as exc:
                        match_error = str(exc)[:500]
                        logger.error("track_processing_error", track_id=str(track.id), error=str(exc))

                    async with db_lock:
                        if match_error:
                            await track_repo.update_match(
                                track.id,
                                TrackMatchStatus.ERROR,
                                error_message=match_error,
                            )
                            track.match_status = TrackMatchStatus.ERROR
                            errors += 1
                        elif result and result.found:
                            await track_repo.update_match(
                                track.id,
                                TrackMatchStatus.FOUND,
                                confidence=result.confidence,
                                match_url=result.url,
                                match_title=result.title,
                                match_artist=result.artist,
                                match_source=result.source,
                                delivery_status=(
                                    TrackDeliveryStatus.PENDING
                                    if chat_id
                                    else TrackDeliveryStatus.NOT_REQUESTED
                                ),
                            )
                            found += 1
                            track.match_status = TrackMatchStatus.FOUND
                            track.match_url = result.url
                            if chat_id:
                                track.delivery_status = TrackDeliveryStatus.PENDING
                                _queue_audio_delivery(track, result.url)
                        else:
                            await track_repo.update_match(
                                track.id,
                                TrackMatchStatus.NOT_FOUND,
                                confidence=result.confidence if result else 0.0,
                                match_source=result.source if result else None,
                            )
                            not_found += 1
                            track.match_status = TrackMatchStatus.NOT_FOUND

                        await checkpoint_repo.save_position(playlist_id, track.position)
                        await playlist_repo.update_progress(playlist_id, found, not_found, errors)

                        if track.position % BATCH_COMMIT_EVERY == 0:
                            await session.commit()

            pending = [
                t for t in work_items
                if t.match_status == TrackMatchStatus.PENDING
            ]

            await session.refresh(playlist)
            if playlist.status == PlaylistStatus.CANCELLED:
                delivered, delivery_failed = _delivery_counts(work_items)
                return {
                    "found": found,
                    "not_found": not_found,
                    "errors": errors,
                    "delivered": delivered,
                    "delivery_failed": delivery_failed,
                    "cancelled": True,
                }

            if chat_id:
                for track in work_items:
                    if (
                        track.match_status == TrackMatchStatus.FOUND
                        and track.delivery_status == TrackDeliveryStatus.PENDING
                    ):
                        _queue_audio_delivery(track, track.match_url)

            match_results = await asyncio.gather(
                *[_match_one(t) for t in pending],
                return_exceptions=True,
            )
            match_errors = [
                result for result in match_results if isinstance(result, BaseException)
            ]
            if match_errors:
                raise match_errors[0]

            if pending:
                await session.commit()

            await session.refresh(playlist)
            if (
                playlist.status != PlaylistStatus.CANCELLED
                and chat_id
                and progress_message_id
                and pending
            ):
                msg = format_processing_message(
                    playlist_title,
                    len(work_items),
                    len(work_items),
                    found,
                    not_found,
                    errors,
                )
                await _update_telegram_progress(
                    bot,
                    chat_id,
                    progress_message_id,
                    msg,
                )

            delivery_outcomes = await _await_download_tasks(download_tasks)
            work_items_by_id = {track.id: track for track in work_items}
            for outcome in delivery_outcomes:
                await track_repo.update_delivery(
                    outcome.track_id,
                    TrackDeliveryStatus.SENT if outcome.sent else TrackDeliveryStatus.FAILED,
                    error_message=outcome.error,
                )
                work_items_by_id[outcome.track_id].delivery_status = (
                    TrackDeliveryStatus.SENT
                    if outcome.sent
                    else TrackDeliveryStatus.FAILED
                )
            if delivery_outcomes:
                await session.commit()

            delivered, delivery_failed = _delivery_counts(work_items)

            await session.refresh(playlist)
            if playlist.status == PlaylistStatus.CANCELLED:
                return {
                    "found": found,
                    "not_found": not_found,
                    "errors": errors,
                    "delivered": delivered,
                    "delivery_failed": delivery_failed,
                    "cancelled": True,
                }

            await playlist_repo.update_status(playlist_id, PlaylistStatus.COMPLETED)
            await user_repo.increment_stats(user_id, playlists=1, tracks=len(work_items))
            await session.commit()

            playlist = await _load_playlist(session, playlist_id)
            if playlist and playlist.chat_id:
                await _send_result(
                    bot,
                    playlist.chat_id,
                    playlist,
                    sorted(playlist.tracks, key=lambda t: t.position),
                    delivered,
                    delivery_failed,
                )

            logger.info(
                "playlist_completed",
                playlist_id=str(playlist_id),
                found=found,
                not_found=not_found,
                delivered=delivered,
                delivery_failed=delivery_failed,
            )
            return {
                "found": found,
                "not_found": not_found,
                "errors": errors,
                "delivered": delivered,
                "delivery_failed": delivery_failed,
            }

    except Exception as exc:
        logger.error("playlist_processing_failed", playlist_id=str(playlist_id), error=str(exc))
        async with factory() as session:
            repo = PlaylistRepository(session)
            await repo.update_status(playlist_id, PlaylistStatus.FAILED, str(exc)[:500])
            await session.commit()
        raise
    finally:
        if download_tasks:
            await asyncio.gather(*download_tasks, return_exceptions=True)


async def _load_playlist(session: AsyncSession, playlist_id: uuid.UUID) -> Playlist | None:
    result = await session.execute(
        select(Playlist)
        .options(selectinload(Playlist.tracks))
        .where(Playlist.id == playlist_id)
    )
    return result.scalar_one_or_none()


async def _update_telegram_progress(
    bot: Bot, chat_id: int, message_id: int, text: str
) -> None:
    try:
        await bot.edit_message_text(
            text=text, chat_id=chat_id, message_id=message_id, parse_mode="HTML"
        )
    except Exception as exc:
        if "message is not modified" in str(exc).lower():
            return
        logger.warning("telegram_progress_edit_failed", chat_id=chat_id, error=str(exc))


async def _send_result(
    bot: Bot,
    chat_id: int,
    playlist: Playlist,
    tracks: list[Track],
    delivery_sent: int,
    delivery_failed: int,
) -> None:
    try:
        text = format_completed_message(
            playlist.title,
            len(tracks),
            playlist.found_count,
            playlist.not_found_count,
            playlist.error_count,
            delivery_sent,
            delivery_failed,
        )
        await bot.send_message(chat_id, text, parse_mode="HTML")

        messages = build_export_messages(playlist.title, tracks)
        for msg in messages:
            await bot.send_message(chat_id, msg, parse_mode="HTML")
    except Exception as exc:
        logger.error("send_result_failed", chat_id=chat_id, error=str(exc))
