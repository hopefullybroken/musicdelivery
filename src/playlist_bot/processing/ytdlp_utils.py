"""Shared yt-dlp download utilities with cookies support and age-restriction fallback."""

import hashlib
import os
import tempfile
import threading

import yt_dlp

from playlist_bot.config import get_settings
from playlist_bot.logging_setup import get_logger

logger = get_logger(__name__)

_AGE_RESTRICTION_MSGS = (
    "sign in to confirm your age",
    "sign in to confirm you're not a bot",
    "sign in to confirm you’re not a bot",
    "confirm you're not a bot",
    "confirm you’re not a bot",
    "not a bot",
    "bot",
    "age-restricted",
    "age_gate",
    "too many requests",
    "http error 429",
    "http error 403",
    "private video",
    "video unavailable",
    "this video is unavailable",
    "not available on this app",
    "login required",
    "po token",
)


def _is_age_restricted(error: str) -> bool:
    err_lower = error.lower()
    return any(msg in err_lower for msg in _AGE_RESTRICTION_MSGS)


_COOKIE_TEMP_PATH = os.path.join(tempfile.gettempdir(), "yt_cookies.txt")
_cookie_lock = threading.Lock()
_cookie_written_hash: str | None = None


def _write_cookie_text(cookies_text: str) -> str:
    """Write YOUTUBE_COOKIES once; later calls reuse the file.

    Many download threads call this at the same time. Rewriting the file on
    every call let yt-dlp read a half-written cookie jar, so each write goes to
    a temporary file that atomically replaces the old one, and only when the
    content changed.
    """
    global _cookie_written_hash
    content = cookies_text.strip() + "\n"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()
    with _cookie_lock:
        if _cookie_written_hash == digest and os.path.isfile(_COOKIE_TEMP_PATH):
            return _COOKIE_TEMP_PATH
        tmp_path = f"{_COOKIE_TEMP_PATH}.{os.getpid()}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp_path, _COOKIE_TEMP_PATH)
        _cookie_written_hash = digest
    return _COOKIE_TEMP_PATH


def get_cookiefile() -> str | None:
    """Return path to cookie file, extracting from YOUTUBE_COOKIES env if provided."""
    settings = get_settings()
    # 1. Direct text from YOUTUBE_COOKIES env var (ideal for Railway/Docker secrets)
    cookies_text = getattr(settings, "youtube_cookies", "") or os.environ.get("YOUTUBE_COOKIES", "")
    if cookies_text and cookies_text.strip():
        try:
            return _write_cookie_text(cookies_text)
        except Exception as exc:
            logger.warning("failed_writing_cookie_env", error=str(exc))

    # 2. File path from YOUTUBE_COOKIES_FILE
    cookies_file = getattr(settings, "youtube_cookies_file", "")
    if cookies_file and os.path.isfile(cookies_file):
        return cookies_file

    return None


