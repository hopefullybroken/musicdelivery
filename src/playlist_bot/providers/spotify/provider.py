import asyncio
import time
from typing import Any

import httpx
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_exponential

from playlist_bot.config import get_settings
from playlist_bot.logging_setup import get_logger
from playlist_bot.providers.base import PlaylistInfo, SourceTrack
from playlist_bot.providers.registry import SPOTIFY_PATTERNS, DetectedLink, PlaylistProvider
from playlist_bot.providers.spotify.errors import SpotifyAccessError, SpotifyNotFoundError

logger = get_logger(__name__)

TOKEN_URL = "https://accounts.spotify.com/api/token"
API_BASE = "https://api.spotify.com/v1"


class SpotifyProvider(PlaylistProvider):
    service_name = "spotify"

    def __init__(self) -> None:
        self._token: str | None = None
        self._token_expires_at: float = 0

    @classmethod
    def detect_url(cls, url: str) -> DetectedLink | None:
        for pattern in SPOTIFY_PATTERNS:
            match = pattern.search(url.strip())
            if match:
                item_type = match.groupdict().get("type", "playlist")
                item_id = match.group("id")
                playlist_id = f"{item_type}:{item_id}" if item_type == "album" else item_id
                return DetectedLink(service=cls.service_name, playlist_id=playlist_id, url=url)
        return None

    async def _get_token(self) -> str:
        if self._token and time.time() < self._token_expires_at - 60:
            return self._token

        settings = get_settings()
        if not settings.spotify_client_id or not settings.spotify_client_secret:
            raise RuntimeError("Spotify API credentials not configured")

        # A user refresh token can also read the user's private playlists;
        # Client Credentials is enough for public playlists and albums.
        if settings.spotify_refresh_token:
            grant = {
                "grant_type": "refresh_token",
                "refresh_token": settings.spotify_refresh_token,
            }
        else:
            grant = {"grant_type": "client_credentials"}

        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(
                TOKEN_URL,
                data=grant,
                auth=(settings.spotify_client_id, settings.spotify_client_secret),
            )
            if response.status_code in (400, 401):
                raise SpotifyAccessError(
                    f"Spotify rejected the API credentials (HTTP {response.status_code})"
                )
            response.raise_for_status()
            data = response.json()

        self._token = data["access_token"]
        self._token_expires_at = time.time() + data.get("expires_in", 3600)
        return self._token

    @retry(
        retry=retry_if_not_exception_type((SpotifyAccessError, SpotifyNotFoundError)),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=30),
    )
    async def _request(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        token = await self._get_token()
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(
                f"{API_BASE}{path}",
                headers={"Authorization": f"Bearer {token}"},
                params=params,
            )
            if response.status_code == 403:
                logger.warning("spotify_forbidden", path=path, body=response.text[:200])
                raise SpotifyAccessError(f"403 Forbidden: {path}")
            if response.status_code == 404:
                raise SpotifyNotFoundError(f"404 Not Found: {path}")
            if response.status_code == 429:
                retry_after = int(response.headers.get("Retry-After", "5") or 5)
                logger.warning("spotify_rate_limited", retry_after=retry_after)
                if retry_after > 10:
                    # Long bans would freeze the user's request; let the
                    # caller fall back to the embed page instead.
                    raise SpotifyAccessError(f"Rate limited for {retry_after}s")
                await asyncio.sleep(retry_after)
                response.raise_for_status()
            response.raise_for_status()
            return response.json()

    async def fetch_playlist(self, playlist_id: str) -> PlaylistInfo:
        if playlist_id.startswith("album:"):
            real_id = playlist_id.split(":", 1)[1]
            meta = await self._request(f"/albums/{real_id}")
            title = meta.get("name", "Unknown Album")
            artists = meta.get("artists") or []
            author = ", ".join(a.get("name", "") for a in artists if a.get("name")) or "Unknown"
            total = meta.get("total_tracks", 0)

            total = min(total, get_settings().max_playlist_tracks)

            tracks: list[SourceTrack] = []
            offset = 0
            limit = 50
            position = 1

            while offset < total:
                page = await self._request(
                    f"/albums/{real_id}/tracks",
                    params={"offset": offset, "limit": limit},
                )
                for item in page.get("items", []):
                    if not item or item.get("id") is None:
                        continue
                    track_artists = item.get("artists") or []
                    artist_name = ", ".join(a.get("name", "") for a in track_artists if a.get("name"))
                    tracks.append(
                        SourceTrack(
                            position=position,
                            title=item.get("name", "Unknown"),
                            artist=artist_name or author,
                            album=title,
                            source_track_id=item["id"],
                        )
                    )
                    position += 1

                offset += limit
                if not page.get("next"):
                    break

            return PlaylistInfo(
                playlist_id=playlist_id,
                title=title,
                author=author,
                track_count=len(tracks),
                tracks=tracks,
            )

        meta = await self._request(f"/playlists/{playlist_id}")
        title = meta.get("name", "Unknown Playlist")
        author = (meta.get("owner") or {}).get("display_name", "Unknown")
        total = meta.get("tracks", {}).get("total", 0)

        total = min(total, get_settings().max_playlist_tracks)

        tracks: list[SourceTrack] = []
        offset = 0
        limit = 100
        position = 1

        while offset < total:
            page = await self._request(
                f"/playlists/{playlist_id}/tracks",
                params={
                    "offset": offset,
                    "limit": limit,
                    "fields": "items(track(id,name,artists(name),album(name))),next",
                },
            )
            for item in page.get("items", []):
                track = item.get("track")
                if not track or track.get("id") is None:
                    continue
                artists = track.get("artists") or []
                artist_name = ", ".join(a.get("name", "") for a in artists if a.get("name"))
                album = (track.get("album") or {}).get("name")
                tracks.append(
                    SourceTrack(
                        position=position,
                        title=track.get("name", "Unknown"),
                        artist=artist_name or "Unknown Artist",
                        album=album,
                        source_track_id=track["id"],
                    )
                )
                position += 1

            offset += limit
            if not page.get("next"):
                break

        return PlaylistInfo(
            playlist_id=playlist_id,
            title=title,
            author=author,
            track_count=len(tracks),
            tracks=tracks,
        )
