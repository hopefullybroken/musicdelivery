"""Offline tests for playlist fetching robustness (no network access)."""
import json

import httpx
import pytest

from playlist_bot.config import Settings
from playlist_bot.providers import detect_playlist_url, resolve_playlist_link, soundcloud, yandex
from playlist_bot.providers.base import PlaylistInfo, SourceTrack, clean_text
from playlist_bot.providers.soundcloud import (
    SoundCloudProvider,
    normalize_soundcloud_url,
    split_artist_title,
)
from playlist_bot.providers.spotify import unofficial
from playlist_bot.providers.spotify.unofficial import SpotifyUnofficialProvider
from playlist_bot.providers.yandex import YandexMusicProvider, YandexRegionError

CLIENT_ID = "A" * 32


def _settings(**overrides) -> Settings:
    return Settings(bot_token="test-token", channel_id="", **overrides)


def _patch_async_client(monkeypatch, module, handler) -> None:
    """Make every httpx.AsyncClient created by ``module`` use a mock transport."""
    real_client = httpx.AsyncClient

    def factory(*args, **kwargs):
        kwargs.pop("proxy", None)
        return real_client(*args, transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", factory)


# ---------------------------------------------------------------------------
# Link detection
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("url", "playlist_id"),
    [
        ("https://open.spotify.com/user/someone/playlist/37i9dQZF1DX0XUsuxWHRQd", "37i9dQZF1DX0XUsuxWHRQd"),
        ("https://open.spotify.com/intl-de/album/41Fh5UPAf0ofpcIwOke8TH?si=x", "album:41Fh5UPAf0ofpcIwOke8TH"),
        ("https://open.spotify.com/intl-pt-br/playlist/37i9dQZF1DX0XUsuxWHRQd", "37i9dQZF1DX0XUsuxWHRQd"),
        ("https://open.spotify.com/embed/track/0KZi2EIPlUGzm75Mcp9MGo", "track:0KZi2EIPlUGzm75Mcp9MGo"),
        ("spotify:user:someone:playlist:37i9dQZF1DX0XUsuxWHRQd", "37i9dQZF1DX0XUsuxWHRQd"),
    ],
)
def test_spotify_link_variants_are_detected(url, playlist_id):
    detected = detect_playlist_url(url)
    assert detected is not None
    assert (detected.service, detected.playlist_id) == ("spotify", playlist_id)


@pytest.mark.parametrize(
    ("url", "playlist_id"),
    [
        ("https://music.yandex.ru/album/123/track/456?utm_source=web", "track:456"),
        ("https://music.yandex.ru/track/456", "track:456"),
        ("https://music.yandex.kz/artist/36800", "artist:36800"),
        ("https://next.music.yandex.ru/playlists/lk.1a2b3c", "uuid:lk.1a2b3c"),
        ("https://music.yandex.ru/users/some.user/playlists/3?utm_medium=copy_link", "some.user:3"),
    ],
)
def test_yandex_link_variants_are_detected(url, playlist_id):
    detected = detect_playlist_url(url)
    assert detected is not None
    assert (detected.service, detected.playlist_id) == ("yandex_music", playlist_id)


def test_soundcloud_share_link_is_normalised():
    detected = detect_playlist_url(
        "https://m.soundcloud.com/artist/sets/mix/?si=abc&utm_source=clipboard&utm_medium=text"
    )
    assert detected is not None
    assert detected.playlist_id == "url:https://soundcloud.com/artist/sets/mix"
    # Secret links keep their token, which is part of the path.
    assert (
        normalize_soundcloud_url("https://soundcloud.com/a/sets/b/s-SeCrEt?si=1")
        == "https://soundcloud.com/a/sets/b/s-SeCrEt"
    )


@pytest.mark.asyncio
async def test_spotify_short_link_is_expanded():
    def handle(request):
        if request.url.host == "spotify.link":
            return httpx.Response(
                307,
                headers={"Location": "https://open.spotify.com/playlist/37i9dQZF1DX0XUsuxWHRQd?si=1"},
            )
        return httpx.Response(200, text="<html></html>")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), follow_redirects=True
    ) as client:
        detected = await resolve_playlist_link("https://spotify.link/AbCdEf123", client)

    assert detected is not None
    assert (detected.service, detected.playlist_id) == ("spotify", "37i9dQZF1DX0XUsuxWHRQd")


