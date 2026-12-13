"""Yandex Music playlist, album, artist and track provider.

The public API (api.music.yandex.net) answers HTTP 451 to anonymous requests
from outside Russia/CIS, and the website then renders empty pages. Hosting the
bot abroad therefore needs YANDEX_MUSIC_TOKEN or YANDEX_PROXY_URL; without them
the user gets a clear explanation instead of a generic failure.
"""
import json
import re

import httpx

from playlist_bot.config import get_settings
from playlist_bot.logging_setup import get_logger
from playlist_bot.providers.base import PlaylistInfo, SourceTrack, clean_text
from playlist_bot.providers.http import BROWSER_USER_AGENT, request_with_retries
from playlist_bot.providers.registry import DetectedLink, PlaylistProvider

logger = get_logger(__name__)

API_BASE = "https://api.music.yandex.net"
WEB_BASE = "https://music.yandex.com"

_DOMAIN = r"https?://(?:next\.)?music\.yandex\.(?:ru|by|kz|uz|com)"

YANDEX_PLAYLIST_PATTERN = re.compile(
    _DOMAIN + r"/users/(?P<user>[^/?#\s]+)/playlists/(?P<kind>\d+)",
    re.IGNORECASE,
)
YANDEX_TRACK_PATTERN = re.compile(
    _DOMAIN + r"/(?:album/\d+/)?track/(?P<track_id>\d+)",
    re.IGNORECASE,
)
YANDEX_ALBUM_PATTERN = re.compile(
    _DOMAIN + r"/album/(?P<album_id>\d+)",
    re.IGNORECASE,
)
YANDEX_ARTIST_PATTERN = re.compile(
    _DOMAIN + r"/artist/(?P<artist_id>\d+)",
    re.IGNORECASE,
)
YANDEX_UUID_PLAYLIST_PATTERN = re.compile(
    _DOMAIN + r"/playlists/(?P<uuid>[^/?#\s]+)",
    re.IGNORECASE,
)

# Retries for timeouts and 5xx/429 answers (Yandex is flaky under load).
_RETRY_DELAYS: tuple[float, ...] = (1.0, 3.0)
_ARTIST_TOP_TRACKS = 50
_TRACK_BATCH_SIZE = 100

REGION_BLOCKED_HINT = (
    "🌍 Yandex Music не отдаёт данные серверу бота: сервис недоступен в регионе, "
    "где запущен бот (HTTP 451).\n"
    "Администратору: добавь YANDEX_MUSIC_TOKEN (токен аккаунта Яндекса) или "
    "YANDEX_PROXY_URL (прокси в России/СНГ) в настройки бота."
)


class YandexRegionError(ValueError):
    """Yandex Music refused the request because of the server's region."""

    def __init__(self, detail: str | None = None) -> None:
        message = f"{detail}\n\n{REGION_BLOCKED_HINT}" if detail else REGION_BLOCKED_HINT
        super().__init__(message)


def _artist_names(raw_artists: object) -> list[str]:
    if not isinstance(raw_artists, list):
        return []
    return [
        clean_text(artist["name"])
        for artist in raw_artists
        if isinstance(artist, dict) and artist.get("name")
    ]


def _track_from_api(
    data: object, position: int, default_artist: str, default_album: str | None
) -> SourceTrack | None:
    """Build a SourceTrack from an API track object (None if unusable)."""
    if not isinstance(data, dict) or not data.get("title"):
        return None
    title = clean_text(data["title"])
    version = clean_text(data.get("version"))
    if version and version.lower() not in title.lower():
        title = f"{title} ({version})"
    artists = _artist_names(data.get("artists"))
    albums = data.get("albums")
    album = None
    if isinstance(albums, list) and albums and isinstance(albums[0], dict):
        album = clean_text(albums[0].get("title")) or None
    return SourceTrack(
        position=position,
        title=title,
        artist=", ".join(artists) if artists else default_artist,
        album=album or default_album,
        source_track_id=str(data.get("id") or data.get("realId") or f"ym_{position}"),
    )