def build_ydl_opts(temp_dir: str, default_search: bool = False, use_cookies: bool = True) -> dict:
    """Build yt-dlp options including optional cookies file and mobile player client."""
    opts: dict = {
        "format": "ba[ext=m4a]/ba/b",
        "outtmpl": os.path.join(temp_dir, "%(title)s.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        "noplaylist": True,
        "concurrent_fragment_downloads": 4,
        "socket_timeout": 10,
        "retries": 2,
        "fragment_retries": 2,
        "extractor_retries": 2,
        "file_access_retries": 1,
        "no_color": True,
        "writethumbnail": True,
        "extractor_args": {
            "youtube": {
                "player_client": ["ios", "mweb", "android"],
            }
        },
    }
    if default_search:
        opts["default_search"] = "ytsearch1"

    # Use cookies if available
    if use_cookies:
        cookie_path = get_cookiefile()
        if cookie_path:
            opts["cookiefile"] = cookie_path
            logger.debug("ydl_using_cookies", cookiefile=cookie_path)

    return opts


_THUMB_EXTS = (".jpg", ".jpeg", ".png", ".webp")
# Leftovers of interrupted downloads that must never be sent as audio.
_PARTIAL_EXTS = (".part", ".ytdl", ".temp", ".tmp")


def collect_files(
    temp_dir: str, preferred_audio: str | None = None
) -> tuple[str | None, str | None]:
    """Return (audio_path, thumbnail_path) from temp_dir."""
    all_files = sorted(os.listdir(temp_dir))
    audio_files = [
        f
        for f in all_files
        if not f.lower().endswith(_THUMB_EXTS)
        and not f.lower().endswith(_PARTIAL_EXTS)
        and os.path.getsize(os.path.join(temp_dir, f)) > 0
    ]
    thumb_files = [f for f in all_files if f.lower().endswith(_THUMB_EXTS)]
    if preferred_audio and os.path.isfile(preferred_audio):
        audio_path = preferred_audio
    else:
        audio_path = os.path.join(temp_dir, audio_files[0]) if audio_files else None
    thumb_path = os.path.join(temp_dir, thumb_files[0]) if thumb_files else None
    return audio_path, thumb_path


def _clear_dir(temp_dir: str) -> None:
    if not os.path.isdir(temp_dir):
        return
    for f in os.listdir(temp_dir):
        try:
            os.remove(os.path.join(temp_dir, f))
        except Exception:
            pass


def cleanup_temp(temp_dir: str) -> None:
    """Remove all files in temp_dir and the directory itself."""
    _clear_dir(temp_dir)
    try:
        os.rmdir(temp_dir)
    except Exception:
        pass


def _safe_filename_part(text: str) -> str:
    cleaned = "".join(c if c.isalnum() or c in " -_.()" else "_" for c in text or "")
    return cleaned.strip(" ._")[:80] or "audio"


def build_audio_send_kwargs(
    chat_id: int,
    file_path: str,
    title: str,
    artist: str,
    thumb_path: str | None = None,
) -> dict:
    """Arguments for ``bot.send_audio`` with a readable file name and cover."""
    from aiogram.types import FSInputFile

    ext = os.path.splitext(file_path)[1].lower() or ".mp3"
    audio_filename = f"{_safe_filename_part(artist)} - {_safe_filename_part(title)}{ext}"
    send_kwargs: dict = dict(
        chat_id=chat_id,
        audio=FSInputFile(file_path, filename=audio_filename),
        title=(title or "")[:256] or None,
        performer=(artist or "")[:256] or None,
    )
    if (
        thumb_path
        and os.path.exists(thumb_path)
        and thumb_path.lower().endswith((".jpg", ".jpeg"))
    ):
        send_kwargs["thumbnail"] = FSInputFile(thumb_path)
    return send_kwargs


def download_audio(
    query: str,
    artist: str = "",
    title: str = "",
    is_url: bool = True,
    temp_dir: str | None = None,
) -> tuple[str | None, str, str, str, str | None]:
    """
    Download audio and thumbnail to a temp dir.

    Returns (file_path, temp_dir, resolved_title, resolved_artist, thumb_path).
    Prioritizes provided track metadata (artist, title) over raw YouTube video uploader titles.
    If the direct URL fails with bot verification / age restriction / 429, retries via text search.
    If YouTube completely blocks the datacenter IP, falls back to SoundCloud search.
    If cookies fail to load, automatically retries without cookies.
    """
    temp_dir = temp_dir or tempfile.mkdtemp()

    def _attempt(q: str, search: bool, use_cookies: bool = True) -> tuple[str | None, str | None, str, str, str]:
        # Start every attempt from an empty directory so leftovers of a failed
        # attempt (partial downloads) can never be picked up as the result.
        _clear_dir(temp_dir)
        attempt_opts = build_ydl_opts(temp_dir, default_search=search, use_cookies=use_cookies)
        try:
            with yt_dlp.YoutubeDL(attempt_opts) as ydl:
                info = ydl.extract_info(q, download=True) or {}
                if info.get("entries"):
                    # Search queries return a playlist wrapper around one result.
                    info = next((e for e in info["entries"] if e), {}) or {}
                yt_title = info.get("title") or "Unknown"
                yt_uploader = (
                    info.get("artist") or info.get("uploader") or info.get("channel") or "Unknown"
                )

                res_title = title.strip() if title and title.strip() else yt_title
                res_artist = artist.strip() if artist and artist.strip() else yt_uploader

                downloads = info.get("requested_downloads") or []
                reported_path = downloads[0].get("filepath") if downloads else None

            audio_path, thumb_path = collect_files(temp_dir, reported_path)
            if audio_path is None:
                return None, None, res_title, res_artist, "yt-dlp produced no audio file"
            return audio_path, thumb_path, res_title, res_artist, ""
        except Exception as exc:
            res_title = title if title else "Unknown"
            res_artist = artist if artist else "Unknown"
            return None, None, res_title, res_artist, str(exc)

    has_cookies = get_cookiefile() is not None

    # Attempt 1: normal download with cookies (if available)
    audio_path, thumb_path, res_title, res_artist, err_msg = _attempt(
        query, not is_url, use_cookies=has_cookies
    )

    # Fallback 1: If failed with cookies, retry without cookies
    if audio_path is None and has_cookies:
        logger.warning("ydl_retrying_without_cookies", query=query, cookie_error=err_msg)
        audio_path, thumb_path, res_title, res_artist, err_msg = _attempt(
            query, not is_url, use_cookies=False
        )

    # Fallback 2: If URL failed (bot confirmation, age gate, 429, geo block, deleted), retry with YouTube search
    search_term = f"{artist} {title}".strip() if (artist or title) else query
    if audio_path is None and is_url and search_term:
        logger.warning(
            "ydl_fallback_youtube_search",
            original_url=query,
            fallback_query=f"ytsearch1:{search_term}",
            previous_error=err_msg,
        )
        audio_path, thumb_path, res_title, res_artist, err_msg = _attempt(
            f"ytsearch1:{search_term}", True, use_cookies=has_cookies
        )
        if audio_path is None and has_cookies:
            audio_path, thumb_path, res_title, res_artist, err_msg = _attempt(
                f"ytsearch1:{search_term}", True, use_cookies=False
            )

    # Fallback 3: If YouTube blocks the datacenter IP entirely, search SoundCloud!
    if audio_path is None and search_term:
        logger.warning(
            "ydl_fallback_soundcloud_search",
            query=search_term,
            previous_error=err_msg,
        )
        audio_path, thumb_path, res_title, res_artist, err_msg = _attempt(
            f"scsearch1:{search_term}", True, use_cookies=False
        )

    if audio_path is None:
        logger.error("ydl_download_failed", query=query, error=err_msg)

    return audio_path, temp_dir, res_title, res_artist, thumb_path
