"""SoundCloud playlist and track provider with short link & redirect support."""
import re
import time
from urllib.parse import urlsplit, urlunsplit

import httpx

from playlist_bot.config import get_settings
from playlist_bot.logging_setup import get_logger
from playlist_bot.providers.base import PlaylistInfo, SourceTrack, clean_text
from playlist_bot.providers.http import BROWSER_USER_AGENT, request_with_retries
from playlist_bot.providers.registry import DetectedLink, PlaylistProvider

logger = get_logger(__name__)

API_BASE = "https://api-v2.soundcloud.com"

SOUNDCLOUD_SHORT_PATTERN = re.compile(
    r"https?://(?:on\.soundcloud\.com|soundcloud\.app\.goo\.gl)/[a-zA-Z0-9_-]+",
    re.IGNORECASE,
)
SOUNDCLOUD_CANONICAL_PATTERN = re.compile(
    r"https?://(?:www\.|m\.)?soundcloud\.com/[^/]+/(?:sets/)?[^/?#\s]+",
    re.IGNORECASE,
)

# The public web client_id is marked as expiring; refresh it regularly and as
# soon as the API rejects it, instead of keeping it until the bot restarts.
_CLIENT_ID_TTL_SECONDS = 3600
_RETRY_DELAYS: tuple[float, ...] = (1.0, 3.0)
_STUB_BATCH_SIZE = 50

_HYDRATION_CLIENT_ID = re.compile(
    r'"hydratable"\s*:\s*"apiClient"\s*,\s*"data"\s*:\s*\{\s*"id"\s*:\s*"([0-9a-zA-Z]{32})"'
)
_SCRIPT_SRC = re.compile(r'<script[^>]+src="(https://a-v2\.sndcdn\.com/assets/[^"]+\.js)"')
_SCRIPT_CLIENT_ID = re.compile(r'client_id\s*[:=]\s*"([0-9a-zA-Z]{32})"')
_ARTIST_TITLE_SPLIT = re.compile(r"^(?P<artist>.+?)\s+[-–—]\s+(?P<title>.+)$")


def normalize_soundcloud_url(url: str) -> str:
    """Canonical page URL: soundcloud.com host, no tracking query or fragment.

    Share links carry ``?si=…&utm_source=…`` and the mobile site uses
    ``m.soundcloud.com``; both made /resolve fail or return the wrong object.
    Secret links keep their token because it is part of the path.
    """
    parts = urlsplit(url.strip())
    host = (parts.hostname or "soundcloud.com").lower()
    if host in ("m.soundcloud.com", "www.soundcloud.com"):
        host = "soundcloud.com"
    path = parts.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, "", ""))


def split_artist_title(track: dict, fallback_artist: str) -> tuple[str, str]:
    """Best guess of (artist, title) for a SoundCloud track.

    The uploader is often a label or a repost channel, and many uploads are
    titled "Artist - Song". Using the real artist makes the YouTube search far
    more accurate.
    """
    title = clean_text(track.get("title")) or "Unknown Track"
    publisher = track.get("publisher_metadata")
    publisher_artist = clean_text(publisher.get("artist")) if isinstance(publisher, dict) else ""
    if publisher_artist:
        prefix = re.match(
            rf"^{re.escape(publisher_artist)}\s*[-–—]\s*(.+)$", title, re.IGNORECASE
        )
        return publisher_artist, (prefix.group(1).strip() if prefix else title)

    split = _ARTIST_TITLE_SPLIT.match(title)
    if split:
        return split.group("artist").strip(), split.group("title").strip()

    user = track.get("user")
    username = clean_text(user.get("username")) if isinstance(user, dict) else ""
    return username or fallback_artist, title


