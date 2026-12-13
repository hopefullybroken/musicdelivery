"""Spotify provider using open embed page metadata (no authentication required).

Strategy:
  1. Fetch the embed page HTML for any Spotify entity.
  2. Extract the access token Spotify injects into the page (no login needed).
  3. For playlists / albums: use Spotify's internal partner API with that token
     to paginate through ALL tracks — fixes the critical truncation bug where the
     embed page only embeds the first ~30 items in its trackList JSON.
  4. For single tracks and artist top-tracks: parse trackList from the embed
     page __NEXT_DATA__ blob directly (no pagination needed).
"""
import asyncio
import json
import re
from typing import Any

import httpx
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_exponential

from playlist_bot.config import get_settings
from playlist_bot.logging_setup import get_logger
from playlist_bot.providers.base import PlaylistInfo, SourceTrack, clean_text
from playlist_bot.providers.registry import SPOTIFY_PATTERNS, DetectedLink, PlaylistProvider
from playlist_bot.providers.spotify.errors import SpotifyAccessError, SpotifyNotFoundError

logger = get_logger(__name__)

# Spotify's internal partner/web-player API — token is extracted from the embed page
_PARTNER_BASE = "https://api-partner.spotify.com/pathfinder/v1/query"

# Page size for track pagination (Spotify's own web player uses 25-50)
_PAGE_SIZE = 50

# The public embed page lists at most this many tracks.
_EMBED_TRACK_LIMIT = 100
_OFFICIAL_API_TIMEOUT_SECONDS = 45

TRUNCATED_NOTICE = (
    "Spotify отдал только первые {count} треков этого плейлиста. "
    "Чтобы загружать плейлисты целиком, администратор может указать "
    "SPOTIFY_CLIENT_ID и SPOTIFY_CLIENT_SECRET."
)


def _split_playlist_id(playlist_id: str) -> tuple[str, str]:
    """'album:ID' -> ('album', 'ID'); a bare ID is a playlist."""
    for item_type in ("artist", "album", "track", "playlist"):
        prefix = f"{item_type}:"
        if playlist_id.startswith(prefix):
            return item_type, playlist_id[len(prefix):]
    return "playlist", playlist_id


