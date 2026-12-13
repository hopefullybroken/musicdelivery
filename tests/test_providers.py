"""Unit tests for Yandex Music and SoundCloud providers."""
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from playlist_bot.providers import detect_playlist_url, get_provider, yandex
from playlist_bot.providers.soundcloud import SoundCloudProvider
from playlist_bot.providers.yandex import YandexMusicProvider, _parse_uuid_playlist_tracks


def test_yandex_music_url_detection():
    playlist_url = "https://music.yandex.ru/users/yamusic-top/playlists/1000"
    detected = detect_playlist_url(playlist_url)
    assert detected is not None
    assert detected.service == "yandex_music"
    assert detected.playlist_id == "yamusic-top:1000"

    album_url = "https://music.yandex.ru/album/21530000"
    detected_album = detect_playlist_url(album_url)
    assert detected_album is not None
    assert detected_album.service == "yandex_music"
    assert detected_album.playlist_id == "album:21530000"

    uuid_url = "https://music.yandex.com/playlists/ar.a56053cb-75e4-4e70-a4c3-a1fc0c5e609f"
    detected_uuid = detect_playlist_url(uuid_url)
    assert detected_uuid is not None
    assert detected_uuid.service == "yandex_music"
    assert detected_uuid.playlist_id == "uuid:ar.a56053cb-75e4-4e70-a4c3-a1fc0c5e609f"



def test_soundcloud_url_detection():
    url = "https://soundcloud.com/royaltyfreebackgroundmusic/sets/creative-commons-music"
    detected = detect_playlist_url(url)
    assert detected is not None
    assert detected.service == "soundcloud"

    short_url = "https://on.soundcloud.com/IUpvchrdhSPOpMtbwF"
    detected_short = detect_playlist_url(short_url)
    assert detected_short is not None
    assert detected_short.service == "soundcloud"
    assert detected_short.playlist_id == "short:https://on.soundcloud.com/IUpvchrdhSPOpMtbwF"


def test_spotify_album_url_detection():
    album_url = "https://open.spotify.com/album/41Fh5UPAf0ofpcIwOke8TH?si=BJ7DGIgMT-68W5Oja8hkRw&utm_source=copy-link"
    detected = detect_playlist_url(album_url)
    assert detected is not None
    assert detected.service == "spotify"
    assert detected.playlist_id == "album:41Fh5UPAf0ofpcIwOke8TH"

    playlist_url = "https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M"
    detected_pl = detect_playlist_url(playlist_url)
    assert detected_pl is not None
    assert detected_pl.service == "spotify"
    assert detected_pl.playlist_id == "37i9dQZF1DXcBWIGoYBM5M"




@pytest.mark.asyncio
@pytest.mark.integration
async def test_yandex_playlist_fetch():
    provider = get_provider("yandex_music")
    assert isinstance(provider, YandexMusicProvider)

    info = await provider.fetch_playlist("yamusic-top:1000")
    assert info.playlist_id == "yamusic-top:1000"
    assert info.track_count > 0
    assert len(info.tracks) == info.track_count
    assert info.tracks[0].title != ""


@pytest.mark.asyncio
@pytest.mark.integration
async def test_yandex_uuid_playlist_fetch():
    provider = get_provider("yandex_music")
    info = await provider.fetch_playlist("uuid:ar.a56053cb-75e4-4e70-a4c3-a1fc0c5e609f")
    assert info.playlist_id == "uuid:ar.a56053cb-75e4-4e70-a4c3-a1fc0c5e609f"
    assert info.track_count > 0
    assert len(info.tracks) == info.track_count
    assert info.tracks[0].title == "Мутный тип"


def test_yandex_uuid_playlist_parser_handles_multiple_state_patches():
    html = r'''
    <script>
    (window.__STATE_PATCHES__ = window.__STATE_PATCHES__ || []).push([
      {"op":"add","path":"\u002Fplaylist\u002Fitems\u002F0","value":{
        "id":"track-1","data":{"id":"track-1","title":"Song","artists":[{"name":"Artist"}]}
      }}
    ]);
    </script>
    <script>
    (window.__STATE_PATCHES__ = window.__STATE_PATCHES__ || []).push([
      {"op":"add","path":"\u002Fplaylist\u002Fitems\u002F1","value":{
        "id":"track-2","data":{"id":"track-2","title":"Another Song","artists":[{"name":"Other"}]}
      }}
    ]);
    </script>
    '''

    tracks = _parse_uuid_playlist_tracks(html, "Playlist")

    assert [(track.position, track.title, track.artist, track.source_track_id) for track in tracks] == [
        (1, "Song", "Artist", "track-1"),
        (2, "Another Song", "Other", "track-2"),
    ]


