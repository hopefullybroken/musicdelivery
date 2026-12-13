"""Download a single track and send it to a chat (song search / inline mode)."""
import asyncio
import tempfile
from concurrent.futures import ThreadPoolExecutor

from aiogram import Bot

from playlist_bot.logging_setup import get_logger
from playlist_bot.processing.ytdlp_utils import (
    build_audio_send_kwargs,
    cleanup_temp,
    download_audio,
)

logger = get_logger(__name__)

# Interactive requests get their own small pool so a single song never waits
# behind the downloads of a 1000-track playlist.
_INTERACTIVE_EXECUTOR = ThreadPoolExecutor(max_workers=4, thread_name_prefix="song-download")
SINGLE_DOWNLOAD_TIMEOUT_SECONDS = 240


async def download_and_send_audio(bot: Bot, chat_id: int, url: str) -> bool:
    """Download ``url`` with yt-dlp and send it as audio. Returns True on success."""
    temp_dir = tempfile.mkdtemp()
    loop = asyncio.get_running_loop()
    future = loop.run_in_executor(
        _INTERACTIVE_EXECUTOR,
        lambda: download_audio(url, is_url=True, temp_dir=temp_dir),
    )
    try:
        file_path, _, title, artist, thumb_path = await asyncio.wait_for(
            asyncio.shield(future), timeout=SINGLE_DOWNLOAD_TIMEOUT_SECONDS
        )
    except (TimeoutError, asyncio.CancelledError) as exc:
        # yt-dlp cannot be interrupted; clean up once it finishes on its own.
        future.add_done_callback(lambda _: cleanup_temp(temp_dir))
        if isinstance(exc, asyncio.CancelledError):
            raise
        logger.error("single_download_timed_out", url=url)
        return False
    except Exception as exc:
        cleanup_temp(temp_dir)
        logger.error("single_download_failed", url=url, error=str(exc))
        return False

    try:
        if not file_path:
            return False
        send_kwargs = build_audio_send_kwargs(chat_id, file_path, title, artist, thumb_path)
        try:
            await bot.send_audio(**send_kwargs)
            return True
        except Exception as exc:
            if "thumbnail" not in send_kwargs:
                logger.error("single_send_failed", url=url, error=str(exc))
                return False
            logger.warning("single_send_retry_without_thumb", error=str(exc))
            send_kwargs.pop("thumbnail", None)
            try:
                await bot.send_audio(**send_kwargs)
                return True
            except Exception as exc2:
                logger.error("single_send_failed", url=url, error=str(exc2))
                return False
    finally:
        cleanup_temp(temp_dir)


_youtube = None


def _get_youtube():
    global _youtube
    if _youtube is None:
        from playlist_bot.targets.youtube import YouTubeMatchTarget

        _youtube = YouTubeMatchTarget()
    return _youtube


async def search_songs(query: str, timeout: float = 25.0) -> list[dict]:
    """Search YouTube (API first, then yt-dlp) within ``timeout`` seconds.

    Returns an empty list on timeout or error instead of raising, so callers
    can always answer the user.
    """
    yt = _get_youtube()

    async def _search() -> list[dict]:
        items = await yt._search_api(query)
        if not items:
            items = await yt._search_ytdlp(query)
        return items

    try:
        return await asyncio.wait_for(_search(), timeout=timeout)
    except TimeoutError:
        logger.warning("song_search_timed_out", query=query, timeout=timeout)
    except Exception as exc:
        logger.error("song_search_failed", query=query, error=str(exc))
    return []