class SpotifyUnofficialProvider(PlaylistProvider):
    """Spotify provider using embed metadata extraction (no login or Spotify Premium needed)."""

    service_name = "spotify"

    @classmethod
    def detect_url(cls, url: str) -> DetectedLink | None:
        for pattern in SPOTIFY_PATTERNS:
            match = pattern.search(url.strip())
            if match:
                item_type = match.groupdict().get("type", "playlist")
                item_id = match.group("id")
                playlist_id = f"{item_type}:{item_id}" if item_type != "playlist" else item_id
                return DetectedLink(service=cls.service_name, playlist_id=playlist_id, url=url)
        return None

    # ------------------------------------------------------------------
    # Helpers: embed page parsing
    # ------------------------------------------------------------------

    @staticmethod
    def _build_embed_url(item_type: str, real_id: str) -> str:
        return f"https://open.spotify.com/embed/{item_type}/{real_id}"

    @staticmethod
    def _parse_next_data(html: str) -> dict[str, Any]:
        """Extract and parse the __NEXT_DATA__ JSON block from embed page HTML."""
        match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.DOTALL)
        if not match:
            raise SpotifyAccessError("Could not locate embed data script")
        try:
            return json.loads(match.group(1))
        except json.JSONDecodeError as e:
            raise SpotifyAccessError(f"Invalid JSON in embed page: {e}")

    @staticmethod
    def _extract_access_token(html: str) -> str | None:
        """Extract the Spotify access token injected into the embed page."""
        # Spotify injects: {"accessToken":"BQA...","accessTokenExpirationTimestampMs":...}
        match = re.search(r'"accessToken"\s*:\s*"([^"]+)"', html)
        if match:
            return match.group(1)
        return None

    # ------------------------------------------------------------------
    # Internal API: paginated playlist/album fetch
    # ------------------------------------------------------------------

    async def _fetch_playlist_tracks_api(
        self,
        client: httpx.AsyncClient,
        token: str,
        real_id: str,
    ) -> list[SourceTrack]:
        """Paginate through all tracks of a Spotify playlist via the internal partner API."""
        tracks: list[SourceTrack] = []
        offset = 0
        position = 1

        while True:
            params = {
                "operationName": "fetchPlaylist",
                "variables": json.dumps({
                    "uri": f"spotify:playlist:{real_id}",
                    "offset": offset,
                    "limit": _PAGE_SIZE,
                }),
                "extensions": json.dumps({
                    "persistedQuery": {
                        "version": 1,
                        "sha256Hash": "ae85b52abb74d20a4c331d4143d4772c95f34757bfa8c625474b912b9055b5c0",
                    }
                }),
            }
            headers = {"Authorization": f"Bearer {token}"}
            try:
                resp = await client.get(_PARTNER_BASE, params=params, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPStatusError as exc:
                logger.warning("spotify_partner_api_error", status=exc.response.status_code)
                break
            except Exception as exc:
                logger.warning("spotify_partner_api_failed", error=str(exc))
                break

            items = (
                data.get("data", {})
                .get("playlistV2", {})
                .get("content", {})
                .get("items", [])
            )
            if not items:
                break

            for item in items:
                track_data = (item.get("itemV2") or {}).get("data") or {}
                if not track_data or track_data.get("__typename") == "Episode":
                    # Skip podcasts / unavailable items but preserve positional numbering
                    position += 1
                    continue
                t_name = clean_text(track_data.get("name")) or "Unknown"
                t_artists = [
                    clean_text(a.get("profile", {}).get("name", ""))
                    for a in (track_data.get("artists") or {}).get("items", [])
                ]
                t_artist = ", ".join(a for a in t_artists if a) or "Unknown Artist"
                t_album = clean_text((track_data.get("albumOfTrack") or {}).get("name")) or None
                t_uri = track_data.get("uri") or ""
                t_id = t_uri.split(":")[-1] if t_uri else str(position)
                tracks.append(
                    SourceTrack(
                        position=position,
                        title=t_name,
                        artist=t_artist,
                        album=t_album,
                        source_track_id=t_id,
                    )
                )
                position += 1

            # Check pagination
            page_info = (
                data.get("data", {})
                .get("playlistV2", {})
                .get("content", {})
                .get("pagingInfo", {})
            )
            total_count = page_info.get("totalCount") or 0
            offset += _PAGE_SIZE
            if offset >= total_count or not items:
                break

        return tracks

    async def _fetch_album_tracks_api(
        self,
        client: httpx.AsyncClient,
        token: str,
        real_id: str,
        album_title: str,
    ) -> list[SourceTrack]:
        """Paginate through all tracks of a Spotify album via the internal partner API."""
        tracks: list[SourceTrack] = []
        offset = 0
        position = 1

        while True:
            params = {
                "operationName": "getAlbum",
                "variables": json.dumps({
                    "uri": f"spotify:album:{real_id}",
                    "locale": "",
                    "offset": offset,
                    "limit": _PAGE_SIZE,
                }),
                "extensions": json.dumps({
                    "persistedQuery": {
                        "version": 1,
                        "sha256Hash": "469874edcad37b7a379d4f22f0083a49ea3d6ae097916120d9bbe3e36ca79e9d",
                    }
                }),
            }
            headers = {"Authorization": f"Bearer {token}"}
            try:
                resp = await client.get(_PARTNER_BASE, params=params, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            except Exception as exc:
                logger.warning("spotify_partner_album_api_failed", error=str(exc))
                break

            disc_items = (
                data.get("data", {})
                .get("albumUnion", {})
                .get("tracks", {})
                .get("items", [])
            )
            if not disc_items:
                break

            for item in disc_items:
                track_data = item.get("track") or {}
                t_name = clean_text(track_data.get("name")) or "Unknown"
                t_artists = [
                    clean_text(a.get("profile", {}).get("name", ""))
                    for a in (track_data.get("artists") or {}).get("items", [])
                ]
                t_artist = ", ".join(a for a in t_artists if a) or "Unknown Artist"
                t_uri = track_data.get("uri") or ""
                t_id = t_uri.split(":")[-1] if t_uri else str(position)
                tracks.append(
                    SourceTrack(
                        position=position,
                        title=t_name,
                        artist=t_artist,
                        album=album_title,
                        source_track_id=t_id,
                    )
                )
                position += 1

            total_count = (
                data.get("data", {})
                .get("albumUnion", {})
                .get("tracks", {})
                .get("totalCount", 0)
            )
            offset += _PAGE_SIZE
            if offset >= total_count or not disc_items:
                break

        return tracks

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    async def fetch_playlist(self, playlist_id: str) -> PlaylistInfo:
        """Fetch a playlist, album, artist top tracks or a single track.

        With SPOTIFY_CLIENT_ID/SECRET configured the official Web API is tried
        first (complete track lists). The public embed page is the fallback and
        the only source without credentials.
        """
        item_type, real_id = _split_playlist_id(playlist_id)
        official = await self._fetch_via_official_api(item_type, real_id, playlist_id)
        if official is not None:
            return official
        return await self._fetch_via_embed(playlist_id)

    async def _fetch_via_official_api(
        self, item_type: str, real_id: str, playlist_id: str
    ) -> PlaylistInfo | None:
        settings = get_settings()
        if item_type not in ("playlist", "album"):
            return None
        if not (settings.spotify_client_id and settings.spotify_client_secret):
            return None

        from playlist_bot.providers.spotify.provider import SpotifyProvider

        api_id = real_id if item_type == "playlist" else f"album:{real_id}"
        try:
            info = await asyncio.wait_for(
                SpotifyProvider().fetch_playlist(api_id),
                timeout=_OFFICIAL_API_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            # Spotify-owned editorial playlists and some regions are not
            # available to third-party apps; the embed page still works.
            logger.info(
                "spotify_official_api_unavailable",
                playlist_id=playlist_id,
                error=f"{type(exc).__name__}: {exc}",
            )
            return None
        if not info.tracks:
            return None

        tracks = [
            SourceTrack(
                position=t.position,
                title=clean_text(t.title),
                artist=clean_text(t.artist),
                album=clean_text(t.album) or None,
                source_track_id=t.source_track_id,
            )
            for t in info.tracks
        ]
        logger.info(
            "spotify_fetched_via_official_api",
            playlist_id=playlist_id,
            track_count=len(tracks),
        )
        return PlaylistInfo(
            playlist_id=playlist_id,
            title=clean_text(info.title) or info.title,
            author=clean_text(info.author) or info.author,
            track_count=len(tracks),
            tracks=tracks,
        )

    @retry(
        retry=retry_if_not_exception_type(SpotifyNotFoundError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=5),
        reraise=True,
    )
    async def _fetch_via_embed(self, playlist_id: str) -> PlaylistInfo:
        """Fetch data from the public embed page (+ internal API when available)."""
        item_type, real_id = _split_playlist_id(playlist_id)

        embed_url = self._build_embed_url(item_type, real_id)

        logger.info(f"Fetching Spotify {item_type} via embed+partner API: {playlist_id}")

        page_headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }

        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as client:
                response = await client.get(embed_url, headers=page_headers)

                # Fallback: plain ID not found as playlist → try as album
                if response.status_code == 404 and item_type == "playlist":
                    embed_url = self._build_embed_url("album", real_id)
                    item_type = "album"
                    response = await client.get(embed_url, headers=page_headers)

                if response.status_code == 404:
                    raise SpotifyNotFoundError(f"Spotify link not found: {playlist_id}")
                if response.status_code != 200:
                    raise SpotifyAccessError(
                        f"HTTP error {response.status_code} fetching embed page"
                    )

                html = response.text

                # --- Parse basic metadata from __NEXT_DATA__ ---
                next_data = self._parse_next_data(html)
                page_props = next_data.get("props", {}).get("pageProps", {})
                if page_props.get("status") == 404:
                    raise SpotifyNotFoundError(
                        f"Spotify link not found (404 in payload): {playlist_id}"
                    )

                entity = page_props.get("state", {}).get("data", {}).get("entity", {})
                if not entity:
                    raise SpotifyAccessError(
                        f"Entity state missing in payload for {playlist_id}"
                    )

                # --- Single track: no pagination needed ---
                if item_type == "track":
                    track_title = (
                        clean_text(entity.get("title") or entity.get("name")) or "Unknown Track"
                    )
                    artists = entity.get("artists") or []
                    artist_name = (
                        ", ".join(clean_text(a.get("name")) for a in artists if a.get("name"))
                        or "Unknown Artist"
                    )
                    return PlaylistInfo(
                        playlist_id=playlist_id,
                        title=f"{artist_name} — {track_title}",
                        author=artist_name,
                        track_count=1,
                        tracks=[
                            SourceTrack(
                                position=1,
                                title=track_title,
                                artist=artist_name,
                                album=None,
                                source_track_id=entity.get("id", real_id),
                            )
                        ],
                    )

                # --- Artist top tracks: embed page is the only source ---
                if item_type == "artist":
                    artist_name = (
                        clean_text(entity.get("title") or entity.get("name")) or "Unknown Artist"
                    )
                    title = f"{artist_name} — Топ треки"
                    author = artist_name
                    raw_tracks = entity.get("trackList", [])
                    tracks: list[SourceTrack] = []
                    for idx, raw_track in enumerate(raw_tracks, 1):
                        t_title = clean_text(raw_track.get("title")) or "Unknown"
                        t_artist = clean_text(raw_track.get("subtitle")) or author or "Unknown Artist"
                        uri = raw_track.get("uri") or ""
                        t_id = uri.split(":")[-1] if ":" in uri else raw_track.get("uid", str(idx))
                        tracks.append(
                            SourceTrack(
                                position=idx,
                                title=t_title,
                                artist=t_artist,
                                album=None,
                                source_track_id=t_id,
                            )
                        )
                    logger.info(
                        f"Successfully retrieved artist '{title}' "
                        f"with {len(tracks)} top tracks via embed"
                    )
                    return PlaylistInfo(
                        playlist_id=playlist_id,
                        title=title,
                        author=author,
                        track_count=len(tracks),
                        tracks=tracks,
                    )

                # --- Playlist / Album: paginated partner API ---
                if item_type == "album":
                    title = clean_text(entity.get("title") or entity.get("name")) or "Unknown Album"
                else:
                    title = (
                        clean_text(entity.get("title") or entity.get("name")) or "Unknown Playlist"
                    )
                author = clean_text(entity.get("subtitle")) or "Unknown"

                # Extract the access token Spotify bakes into every embed page
                access_token = self._extract_access_token(html)

                if access_token:
                    if item_type == "album":
                        tracks = await self._fetch_album_tracks_api(
                            client, access_token, real_id, album_title=title
                        )
                    else:
                        tracks = await self._fetch_playlist_tracks_api(
                            client, access_token, real_id
                        )

                    if tracks:
                        logger.info(
                            f"Successfully retrieved {item_type} '{title}' with "
                            f"{len(tracks)} tracks via partner API (paginated)"
                        )
                        return PlaylistInfo(
                            playlist_id=playlist_id,
                            title=title,
                            author=author,
                            track_count=len(tracks),
                            tracks=tracks,
                        )

                    logger.warning(
                        "spotify_partner_api_returned_no_tracks",
                        playlist_id=playlist_id,
                        item_type=item_type,
                    )

                # Fallback: embed-page trackList (truncated to ~30, better than nothing)
                logger.warning(
                    "spotify_falling_back_to_embed_tracklist",
                    playlist_id=playlist_id,
                    reason="no_access_token" if not access_token else "partner_api_empty",
                )
                raw_tracks = entity.get("trackList", [])
                tracks = []
                for idx, raw_track in enumerate(raw_tracks, 1):
                    t_title = clean_text(raw_track.get("title")) or "Unknown"
                    t_artist = clean_text(raw_track.get("subtitle")) or author or "Unknown Artist"
                    uri = raw_track.get("uri") or ""
                    t_id = uri.split(":")[-1] if ":" in uri else raw_track.get("uid", str(idx))
                    tracks.append(
                        SourceTrack(
                            position=idx,
                            title=t_title,
                            artist=t_artist,
                            album=title if item_type == "album" else None,
                            source_track_id=t_id,
                        )
                    )

                logger.info(
                    f"Successfully retrieved {item_type} '{title}' "
                    f"with {len(tracks)} tracks via embed fallback"
                )
                notice = (
                    TRUNCATED_NOTICE.format(count=len(tracks))
                    if item_type == "playlist" and len(tracks) >= _EMBED_TRACK_LIMIT
                    else None
                )
                return PlaylistInfo(
                    playlist_id=playlist_id,
                    title=title,
                    author=author,
                    track_count=len(tracks),
                    tracks=tracks,
                    notice=notice,
                )

        except (SpotifyNotFoundError, SpotifyAccessError):
            raise
        except Exception as e:
            logger.error(f"Unexpected error fetching embed playlist: {e}")
            raise SpotifyAccessError(f"Failed to fetch Spotify playlist: {e}")
