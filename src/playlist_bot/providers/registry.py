import re
from abc import ABC, abstractmethod
from dataclasses import dataclass

from playlist_bot.providers.base import PlaylistInfo


@dataclass(frozen=True)
class DetectedLink:
    service: str
    playlist_id: str
    url: str


class PlaylistProvider(ABC):
    service_name: str

    @abstractmethod
    async def fetch_playlist(self, playlist_id: str) -> PlaylistInfo:
        """Fetch full playlist metadata and tracks with pagination."""

    @classmethod
    @abstractmethod
    def detect_url(cls, url: str) -> DetectedLink | None:
        """Return parsed link info if URL matches this provider."""


# URL patterns for detection
SPOTIFY_PATTERNS = [
    # open.spotify.com/playlist/ID, /intl-de/album/ID, /embed/track/ID and the
    # legacy /user/<name>/playlist/ID form.
    re.compile(
        r"https?://(?:open|play)\.spotify\.com/"
        r"(?:intl-[a-z]{2}(?:-[a-z]{2,4})?/)?(?:embed/)?(?:user/[^/\s]+/)?"
        r"(?P<type>playlist|album|artist|track)/(?P<id>[a-zA-Z0-9]+)",
        re.IGNORECASE,
    ),
    re.compile(r"spotify:(?:user:[^:\s]+:)?(?P<type>playlist|album|artist|track):(?P<id>[a-zA-Z0-9]+)", re.IGNORECASE),
]

# Share links from the Spotify mobile apps redirect to open.spotify.com.
SPOTIFY_SHORT_LINK_PATTERN = re.compile(
    r"https?://(?:spotify\.link|spotify\.app\.link)/[^\s]+",
    re.IGNORECASE,
)

YOUTUBE_MUSIC_PATTERNS = [
    re.compile(
        r"https?://music\.youtube\.com/playlist\?list=(?P<id>[a-zA-Z0-9_-]+)",
        re.IGNORECASE,
    ),
]

DEEZER_PATTERNS = [
    re.compile(r"https?://(?:www\.)?deezer\.com/(?:\w+/)?playlist/(?P<id>\d+)", re.IGNORECASE),
]

SOUNDCLOUD_PATTERNS = [
    re.compile(
        r"https?://(?:www\.)?soundcloud\.com/[^/]+/sets/(?P<id>[^/?\s]+)",
        re.IGNORECASE,
    ),
]

APPLE_MUSIC_PATTERNS = [
    re.compile(
        r"https?://music\.apple\.com/[^/]+/playlist/[^/]+/(?P<id>pl\.[a-zA-Z0-9-]+)",
        re.IGNORECASE,
    ),
]