def _state_patch_operations(html: str) -> list[dict[str, object]]:
    operations: list[dict[str, object]] = []
    raw_matches = re.findall(
        r'__STATE_PATCHES__\s*\|\|\s*\[\]\)\.push\((\[[\s\S]*?\])\);',
        html,
    )
    for raw in raw_matches:
        try:
            patch = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(patch, list):
            operations.extend(
                operation for operation in patch if isinstance(operation, dict)
            )
    return operations


def _set_nested_object_value(target: dict[str, object], path: str, value: object) -> None:
    if not path:
        return
    parts = [part.replace("~1", "/").replace("~0", "~") for part in path.split("/")]
    current = target
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = value


def _parse_state_patch_tracks(
    html: str, title: str, collection: str, default_artist: str = "Unknown Artist"
) -> list[SourceTrack]:
    item_states: dict[int, dict[str, object]] = {}
    item_path = re.compile(
        rf"/{re.escape(collection)}/items/(\d+)(?:/(.*))?$"
    )
    for operation in _state_patch_operations(html):
        match = item_path.fullmatch(str(operation.get("path", "")))
        value = operation.get("value")
        if match is None:
            continue

        index = int(match.group(1))
        field = match.group(2)
        state = item_states.setdefault(index, {})
        if field == "data" and isinstance(value, dict):
            state["data"] = value
        elif field == "id":
            state["id"] = value
        elif field is None and isinstance(value, dict):
            state.update(
                {
                    key: item_value
                    for key, item_value in value.items()
                    if not (key == "data" and item_value is None)
                }
            )
        elif field is not None and field.startswith("data/"):
            data = state.get("data")
            if not isinstance(data, dict):
                data = {}
                state["data"] = data
            _set_nested_object_value(data, field.removeprefix("data/"), value)

    source_tracks: list[SourceTrack] = []
    for index, state in sorted(item_states.items()):
        data = state.get("data")
        if not isinstance(data, dict):
            data = state
        track_title = data.get("title")
        if not isinstance(track_title, str) or not track_title:
            continue

        artists = _artist_names(data.get("artists"))
        track_id = str(data.get("id") or state.get("id") or index + 1)
        source_tracks.append(
            SourceTrack(
                position=len(source_tracks) + 1,
                title=clean_text(track_title),
                artist=", ".join(artists) if artists else default_artist,
                album=title,
                source_track_id=track_id,
            )
        )

    return source_tracks


def _parse_uuid_playlist_tracks(html: str, title: str) -> list[SourceTrack]:
    return _parse_state_patch_tracks(html, title, "playlist")


def _parse_page_meta(html: str, collection: str) -> dict[str, object]:
    """Collect ``/<collection>/meta`` state patches into one dict."""
    metadata: dict[str, object] = {}
    metadata_path = f"/{collection}/meta"
    for operation in _state_patch_operations(html):
        path = str(operation.get("path", ""))
        value = operation.get("value")
        if path == metadata_path:
            if isinstance(value, dict):
                metadata = dict(value)
        elif path.startswith(f"{metadata_path}/"):
            _set_nested_object_value(metadata, path.removeprefix(f"{metadata_path}/"), value)
    return metadata


def _parse_album_page(html: str, album_id: str) -> PlaylistInfo:
    metadata: dict[str, object] = {}
    metadata_path = "/album/meta"
    for operation in _state_patch_operations(html):
        path = str(operation.get("path", ""))
        value = operation.get("value")
        if path == metadata_path:
            if isinstance(value, dict):
                metadata = value
        elif path.startswith(f"{metadata_path}/"):
            _set_nested_object_value(metadata, path.removeprefix(f"{metadata_path}/"), value)

    title_value = metadata.get("title")
    title = (
        clean_text(title_value)
        if isinstance(title_value, str) and title_value
        else f"Альбом {album_id}"
    )
    artists = _artist_names(metadata.get("artists"))
    author = ", ".join(artists) if artists else "Yandex Music"
    source_tracks = _parse_state_patch_tracks(html, title, "album", author)
    if not source_tracks:
        raise ValueError(
            f"Не удалось импортировать альбом Yandex Music {album_id}: "
            "страница вернула HTTP 200, но не содержит распознаваемых треков."
        )

    return PlaylistInfo(
        playlist_id=f"album:{album_id}",
        title=title,
        author=author,
        track_count=len(source_tracks),
        tracks=source_tracks,
    )