@pytest.mark.asyncio
async def test_yandex_user_playlist_fetch_uses_api_response_fixture():
    def handle_request(request):
        assert request.url.path == "/users/test-user/playlists/42"
        return httpx.Response(
            200,
            json={
                "result": {
                    "title": "Fixture playlist",
                    "owner": {"name": "Fixture owner"},
                    "tracks": [
                        {
                            "track": {
                                "id": "track-1",
                                "title": "Song",
                                "artists": [{"name": "Artist"}],
                                "albums": [{"title": "Album"}],
                            }
                        },
                        {"track": None},
                        {
                            "track": {
                                "id": "track-2",
                                "title": "Second song",
                                "artists": [],
                                "albums": [],
                            }
                        },
                    ],
                }
            },
        )

    provider = YandexMusicProvider()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_request)) as client:
        info = await provider._fetch_user_playlist(client, "test-user", "42")

    assert (info.title, info.author, info.track_count) == (
        "Fixture playlist",
        "Fixture owner",
        2,
    )
    assert [
        (track.position, track.title, track.artist, track.album, track.source_track_id)
        for track in info.tracks
    ] == [
        (1, "Song", "Artist", "Album", "track-1"),
        (2, "Second song", "Unknown Artist", None, "track-2"),
    ]


@pytest.mark.asyncio
async def test_yandex_album_fetch_uses_api_response_fixture():
    def handle_request(request):
        assert request.url.path == "/albums/55/with-tracks"
        return httpx.Response(
            200,
            json={
                "result": {
                    "title": "Fixture album",
                    "artists": [{"name": "Album artist"}],
                    "volumes": [
                        [
                            {
                                "id": "album-track-1",
                                "title": "First song",
                                "artists": [{"name": "Track artist"}],
                            },
                            {
                                "id": "album-track-2",
                                "title": "Second song",
                                "artists": [],
                            },
                        ]
                    ],
                }
            },
        )

    provider = YandexMusicProvider()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_request)) as client:
        info = await provider._fetch_album(client, "55")

    assert (info.title, info.author, info.track_count) == (
        "Fixture album",
        "Album artist",
        2,
    )
    assert [
        (track.position, track.title, track.artist, track.album, track.source_track_id)
        for track in info.tracks
    ] == [
        (1, "First song", "Track artist", "Fixture album", "album-track-1"),
        (2, "Second song", "Album artist", "Fixture album", "album-track-2"),
    ]


@pytest.mark.asyncio
async def test_yandex_album_fetch_falls_back_to_public_page_on_http_451():
    html = (
        Path(__file__).parent / "fixtures" / "yandex_album_44037986.html"
    ).read_text(encoding="utf-8")
    requested_urls = []

    def handle_request(request):
        requested_urls.append(str(request.url))
        if request.url.host == "api.music.yandex.net":
            return httpx.Response(451)
        assert request.url.path == "/album/44037986"
        return httpx.Response(200, text=html)

    provider = YandexMusicProvider()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_request)) as client:
        info = await provider._fetch_album(client, "44037986")

    assert requested_urls == [
        "https://api.music.yandex.net/albums/44037986/with-tracks",
        "https://music.yandex.com/album/44037986",
    ]
    assert (info.playlist_id, info.title, info.author, info.track_count) == (
        "album:44037986",
        "Честный знак",
        "Yanix, Полка",
        1,
    )
    assert [
        (track.position, track.title, track.artist, track.album, track.source_track_id)
        for track in info.tracks
    ] == [
        (1, "Честный знак", "Yanix, Полка", "Честный знак", "155968258"),
    ]