class SoundCloudProvider(PlaylistProvider):
    service_name = "soundcloud"
    _cached_client_id: str | None = None
    _cached_at: float = 0.0

    @classmethod
    def detect_url(cls, url: str) -> DetectedLink | None:
        url_clean = url.strip()
        short = SOUNDCLOUD_SHORT_PATTERN.search(url_clean)
        if short:
            return DetectedLink(
                service=cls.service_name,
                playlist_id=f"short:{short.group(0)}",
                url=url_clean,
            )

        canonical = SOUNDCLOUD_CANONICAL_PATTERN.search(url_clean)
        if canonical:
            return DetectedLink(
                service=cls.service_name,
                playlist_id=f"url:{normalize_soundcloud_url(url_clean)}",
                url=url_clean,
            )

        return None

    # ------------------------------------------------------------------
    # client_id handling
    # ------------------------------------------------------------------

    @classmethod
    def _forget_client_id(cls) -> None:
        cls._cached_client_id = None
        cls._cached_at = 0.0

    async def _get_client_id(self, client: httpx.AsyncClient, refresh: bool = False) -> str:
        configured = get_settings().soundcloud_client_id.strip()
        if configured and not refresh:
            return configured

        cls = type(self)
        if (
            not refresh
            and cls._cached_client_id
            and time.monotonic() - cls._cached_at < _CLIENT_ID_TTL_SECONDS
        ):
            return cls._cached_client_id

        page = await request_with_retries(
            client, "GET", "https://soundcloud.com/", retry_delays=_RETRY_DELAYS
        )
        client_id = None
        match = _HYDRATION_CLIENT_ID.search(page.text)
        if match:
            client_id = match.group(1)
        else:
            for js_url in reversed(_SCRIPT_SRC.findall(page.text)):
                try:
                    js_res = await client.get(js_url)
                except httpx.HTTPError:
                    continue
                js_match = _SCRIPT_CLIENT_ID.search(js_res.text)
                if js_match:
                    client_id = js_match.group(1)
                    break

        if not client_id:
            raise ValueError("Не удалось получить ключ авторизации SoundCloud. Попробуй позже.")
        cls._cached_client_id = client_id
        cls._cached_at = time.monotonic()
        return client_id

    async def _api_get(
        self, client: httpx.AsyncClient, path: str, params: dict | None = None
    ) -> httpx.Response:
        """Call api-v2, refreshing an expired client_id once on 401/403."""
        client_id = await self._get_client_id(client)
        response: httpx.Response | None = None
        for attempt in range(2):
            response = await request_with_retries(
                client,
                "GET",
                f"{API_BASE}{path}",
                params={**(params or {}), "client_id": client_id},
                retry_delays=_RETRY_DELAYS,
            )
            if response.status_code not in (401, 403) or attempt == 1:
                break
            logger.info("soundcloud_client_id_rejected", http_status=response.status_code)
            self._forget_client_id()
            client_id = await self._get_client_id(client, refresh=True)
        assert response is not None
        return response

    # ------------------------------------------------------------------
    # Fetching
    # ------------------------------------------------------------------

    async def _enrich_stub_tracks(
        self,
        client: httpx.AsyncClient,
        stub_ids: list[str],
        playlist: dict | None = None,
    ) -> dict[str, dict]:
        """
        Batch-fetch full track data for track IDs that came back as stubs.

        SoundCloud only embeds the first few tracks of a set in full; the rest
        are ``{"id": ...}``. Returns a dict mapping track_id -> track data dict.
        """
        enriched: dict[str, dict] = {}
        extra: dict[str, str] = {}
        if playlist and playlist.get("id"):
            extra["playlistId"] = str(playlist["id"])
            if playlist.get("secret_token"):
                extra["playlistSecretToken"] = str(playlist["secret_token"])

        for i in range(0, len(stub_ids), _STUB_BATCH_SIZE):
            chunk = stub_ids[i : i + _STUB_BATCH_SIZE]
            try:
                res = await self._api_get(client, "/tracks", {"ids": ",".join(chunk), **extra})
            except httpx.HTTPError as exc:
                logger.warning("soundcloud_enrich_failed", error=str(exc))
                continue
            if res.status_code != 200:
                logger.warning("soundcloud_enrich_failed", http_status=res.status_code)
                continue
            for t in res.json():
                if isinstance(t, dict) and t.get("id"):
                    enriched[str(t["id"])] = t
        return enriched

    async def _expand_short_link(self, client: httpx.AsyncClient, raw_url: str) -> str:
        try:
            res = await request_with_retries(client, "GET", raw_url, retry_delays=_RETRY_DELAYS)
        except httpx.HTTPError as exc:
            raise ValueError("Не удалось открыть короткую ссылку SoundCloud.") from exc
        final_url = str(res.url)
        host = (urlsplit(final_url).hostname or "").lower()
        if res.status_code >= 400 or not host.endswith("soundcloud.com") or host == "on.soundcloud.com":
            raise ValueError(
                "Короткая ссылка SoundCloud не работает. Открой её в браузере и отправь "
                "полную ссылку вида soundcloud.com/…/sets/…"
            )
        return final_url

    async def fetch_playlist(self, playlist_id: str) -> PlaylistInfo:
        headers = {"User-Agent": BROWSER_USER_AGENT}
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(20.0, connect=10.0),
            headers=headers,
            follow_redirects=True,
        ) as client:
            try:
                return await self._fetch(client, playlist_id)
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                logger.warning("soundcloud_unreachable", playlist_id=playlist_id, error=str(exc))
                raise ValueError("SoundCloud не отвечает. Попробуй ещё раз через пару минут.") from exc

    async def _fetch(self, client: httpx.AsyncClient, playlist_id: str) -> PlaylistInfo:
        if playlist_id.startswith("short:"):
            target_url = await self._expand_short_link(client, playlist_id.split("short:", 1)[1])
        elif playlist_id.startswith("url:"):
            target_url = playlist_id.split("url:", 1)[1]
        else:
            target_url = f"https://soundcloud.com/{playlist_id}"
        target_url = normalize_soundcloud_url(target_url)

        res = await self._api_get(client, "/resolve", {"url": target_url})
        if res.status_code == 404:
            raise ValueError(
                "SoundCloud не нашёл эту ссылку. Проверь, что плейлист существует и открыт."
            )
        if res.status_code != 200:
            raise ValueError(f"Не удалось получить данные с SoundCloud (HTTP {res.status_code})")

        data = res.json()
        kind = data.get("kind")
        author = clean_text((data.get("user") or {}).get("username")) or "SoundCloud"
        if kind in ("playlist", "system-playlist"):
            title = clean_text(data.get("title")) or "SoundCloud Playlist"
            raw_tracks = data.get("tracks") or []
        elif kind == "track":
            artist, track_title = split_artist_title(data, author)
            title = f"{artist} — {track_title}"
            raw_tracks = [data]
        else:
            raise ValueError(
                "Эта ссылка SoundCloud не ведёт на плейлист, альбом или трек. "
                "Отправь ссылку вида soundcloud.com/…/sets/…"
            )

        # SoundCloud returns only {id: ...} "stubs" for most tracks of a set.
        stub_ids = [
            str(t["id"])
            for t in raw_tracks
            if isinstance(t, dict) and not (t.get("title") and t.get("user")) and t.get("id")
        ]
        enriched: dict[str, dict] = {}
        if stub_ids:
            logger.info(
                "soundcloud_fetching_stub_tracks",
                playlist_id=playlist_id,
                stub_count=len(stub_ids),
            )
            enriched = await self._enrich_stub_tracks(client, stub_ids, data)

        # Keep the playlist order; skip tracks that are deleted or private.
        source_tracks: list[SourceTrack] = []
        for t in raw_tracks:
            if not isinstance(t, dict):
                continue
            full = t if t.get("title") and t.get("user") else enriched.get(str(t.get("id")))
            if not full:
                continue
            artist, track_title = split_artist_title(full, author)
            source_tracks.append(
                SourceTrack(
                    position=len(source_tracks) + 1,
                    title=track_title,
                    artist=artist,
                    album=title,
                    source_track_id=str(full.get("id", f"sc_{len(source_tracks) + 1}")),
                )
            )

        if not source_tracks:
            raise ValueError("В этом плейлисте SoundCloud нет доступных треков.")

        logger.info(
            "soundcloud_playlist_fetched",
            playlist_id=playlist_id,
            target_url=target_url,
            track_count=len(source_tracks),
            stubs_enriched=len(enriched),
            stubs_skipped=len(stub_ids) - len(enriched),
        )
        return PlaylistInfo(
            playlist_id=playlist_id,
            title=title,
            author=author,
            track_count=len(source_tracks),
            tracks=source_tracks,
        )
