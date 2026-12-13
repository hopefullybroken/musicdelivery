import re

import httpx

from playlist_bot.logging_setup import get_logger
from playlist_bot.providers.registry import (
    SPOTIFY_SHORT_LINK_PATTERN,
    DetectedLink,
    PlaylistProvider,
)
from playlist_bot.providers.soundcloud import SoundCloudProvider
from playlist_bot.providers.spotify.unofficial import SpotifyUnofficialProvider
from playlist_bot.providers.yandex import YandexMusicProvider

logger = get_logger(__name__)

_PROVIDERS: list[type[PlaylistProvider]] = [
    SpotifyUnofficialProvider,
    YandexMusicProvider,
    SoundCloudProvider,
]

_SPOTIFY_URL_IN_PAGE = re.compile(
    r"https://open\.spotify\.com/(?:[a-z-]+/)*(?:playlist|album|artist|track)/[A-Za-z0-9]+"
)


def detect_playlist_url(url: str) -> DetectedLink | None:
    """Detect music service from URL. Returns first matching provider."""
    for provider_cls in _PROVIDERS:
        detected = provider_cls.detect_url(url)
        if detected:
            return detected
    return None


async def _expand_spotify_short_link(
    url: str, client: httpx.AsyncClient | None = None
) -> str | None:
    """Follow a spotify.link share link to its open.spotify.com address."""
    own_client = client is None
    if client is None:
        client = httpx.AsyncClient(
            timeout=15,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (compatible; PlaylistBot/1.0)"},
        )
    try:
        response = await client.get(url)
        final_url = str(response.url)
        if _SPOTIFY_URL_IN_PAGE.match(final_url):
            return final_url
        # Branch.io sometimes answers browsers with an HTML page that
        # redirects with JavaScript; the target address is in the page.
        match = _SPOTIFY_URL_IN_PAGE.search(response.text)
        return match.group(0) if match else None
    except httpx.HTTPError as exc:
        logger.warning("spotify_short_link_failed", url=url, error=str(exc))
        return None
    finally:
        if own_client:
            await client.aclose()


async def resolve_playlist_link(
    url: str, client: httpx.AsyncClient | None = None
) -> DetectedLink | None:
    """Like detect_playlist_url, but also expands app share short links."""
    detected = detect_playlist_url(url)
    if detected is not None:
        return detected
    if SPOTIFY_SHORT_LINK_PATTERN.match(url):
        expanded = await _expand_spotify_short_link(url, client)
        if expanded:
            detected = detect_playlist_url(expanded)
            if detected is not None:
                return DetectedLink(
                    service=detected.service,
                    playlist_id=detected.playlist_id,
                    url=expanded,
                )
    return None


def get_provider(service: str) -> PlaylistProvider:
    mapping: dict[str, type[PlaylistProvider]] = {
        p.service_name: p for p in _PROVIDERS  # type: ignore[attr-defined]
    }
    provider_cls = mapping.get(service)
    if provider_cls is None:
        raise ValueError(f"Unsupported service: {service}")
    return provider_cls()


def supported_services() -> list[str]:
    return [p.service_name for p in _PROVIDERS]  # type: ignore[attr-defined]