class YandexMusicProvider(PlaylistProvider):
    service_name = "yandex_music"

    @classmethod
    def detect_url(cls, url: str) -> DetectedLink | None:
        pl_match = YANDEX_PLAYLIST_PATTERN.search(url)
        if pl_match:
            user = pl_match.group("user")
            kind = pl_match.group("kind")
            return DetectedLink(
                service=cls.service_name,
                playlist_id=f"{user}:{kind}",
                url=url,
            )

        track_match = YANDEX_TRACK_PATTERN.search(url)
        if track_match:
            return DetectedLink(
                service=cls.service_name,
                playlist_id=f"track:{track_match.group('track_id')}",
                url=url,
            )

        alb_match = YANDEX_ALBUM_PATTERN.search(url)
        if alb_match:
            album_id = alb_match.group("album_id")
            return DetectedLink(
                service=cls.service_name,
                playlist_id=f"album:{album_id}",
                url=url,
            )

        artist_match = YANDEX_ARTIST_PATTERN.search(url)
        if artist_match:
            return DetectedLink(
                service=cls.service_name,
                playlist_id=f"artist:{artist_match.group('artist_id')}",
                url=url,
            )

        uuid_match = YANDEX_UUID_PLAYLIST_PATTERN.search(url)
        if uuid_match:
            uuid_str = uuid_match.group("uuid")
            return DetectedLink(
                service=cls.service_name,
                playlist_id=f"uuid:{uuid_str}",
                url=url,
            )

        return None

    # ------------------------------------------------------------------
    # HTTP helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _client_kwargs() -> dict:
        settings = get_settings()
        kwargs: dict = {
            "timeout": httpx.Timeout(20.0, connect=10.0),
            "headers": {
                "User-Agent": BROWSER_USER_AGENT,
                "Accept-Language": "ru,en;q=0.9",
            },
        }
        if settings.yandex_proxy_url.strip():
            kwargs["proxy"] = settings.yandex_proxy_url.strip()
        return kwargs

    @staticmethod
    def _api_headers() -> dict[str, str]:
        token = get_settings().yandex_music_token.strip()
        return {"Authorization": f"OAuth {token}"} if token else {}

    async def _request(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        **kwargs,
    ) -> httpx.Response:
        """Send a request, retrying timeouts and temporary server errors."""
        try:
            return await request_with_retries(
                client, method, url, retry_delays=_RETRY_DELAYS, **kwargs
            )
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            raise ValueError(
                "Yandex Music не отвечает. Попробуй ещё раз через пару минут."
            ) from exc

    async def _api_get(
        self, client: httpx.AsyncClient, path: str, params: dict | None = None
    ) -> httpx.Response:
        return await self._request(
            client, "GET", f"{API_BASE}{path}", params=params, headers=self._api_headers()
        )

    async def fetch_playlist(self, playlist_id: str) -> PlaylistInfo:
        try:
            client = httpx.AsyncClient(**self._client_kwargs())
        except ImportError as exc:  # socks5:// proxy without the socksio extra
            raise ValueError(
                "Для SOCKS-прокси Yandex Music установи пакет socksio (pip install socksio)."
            ) from exc

        async with client:
            if playlist_id.startswith("album:"):
                album_id = playlist_id.split(":", 1)[1]
                return await self._fetch_album(client, album_id)
            if playlist_id.startswith("uuid:"):
                uuid_str = playlist_id.split(":", 1)[1]
                return await self._fetch_uuid_playlist(client, uuid_str)
            if playlist_id.startswith("track:"):
                return await self._fetch_track(client, playlist_id.split(":", 1)[1])
            if playlist_id.startswith("artist:"):
                return await self._fetch_artist(client, playlist_id.split(":", 1)[1])

            parts = playlist_id.split(":", 1)
            user = parts[0]
            kind = parts[1] if len(parts) > 1 else parts[0]
            return await self._fetch_user_playlist(client, user, kind)

    # ------------------------------------------------------------------
    # Playlists
    # ------------------------------------------------------------------

    async def _tracks_from_playlist_items(
        self,
        client: httpx.AsyncClient,
        raw_items: object,
        default_album: str | None = None,
    ) -> list[SourceTrack]:
        """Convert playlist items, loading details for items that only carry ids."""
        items = raw_items if isinstance(raw_items, list) else []
        # Each slot is a full track object or the id of a track to load.
        slots: list[dict | str] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            track = item.get("track")
            if isinstance(track, dict) and track.get("title"):
                slots.append(track)
            elif "track" not in item and item.get("title"):
                slots.append(item)  # The item itself is a track object.
            elif item.get("id"):
                album_id = item.get("albumId")
                slots.append(f"{item['id']}:{album_id}" if album_id else str(item["id"]))

        missing_ids = [slot for slot in slots if isinstance(slot, str)]
        loaded = await self._load_tracks(client, missing_ids) if missing_ids else {}

        source_tracks: list[SourceTrack] = []
        for slot in slots:
            data = loaded.get(slot.split(":", 1)[0]) if isinstance(slot, str) else slot
            track = _track_from_api(
                data, len(source_tracks) + 1, "Unknown Artist", default_album
            )
            if track is not None:
                source_tracks.append(track)
        return source_tracks

    async def _load_tracks(
        self, client: httpx.AsyncClient, track_ids: list[str]
    ) -> dict[str, dict]:
        """Fetch full track objects for ``id[:albumId]`` strings, keyed by id."""
        loaded: dict[str, dict] = {}
        for start in range(0, len(track_ids), _TRACK_BATCH_SIZE):
            chunk = track_ids[start : start + _TRACK_BATCH_SIZE]
            res = await self._request(
                client,
                "POST",
                f"{API_BASE}/tracks",
                data={"track-ids": ",".join(chunk), "with-positions": "false"},
                headers=self._api_headers(),
            )
            if res.status_code != 200:
                logger.warning(
                    "yandex_track_details_failed",
                    http_status=res.status_code,
                    count=len(chunk),
                )
                continue
            for track in res.json().get("result") or []:
                if isinstance(track, dict) and track.get("id") is not None:
                    loaded[str(track["id"])] = track
        return loaded

    async def _fetch_user_playlist(
        self, client: httpx.AsyncClient, user: str, kind: str
    ) -> PlaylistInfo:
        res = await self._api_get(
            client, f"/users/{user}/playlists/{kind}", params={"rich-tracks": "true"}
        )
        if res.status_code == 451:
            logger.info("yandex_playlist_api_region_restricted", user=user, kind=kind)
            return await self._fetch_playlist_page(
                client,
                f"{WEB_BASE}/users/{user}/playlists/{kind}",
                playlist_id=f"{user}:{kind}",
                fallback_title="Плейлист Yandex Music",
                fallback_author=user,
                region_blocked=True,
            )
        if res.status_code == 404:
            raise ValueError("Плейлист Yandex Music не найден. Проверь ссылку.")
        if res.status_code != 200:
            raise ValueError(f"Не удалось получить плейлист Yandex Music (HTTP {res.status_code})")

        data = res.json().get("result") or {}
        title = clean_text(data.get("title")) or "Плейлист Yandex Music"
        owner_name = clean_text((data.get("owner") or {}).get("name")) or user
        source_tracks = await self._tracks_from_playlist_items(client, data.get("tracks"))
        if not source_tracks and data.get("visibility") == "private":
            raise ValueError("Этот плейлист Yandex Music приватный. Сделай его публичным.")

        logger.info(
            "yandex_playlist_fetched",
            user=user,
            kind=kind,
            track_count=len(source_tracks),
        )
        return PlaylistInfo(
            playlist_id=f"{user}:{kind}",
            title=title,
            author=owner_name,
            track_count=len(source_tracks),
            tracks=source_tracks,
        )

    async def _fetch_uuid_playlist(
        self, client: httpx.AsyncClient, uuid_str: str
    ) -> PlaylistInfo:
        res = await self._api_get(client, f"/playlist/{uuid_str}", params={"rich-tracks": "true"})
        region_blocked = res.status_code == 451
        if res.status_code == 200:
            data = res.json().get("result") or {}
            source_tracks = await self._tracks_from_playlist_items(client, data.get("tracks"))
            if source_tracks:
                title = clean_text(data.get("title")) or f"Плейлист {uuid_str}"
                author = clean_text((data.get("owner") or {}).get("name")) or "Yandex Music"
                logger.info(
                    "yandex_uuid_playlist_fetched",
                    uuid=uuid_str,
                    source="api",
                    track_count=len(source_tracks),
                )
                return PlaylistInfo(
                    playlist_id=f"uuid:{uuid_str}",
                    title=title,
                    author=author,
                    track_count=len(source_tracks),
                    tracks=source_tracks,
                )
        elif not region_blocked:
            logger.info("yandex_uuid_playlist_api_failed", uuid=uuid_str, http_status=res.status_code)

        return await self._fetch_playlist_page(
            client,
            f"{WEB_BASE}/playlists/{uuid_str}",
            playlist_id=f"uuid:{uuid_str}",
            fallback_title=f"Плейлист {uuid_str}",
            fallback_author="Yandex Music",
            region_blocked=region_blocked,
        )

    async def _fetch_playlist_page(
        self,
        client: httpx.AsyncClient,
        url: str,
        playlist_id: str,
        fallback_title: str,
        fallback_author: str,
        region_blocked: bool,
    ) -> PlaylistInfo:
        """Read a playlist from the server-rendered web page."""
        res = await self._request(client, "GET", url, follow_redirects=True)
        if res.status_code != 200:
            if region_blocked or res.status_code == 451:
                raise YandexRegionError()
            raise ValueError(f"Не удалось открыть плейлист Yandex Music (HTTP {res.status_code})")

        html = res.text
        title = fallback_title
        author = fallback_author

        # Title/author: JSON-LD (older pages) or the playlist meta state patch.
        ld_matches = re.findall(
            r'<script type="application/ld\+json">(.*?)</script>', html, re.DOTALL
        )
        for ld in ld_matches:
            try:
                ld_data = json.loads(ld)
                if ld_data.get("@type") == "MusicPlaylist":
                    title = clean_text(ld_data.get("name")) or title
                    author = clean_text((ld_data.get("author") or {}).get("name")) or author
                    break
            except Exception:
                pass
        meta = _parse_page_meta(html, "playlist")
        if isinstance(meta.get("title"), str) and meta["title"]:
            title = clean_text(meta["title"])
        owner = meta.get("owner")
        if isinstance(owner, dict) and owner.get("name"):
            author = clean_text(owner["name"])

        source_tracks = _parse_uuid_playlist_tracks(html, title)
        if not source_tracks:
            logger.warning(
                "yandex_playlist_page_parse_failed",
                url=url,
                region_blocked=region_blocked,
                state_patch_count=len(_state_patch_operations(html)),
            )
            if region_blocked:
                raise YandexRegionError()
            raise ValueError("Не удалось распознать треки в плейлисте Yandex Music.")

        logger.info(
            "yandex_playlist_page_fetched",
            playlist_id=playlist_id,
            title=title,
            track_count=len(source_tracks),
        )
        return PlaylistInfo(
            playlist_id=playlist_id,
            title=title,
            author=author,
            track_count=len(source_tracks),
            tracks=source_tracks,
        )

    # ------------------------------------------------------------------
    # Albums, artists, single tracks
    # ------------------------------------------------------------------

    async def _fetch_album(
        self, client: httpx.AsyncClient, album_id: str
    ) -> PlaylistInfo:
        res = await self._api_get(client, f"/albums/{album_id}/with-tracks")
        if res.status_code == 451:
            logger.info("yandex_album_api_region_restricted", album_id=album_id)
            return await self._fetch_album_page(client, album_id)
        if res.status_code == 404:
            raise ValueError("Альбом Yandex Music не найден. Проверь ссылку.")
        if res.status_code != 200:
            raise ValueError(f"Не удалось получить альбом Yandex Music (HTTP {res.status_code})")

        data = res.json().get("result") or {}
        title = clean_text(data.get("title")) or f"Альбом {album_id}"
        artists = _artist_names(data.get("artists"))
        author = ", ".join(artists) if artists else "Yandex Music"

        source_tracks: list[SourceTrack] = []
        for vol in data.get("volumes") or []:
            for t in vol if isinstance(vol, list) else []:
                track = _track_from_api(t, len(source_tracks) + 1, author, title)
                if track is not None:
                    # Album tracks always belong to this album.
                    source_tracks.append(
                        SourceTrack(
                            position=track.position,
                            title=track.title,
                            artist=track.artist,
                            album=title,
                            source_track_id=track.source_track_id,
                        )
                    )

        logger.info(
            "yandex_album_fetched",
            album_id=album_id,
            track_count=len(source_tracks),
        )
        return PlaylistInfo(
            playlist_id=f"album:{album_id}",
            title=title,
            author=author,
            track_count=len(source_tracks),
            tracks=source_tracks,
        )

    async def _fetch_album_page(
        self, client: httpx.AsyncClient, album_id: str
    ) -> PlaylistInfo:
        url = f"{WEB_BASE}/album/{album_id}"
        res = await self._request(client, "GET", url, follow_redirects=True)
        if res.status_code != 200:
            raise YandexRegionError(
                f"Не удалось открыть альбом Yandex Music (HTTP {res.status_code})"
            )

        try:
            info = _parse_album_page(res.text, album_id)
        except ValueError as exc:
            logger.warning(
                "yandex_album_page_parse_failed",
                album_id=album_id,
                http_status=res.status_code,
                response_bytes=len(res.content),
                state_patch_count=len(_state_patch_operations(res.text)),
                error=str(exc),
            )
            # We only get here after the API answered 451, so the empty page
            # is the region block again.
            raise YandexRegionError(str(exc)) from exc
        logger.info(
            "yandex_album_page_fetched",
            album_id=album_id,
            title=info.title,
            track_count=info.track_count,
        )
        return info

    async def _fetch_artist(
        self, client: httpx.AsyncClient, artist_id: str
    ) -> PlaylistInfo:
        res = await self._api_get(
            client,
            f"/artists/{artist_id}/tracks",
            params={"page": 0, "page-size": _ARTIST_TOP_TRACKS},
        )
        if res.status_code == 451:
            raise YandexRegionError()
        if res.status_code == 404:
            raise ValueError("Исполнитель Yandex Music не найден. Проверь ссылку.")
        if res.status_code != 200:
            raise ValueError(f"Не удалось получить треки исполнителя (HTTP {res.status_code})")

        raw_tracks = (res.json().get("result") or {}).get("tracks") or []
        artist_name = "Исполнитель"
        for raw in raw_tracks:
            artists = raw.get("artists") if isinstance(raw, dict) else None
            match = next(
                (
                    artist
                    for artist in artists or []
                    if isinstance(artist, dict)
                    and str(artist.get("id")) == str(artist_id)
                    and artist.get("name")
                ),
                None,
            )
            if match is not None:
                artist_name = clean_text(match["name"])
                break

        source_tracks: list[SourceTrack] = []
        for raw in raw_tracks:
            track = _track_from_api(raw, len(source_tracks) + 1, artist_name, None)
            if track is not None:
                source_tracks.append(track)
        return PlaylistInfo(
            playlist_id=f"artist:{artist_id}",
            title=f"{artist_name} — Популярные треки",
            author=artist_name,
            track_count=len(source_tracks),
            tracks=source_tracks,
        )

    async def _fetch_track(
        self, client: httpx.AsyncClient, track_id: str
    ) -> PlaylistInfo:
        res = await self._api_get(client, f"/tracks/{track_id}")
        if res.status_code == 451:
            raise YandexRegionError()
        if res.status_code != 200:
            raise ValueError(f"Не удалось получить трек Yandex Music (HTTP {res.status_code})")

        result = res.json().get("result") or []
        data = result[0] if isinstance(result, list) and result else None
        track = _track_from_api(data, 1, "Unknown Artist", None)
        if track is None:
            raise ValueError("Трек Yandex Music не найден. Проверь ссылку.")
        return PlaylistInfo(
            playlist_id=f"track:{track_id}",
            title=f"{track.artist} — {track.title}",
            author=track.artist,
            track_count=1,
            tracks=[track],
        )
