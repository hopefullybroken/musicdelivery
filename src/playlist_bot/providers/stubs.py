"""Stub providers for future implementation."""

from playlist_bot.providers.registry import (
    APPLE_MUSIC_PATTERNS,
    DEEZER_PATTERNS,
    SOUNDCLOUD_PATTERNS,
    YOUTUBE_MUSIC_PATTERNS,
    DetectedLink,
    PlaylistProvider,
)
from playlist_bot.providers.base import PlaylistInfo


class _StubProvider(PlaylistProvider):
    def __init__(self, service_name: str, patterns: list) -> None:
        self.service_name = service_name
        self._patterns = patterns

    @classmethod
    def detect_url(cls, url: str) -> DetectedLink | None:
        return None

    async def fetch_playlist(self, playlist_id: str) -> PlaylistInfo:
        raise NotImplementedError(f"{self.service_name} provider coming soon")


# Register patterns for URL detection messages (detection only, fetch not implemented)
SUPPORTED_SOON = {
    "apple_music": APPLE_MUSIC_PATTERNS,
    "youtube_music": YOUTUBE_MUSIC_PATTERNS,
    "deezer": DEEZER_PATTERNS,
    "soundcloud": SOUNDCLOUD_PATTERNS,
}