@pytest.mark.asyncio
async def test_yandex_album_page_200_without_tracks_logs_parse_error(monkeypatch):
    html = r'''
    <script>
    (window.__STATE_PATCHES__ = window.__STATE_PATCHES__ || []).push([
      {"op":"replace","path":"\u002Falbum\u002Fmeta","value":{
        "id":44037986,"title":"Честный знак","artists":[{"name":"Yanix"}]
      }}
    ]);
    </script>
    '''
    requested_urls = []
    logger = Mock()
    monkeypatch.setattr(yandex, "logger", logger)

    def handle_request(request):
        requested_urls.append(str(request.url))
        if request.url.host == "api.music.yandex.net":
            return httpx.Response(451)
        return httpx.Response(200, text=html)

    provider = YandexMusicProvider()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_request)) as client:
        with pytest.raises(ValueError, match="44037986.*HTTP 200.*распознаваемых треков"):
            await provider._fetch_album(client, "44037986")

    assert requested_urls == [
        "https://api.music.yandex.net/albums/44037986/with-tracks",
        "https://music.yandex.com/album/44037986",
    ]
    logger.warning.assert_called_once()
    assert logger.warning.call_args.args == ("yandex_album_page_parse_failed",)
    assert logger.warning.call_args.kwargs["album_id"] == "44037986"
    assert logger.warning.call_args.kwargs["http_status"] == 200
    assert logger.warning.call_args.kwargs["state_patch_count"] == 1
    assert "HTTP 200" in logger.warning.call_args.kwargs["error"]
    assert [
        call.args[0] for call in logger.info.call_args_list
    ] == ["yandex_album_api_region_restricted"]


@pytest.mark.asyncio
@pytest.mark.parametrize(("status_code", "attempts"), [(403, 1), (500, 3)])
async def test_yandex_album_fetch_preserves_other_api_errors(monkeypatch, status_code, attempts):
    # Temporary server errors are retried; other errors fail immediately.
    monkeypatch.setattr(yandex, "_RETRY_DELAYS", (0, 0))
    requested_urls = []

    def handle_request(request):
        requested_urls.append(str(request.url))
        return httpx.Response(status_code)

    provider = YandexMusicProvider()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_request)) as client:
        with pytest.raises(ValueError, match=f"HTTP {status_code}"):
            await provider._fetch_album(client, "55")

    assert requested_urls == ["https://api.music.yandex.net/albums/55/with-tracks"] * attempts


@pytest.mark.asyncio
async def test_yandex_uuid_playlist_fetch_uses_html_fixture():
    html = """
    <script type="application/ld+json">
    {"@type":"MusicPlaylist","name":"Fixture UUID playlist",
     "author":{"name":"Fixture creator"}}
    </script>
    <script>
    (window.__STATE_PATCHES__ = window.__STATE_PATCHES__ || []).push([
      {"op":"add","path":"\\u002Fplaylist\\u002Fitems\\u002F0","value":{
        "id":"uuid-track-1","data":{"id":"uuid-track-1","title":"UUID song",
        "artists":[{"name":"UUID artist"}]}}
      }
    ]);
    </script>
    """

    def handle_request(request):
        if request.url.host == "api.music.yandex.net":
            # Region-blocked API: the provider falls back to the web page.
            assert request.url.path == "/playlist/ar.fixture-id"
            return httpx.Response(451)
        assert str(request.url) == "https://music.yandex.com/playlists/ar.fixture-id"
        return httpx.Response(200, text=html)

    provider = YandexMusicProvider()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle_request)) as client:
        info = await provider._fetch_uuid_playlist(client, "ar.fixture-id")

    assert (info.playlist_id, info.title, info.author, info.track_count) == (
        "uuid:ar.fixture-id",
        "Fixture UUID playlist",
        "Fixture creator",
        1,
    )
    assert [
        (track.position, track.title, track.artist, track.source_track_id)
        for track in info.tracks
    ] == [(1, "UUID song", "UUID artist", "uuid-track-1")]


@pytest.mark.asyncio
@pytest.mark.integration
async def test_soundcloud_short_url_fetch():
    provider = get_provider("soundcloud")
    info = await provider.fetch_playlist("short:https://on.soundcloud.com/IUpvchrdhSPOpMtbwF")
    assert info.track_count > 0


@pytest.mark.asyncio
@pytest.mark.integration
async def test_spotify_album_fetch():
    provider = get_provider("spotify")
    info = await provider.fetch_playlist("album:41Fh5UPAf0ofpcIwOke8TH")
    assert info.track_count == 12
    assert "NOVЫЙ" in info.title
    assert len(info.tracks) == 12
    assert info.tracks[0].title != ""


@pytest.mark.asyncio
@pytest.mark.integration
async def test_spotify_artist_fetch():
    provider = get_provider("spotify")
    info = await provider.fetch_playlist("artist:3EF8QyZyv6cYxCsIrlWdau")
    assert info.track_count > 0
    assert "Mamba" in info.title
    assert info.author == "Mamba"
    assert len(info.tracks) == info.track_count
