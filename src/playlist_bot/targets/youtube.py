import asyncio
import itertools
import re
import httpx
import yt_dlp

from playlist_bot.config import get_settings
from playlist_bot.logging_setup import get_logger
from playlist_bot.matching.matcher import MatchTarget
from playlist_bot.matching.normalizer import extract_primary_artist, strip_noise
from playlist_bot.matching.scorer import compute_confidence
from playlist_bot.processing.ytdlp_utils import get_cookiefile
from playlist_bot.providers.base import MatchResult, SourceTrack

logger = get_logger(__name__)


class YouTubeMatchTarget(MatchTarget):
    target_name = "youtube"

    # Class-level key-rotation state shared across all instances in a process.
    # _exhausted_keys: set of API keys that have hit their quota.
    # _key_cycle: infinite iterator over all configured keys.
    _exhausted_keys: set[str] = set()
    _key_cycle: "itertools.cycle | None" = None

    def __init__(self) -> None:
        # Instance-level semaphore so each asyncio event loop (e.g. Celery workers
        # using asyncio.run) gets its own semaphore and doesn't hit a stale one.
        self._search_sem = asyncio.Semaphore(2)
        self._ensure_key_cycle()

    @classmethod
    def _ensure_key_cycle(cls) -> None:
        """Initialise the key cycle from settings (idempotent)."""
        if cls._key_cycle is None:
            keys = get_settings().get_youtube_api_keys()
            cls._key_cycle = itertools.cycle(keys) if keys else None

    @classmethod
    def _get_next_key(cls) -> str | None:
        """Return the next non-exhausted API key, or None if all are exhausted."""
        settings = get_settings()
        all_keys = settings.get_youtube_api_keys()
        if not all_keys:
            return None

        # Attempt to find a key that isn't exhausted
        for _ in range(len(all_keys)):
            key = next(cls._key_cycle)  # type: ignore[arg-type]
            if key not in cls._exhausted_keys:
                return key

        # All keys exhausted
        return None

    @classmethod
    def _mark_key_exhausted(cls, key: str) -> None:
        cls._exhausted_keys.add(key)
        logger.warning(
            "youtube_api_key_exhausted",
            exhausted_count=len(cls._exhausted_keys),
            key_suffix=key[-6:] if key else "N/A",
        )

    async def _search_ytdlp(self, query: str) -> list[dict[str, str]]:
        """Use yt-dlp's ytsearch — no API key needed, handles rate limits internally."""
        loop = asyncio.get_running_loop()

        def _run() -> list[dict[str, str]]:
            ydl_opts = {
                "extract_flat": True,
                "quiet": True,
                "no_warnings": True,
                "socket_timeout": 10,
                "extractor_args": {
                    "youtube": {
                        "player_client": ["android", "ios", "web"],
                    }
                },
            }
            cookie_path = get_cookiefile()
            if cookie_path:
                ydl_opts["cookiefile"] = cookie_path
            results: list[dict[str, str]] = []
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(f"ytsearch5:{query}", download=False)
                    for entry in (info or {}).get("entries", []):
                        if entry and entry.get("id"):
                            results.append({
                                "video_id": entry["id"],
                                "title": entry.get("title") or "",
                                "channel": entry.get("uploader") or entry.get("channel") or "",
                                "duration": entry.get("duration"),
                            })
            except Exception as exc:
                logger.warning("youtube_ytdlp_search_failed", error=str(exc))
            return results

        async with self._search_sem:
            return await loop.run_in_executor(None, _run)

    async def _search_api(self, query: str) -> list[dict[str, str]]:
        key = self._get_next_key()
        if not key:
            return []

        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.get(
                    "https://www.googleapis.com/youtube/v3/search",
                    params={
                        "part": "snippet",
                        "q": query,
                        "type": "video",
                        "maxResults": 5,
                        "key": key,
                    },
                )
                if response.status_code in (403, 429):
                    self._mark_key_exhausted(key)
                    # Retry with the next key immediately
                    next_key = self._get_next_key()
                    if next_key and next_key != key:
                        return await self._search_api(query)
                    return []
                response.raise_for_status()
                data = response.json()

            results: list[dict[str, str]] = []
            for item in data.get("items", []):
                snippet = item.get("snippet", {})
                video_id = item.get("id", {}).get("videoId")
                if video_id:
                    results.append({
                        "video_id": video_id,
                        "title": snippet.get("title", ""),
                        "channel": snippet.get("channelTitle", ""),
                    })
            return results
        except Exception as exc:
            logger.warning("youtube_api_search_failed", error=str(exc))
            return []

    # Keep _search_web for compatibility but it is no longer called in the primary path
    async def _search_web(self, query: str) -> list[dict[str, str]]:
        return await self._search_ytdlp(query)

    async def search(self, query: str, source_track: SourceTrack) -> MatchResult | None:
        settings = get_settings()

        # Try API first; fall back to yt-dlp (no-quota, rate-limit-safe)
        items = await self._search_api(query)
        if not items:
            items = await self._search_ytdlp(query)

        if not items:
            return None

        best_confidence = 0.0
        best_item = None

        for item in items:
            video_title = item.get("title", "")
            channel = item.get("channel", "")
            duration_candidate = item.get("duration")
            # Convert float duration to int if needed
            if duration_candidate is not None:
                duration_candidate = int(duration_candidate)

            confidence = compute_confidence(
                source_track.artist,
                source_track.title,
                channel,
                video_title,
                duration_candidate=duration_candidate,
            )

            if confidence > best_confidence:
                best_confidence = confidence
                best_item = item

        if best_item is None:
            return None

        video_id = best_item["video_id"]
        return MatchResult(
            found=best_confidence >= settings.match_confidence_threshold,
            confidence=best_confidence,
            url=f"https://www.youtube.com/watch?v={video_id}",
            title=strip_noise(best_item.get("title", "")),
            artist=extract_primary_artist(best_item.get("channel", "")),
            source=self.target_name,
        )