@pytest.mark.asyncio
async def test_spotify_short_link_html_interstitial_is_expanded():
    def handle(request):
        return httpx.Response(
            200,
            text='<a href="https://open.spotify.com/album/41Fh5UPAf0ofpcIwOke8TH?si=1">open</a>',
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        detected = await resolve_playlist_link("https://spotify.app.link/xyz", client)

    assert detected is not None
    assert detected.playlist_id == "album:41Fh5UPAf0ofpcIwOke8TH"


def test_clean_text_replaces_non_breaking_spaces():
    assert clean_text("Bring Me The Horizon,\xa0Sega Bodega ") == "Bring Me The Horizon, Sega Bodega"
    assert clean_text(None) == ""


# ---------------------------------------------------------------------------
# Spotify
# ---------------------------------------------------------------------------


def _embed_html(entity: dict) -> str:
    payload = {"props": {"pageProps": {"state": {"data": {"entity": entity}}}}}
    return (
        '<html><script id="__NEXT_DATA__" type="application/json">'
        f"{json.dumps(payload)}</script></html>"
    )


def _embed_tracks(count: int) -> list[dict]:
    return [
        {
            "uri": f"spotify:track:id{i}",
            "title": f"Song {i}",
            "subtitle": "Main Artist,\xa0Guest",
        }
        for i in range(1, count + 1)
    ]


@pytest.mark.asyncio
async def test_spotify_embed_fallback_cleans_artists(monkeypatch):
    monkeypatch.setattr(unofficial, "get_settings", lambda: _settings())
    html = _embed_html(
        {"type": "playlist", "title": "Mix", "subtitle": "DJ", "trackList": _embed_tracks(2)}
    )
    _patch_async_client(monkeypatch, unofficial, lambda request: httpx.Response(200, text=html))

    info = await SpotifyUnofficialProvider().fetch_playlist("37i9dQZF1DX0XUsuxWHRQd")

    assert (info.title, info.author, info.track_count, info.notice) == ("Mix", "DJ", 2, None)
    assert info.tracks[0].artist == "Main Artist, Guest"
    assert info.tracks[1].source_track_id == "id2"


@pytest.mark.asyncio
async def test_spotify_embed_fallback_warns_about_truncated_playlists(monkeypatch):
    monkeypatch.setattr(unofficial, "get_settings", lambda: _settings())
    html = _embed_html(
        {"type": "playlist", "title": "Huge", "subtitle": "DJ", "trackList": _embed_tracks(100)}
    )
    _patch_async_client(monkeypatch, unofficial, lambda request: httpx.Response(200, text=html))

    info = await SpotifyUnofficialProvider().fetch_playlist("37i9dQZF1DX0XUsuxWHRQd")

    assert info.track_count == 100
    assert info.notice and "100" in info.notice


@pytest.mark.asyncio
async def test_spotify_uses_official_api_when_credentials_are_configured(monkeypatch):
    from playlist_bot.providers.spotify import provider as official_module

    monkeypatch.setattr(
        unofficial, "get_settings", lambda: _settings(spotify_client_id="id", spotify_client_secret="s")
    )
    requested_ids = []

    async def fake_fetch(self, playlist_id):
        requested_ids.append(playlist_id)
        return PlaylistInfo(
            playlist_id=playlist_id,
            title="Full\xa0list",
            author="Owner",
            track_count=1,
            tracks=[SourceTrack(1, "Song", "A,\xa0B", None, "t1")],
        )

    monkeypatch.setattr(official_module.SpotifyProvider, "fetch_playlist", fake_fetch)
    _patch_async_client(
        monkeypatch, unofficial, lambda request: pytest.fail("embed page must not be used")
    )

    info = await SpotifyUnofficialProvider().fetch_playlist("album:41Fh5UPAf0ofpcIwOke8TH")

    assert requested_ids == ["album:41Fh5UPAf0ofpcIwOke8TH"]
    assert (info.playlist_id, info.title, info.tracks[0].artist) == (
        "album:41Fh5UPAf0ofpcIwOke8TH",
        "Full list",
        "A, B",
    )


@pytest.mark.asyncio
async def test_spotify_falls_back_to_embed_when_official_api_fails(monkeypatch):
    from playlist_bot.providers.spotify import provider as official_module
    from playlist_bot.providers.spotify.errors import SpotifyNotFoundError

    monkeypatch.setattr(
        unofficial, "get_settings", lambda: _settings(spotify_client_id="id", spotify_client_secret="s")
    )

    async def failing_fetch(self, playlist_id):
        raise SpotifyNotFoundError("editorial playlists are not available to apps")

    monkeypatch.setattr(official_module.SpotifyProvider, "fetch_playlist", failing_fetch)
    html = _embed_html(
        {"type": "playlist", "title": "Editorial", "subtitle": "Spotify", "trackList": _embed_tracks(3)}
    )
    _patch_async_client(monkeypatch, unofficial, lambda request: httpx.Response(200, text=html))

    info = await SpotifyUnofficialProvider().fetch_playlist("37i9dQZF1DX0XUsuxWHRQd")

    assert (info.title, info.track_count) == ("Editorial", 3)


# ---------------------------------------------------------------------------
# SoundCloud
# ---------------------------------------------------------------------------


@pytest.fixture
def fresh_soundcloud(monkeypatch):
    SoundCloudProvider._forget_client_id()
    monkeypatch.setattr(soundcloud, "_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(soundcloud, "get_settings", lambda: _settings())
    yield SoundCloudProvider()
    SoundCloudProvider._forget_client_id()


def _homepage(client_id: str) -> str:
    return (
        '<script>window.__sc_hydration = [{"hydratable":"apiClient","data":'
        f'{{"id":"{client_id}","isExpiring":true}}}}];</script>'
    )


def test_split_artist_title_prefers_real_artist():
    assert split_artist_title(
        {"title": "Hero", "user": {"username": "Monstercat"},
         "publisher_metadata": {"artist": "Pegboard Nerds"}},
        "x",
    ) == ("Pegboard Nerds", "Hero")
    assert split_artist_title(
        {"title": "Pegboard Nerds - Hero", "user": {"username": "Monstercat"},
         "publisher_metadata": {"artist": "Pegboard Nerds"}},
        "x",
    ) == ("Pegboard Nerds", "Hero")
    assert split_artist_title(
        {"title": "Artist – Song (Remix)", "user": {"username": "Reposts"}}, "x"
    ) == ("Artist", "Song (Remix)")
    assert split_artist_title({"title": "Untitled", "user": {"username": "Uploader"}}, "x") == (
        "Uploader",
        "Untitled",
    )


@pytest.mark.asyncio
async def test_soundcloud_refreshes_expired_client_id_and_keeps_order(fresh_soundcloud):
    ids = iter(["B" * 32, "C" * 32])
    seen_client_ids = []

    def handle(request):
        if request.url.host == "soundcloud.com":
            return httpx.Response(200, text=_homepage(next(ids)))
        seen_client_ids.append(request.url.params["client_id"])
        if request.url.params["client_id"] == "B" * 32:
            return httpx.Response(401)  # expired key
        if request.url.path == "/resolve":
            assert request.url.params["url"] == "https://soundcloud.com/dj/sets/mix"
            return httpx.Response(
                200,
                json={
                    "kind": "playlist",
                    "id": 99,
                    "title": "Mix",
                    "user": {"username": "DJ"},
                    "tracks": [
                        {"id": 1, "title": "One", "user": {"username": "DJ"}},
                        {"id": 2},
                        {"id": 3},
                    ],
                },
            )
        assert request.url.path == "/tracks"
        assert request.url.params["ids"] == "2,3"
        assert request.url.params["playlistId"] == "99"
        return httpx.Response(
            200, json=[{"id": 3, "title": "Artist - Three", "user": {"username": "DJ"}}]
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        info = await fresh_soundcloud._fetch(
            client, "url:https://soundcloud.com/dj/sets/mix"
        )

    assert seen_client_ids[0] == "B" * 32
    assert set(seen_client_ids[1:]) == {"C" * 32}
    # Track 2 is deleted/private and skipped; order and positions stay intact.
    assert [(t.position, t.artist, t.title, t.source_track_id) for t in info.tracks] == [
        (1, "DJ", "One", "1"),
        (2, "Artist", "Three", "3"),
    ]


@pytest.mark.asyncio
async def test_soundcloud_reads_client_id_from_scripts_when_not_hydrated(fresh_soundcloud):
    def handle(request):
        if request.url.host == "soundcloud.com":
            return httpx.Response(
                200, text='<script crossorigin src="https://a-v2.sndcdn.com/assets/1-abc.js"></script>'
            )
        if request.url.host == "a-v2.sndcdn.com":
            return httpx.Response(200, text=f'n={{client_id: "{CLIENT_ID}",env:"production"}}')
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        assert await fresh_soundcloud._get_client_id(client) == CLIENT_ID


@pytest.mark.asyncio
async def test_soundcloud_rejects_profile_links_with_clear_message(fresh_soundcloud):
    def handle(request):
        if request.url.host == "soundcloud.com":
            return httpx.Response(200, text=_homepage(CLIENT_ID))
        return httpx.Response(200, json={"kind": "user", "username": "dj"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(ValueError, match="sets"):
            await fresh_soundcloud._fetch(client, "url:https://soundcloud.com/dj/tracks")


@pytest.mark.asyncio
async def test_soundcloud_dead_short_link_has_clear_message(fresh_soundcloud):
    def handle(request):
        if request.url.host == "soundcloud.com":
            return httpx.Response(200, text=_homepage(CLIENT_ID))
        return httpx.Response(404)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handle), follow_redirects=True
    ) as client:
        with pytest.raises(ValueError, match="Короткая ссылка"):
            await fresh_soundcloud._fetch(client, "short:https://on.soundcloud.com/dead")


# ---------------------------------------------------------------------------
# Yandex Music
# ---------------------------------------------------------------------------


@pytest.fixture
def yandex_provider(monkeypatch):
    monkeypatch.setattr(yandex, "_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(yandex, "get_settings", lambda: _settings())
    return YandexMusicProvider()


@pytest.mark.asyncio
async def test_yandex_user_playlist_region_block_explains_fix(yandex_provider):
    # From outside Russia/CIS the API answers 451 and the page is an empty shell.
    def handle(request):
        if request.url.host == "api.music.yandex.net":
            return httpx.Response(451, json={"error": {"name": "Unavailable For Legal Reasons"}})
        return httpx.Response(200, text="<html><script>window.__CONFIG_ENV__={}</script></html>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(YandexRegionError, match="YANDEX_MUSIC_TOKEN"):
            await yandex_provider._fetch_user_playlist(client, "someone", "3")


@pytest.mark.asyncio
async def test_yandex_sends_oauth_token_and_loads_missing_track_details(monkeypatch, yandex_provider):
    monkeypatch.setattr(yandex, "get_settings", lambda: _settings(yandex_music_token="secret"))
    posted = []

    def handle(request):
        assert request.headers.get("Authorization") == "OAuth secret"
        if request.method == "POST":
            posted.append(request.content.decode())
            return httpx.Response(
                200,
                json={"result": [
                    {"id": 20, "title": "Loaded", "version": "Remix", "artists": [{"name": "B"}]},
                ]},
            )
        return httpx.Response(
            200,
            json={"result": {
                "title": "Mine",
                "owner": {"name": "Me"},
                "tracks": [
                    {"id": 10, "track": {"id": 10, "title": "Full", "artists": [{"name": "A"}]}},
                    {"id": 20, "albumId": 7},
                ],
            }},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        info = await yandex_provider._fetch_user_playlist(client, "me", "3")

    assert len(posted) == 1 and "20%3A7" in posted[0]
    assert [(t.position, t.artist, t.title) for t in info.tracks] == [
        (1, "A", "Full"),
        (2, "B", "Loaded (Remix)"),
    ]


@pytest.mark.asyncio
async def test_yandex_uuid_playlist_uses_api_when_available(yandex_provider):
    def handle(request):
        assert request.url.host == "api.music.yandex.net"
        assert request.url.path == "/playlist/lk.abc"
        return httpx.Response(
            200,
            json={"result": {
                "title": "Shared",
                "owner": {"name": "Friend"},
                "tracks": [{"track": {"id": 1, "title": "Song", "artists": [{"name": "X"}]}}],
            }},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        info = await yandex_provider._fetch_uuid_playlist(client, "lk.abc")

    assert (info.title, info.author, info.track_count) == ("Shared", "Friend", 1)


@pytest.mark.asyncio
async def test_yandex_retries_timeouts_then_succeeds(yandex_provider):
    calls = 0

    def handle(request):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(
            200,
            json={"result": [{"id": 5, "title": "Single", "artists": [{"name": "Solo"}]}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        info = await yandex_provider._fetch_track(client, "5")

    assert calls == 2
    assert (info.title, info.track_count) == ("Solo — Single", 1)
