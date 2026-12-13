"""SoundCloud match target — searches via yt-dlp's scsearch prefix (no API key required)."""
import asyncio

import yt_dlp

from playlist_bot.config import get_settings
from playlist_bot.logging_setup import get_logger
from playlist_bot.matching.matcher import MatchTarget
from playlist_bot.matching.normalizer import extract_primary_artist, strip_noise
from playlist_bot.matching.scorer import compute_confidence
from playlist_bot.providers.base import MatchResult, SourceTrack

logger = get_logger(__name__)


class SoundCloudMatchTarget(MatchTarget):
    """Search SoundCloud for a track using yt-dlp's built-in scsearch extractor.

    No API key is needed — yt-dlp handles SoundCloud scraping internally.
    This target runs as a fallback alongside (or after) YouTubeMatchTarget.
    Because SoundCloud tracks are also downloadable via yt-dlp, the download
    pipeline already handles SoundCloud URLs without any additional changes.
    """

    target_name = "soundcloud"

    def __init__(self) -> None:
        # Semaphore to avoid hammering SoundCloud with too many concurrent scrapes
        self._search_sem = asyncio.Semaphore(2)

    async def _search_soundcloud(self, query: str) -> list[dict]:
        """Use yt-dlp scsearch5 to get up to 5 SoundCloud results."""
        loop = asyncio.get_running_loop()

        def _run() -> list[dict]:
            ydl_opts = {
                "extract_flat": True,
                "quiet": True,
                "no_warnings": True,
                "socket_timeout": 15,
            }
            results: list[dict] = []
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(f"scsearch5:{query}", download=False)
                    for entry in (info or {}).get("entries", []):
                        if not entry:
                            continue
                        url = entry.get("url") or entry.get("webpage_url") or ""
                        if not url:
                            continue
                        results.append({
                            "url": url,
                            "title": entry.get("title") or "",
                            "uploader": entry.get("uploader") or entry.get("channel") or "",
                            "duration": entry.get("duration"),
                        })
            except Exception as exc:
                logger.warning("soundcloud_search_failed", query=query, error=str(exc))
            return results

        async with self._search_sem:
            return await loop.run_in_executor(None, _run)

    async def search(self, query: str, source_track: SourceTrack) -> MatchResult | None:
        settings = get_settings()

        items = await self._search_soundcloud(query)
        if not items:
            return None

        best_confidence = 0.0
        best_item = None

        for item in items:
            sc_title = item.get("title", "")
            sc_uploader = item.get("uploader", "")
            duration_candidate = item.get("duration")
            if duration_candidate is not None:
                duration_candidate = int(duration_candidate)

            confidence = compute_confidence(
                source_track.artist,
                source_track.title,
                sc_uploader,
                sc_title,
                duration_candidate=duration_candidate,
            )

            if confidence > best_confidence:
                best_confidence = confidence
                best_item = item

        if best_item is None:
            return None

        return MatchResult(
            found=best_confidence >= settings.match_confidence_threshold,
            confidence=best_confidence,
            url=best_item["url"],
            title=strip_noise(best_item.get("title", "")),
            artist=extract_primary_artist(best_item.get("uploader", "")),
            source=self.target_name,
        )
