import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from playlist_bot.matching.matcher import MatchTarget, TrackMatcher
from playlist_bot.providers.base import MatchResult, SourceTrack
from playlist_bot.targets.soundcloud import SoundCloudMatchTarget
from playlist_bot.targets.youtube import YouTubeMatchTarget


@pytest.mark.asyncio
async def test_soundcloud_match_target_success():
    target = SoundCloudMatchTarget()
    track = SourceTrack(position=1, artist="Daft Punk", title="Get Lucky", album="RAM", source_track_id="1")

    mock_entries = [
        {
            "url": "https://soundcloud.com/daft-punk/get-lucky",
            "title": "Get Lucky",
            "uploader": "Daft Punk",
            "duration": 248,
        },
        {
            "url": "https://soundcloud.com/someone/cover",
            "title": "Random Noise",
            "uploader": "Random User",
            "duration": 120,
        },
    ]

    with patch.object(target, "_search_soundcloud", new=AsyncMock(return_value=mock_entries)):
        result = await target.search("Daft Punk Get Lucky", track)
        assert result is not None
        assert result.found is True
        assert result.source == "soundcloud"
        assert result.url == "https://soundcloud.com/daft-punk/get-lucky"
        assert result.confidence >= 0.8


@pytest.mark.asyncio
async def test_soundcloud_match_target_no_results():
    target = SoundCloudMatchTarget()
    track = SourceTrack(position=1, artist="Unknown", title="Unknown", album=None, source_track_id="2")

    with patch.object(target, "_search_soundcloud", new=AsyncMock(return_value=[])):
        result = await target.search("Unknown Unknown", track)
        assert result is None


def test_youtube_key_rotation():
    YouTubeMatchTarget._exhausted_keys.clear()
    YouTubeMatchTarget._key_cycle = None

    mock_keys = ["key1", "key2", "key3"]
    with patch("playlist_bot.targets.youtube.get_settings") as mock_settings:
        mock_settings.return_value.get_youtube_api_keys.return_value = mock_keys
        target = YouTubeMatchTarget()

        k1 = target._get_next_key()
        assert k1 in mock_keys

        # Mark key exhausted
        target._mark_key_exhausted(k1)
        assert k1 in YouTubeMatchTarget._exhausted_keys

        k2 = target._get_next_key()
        assert k2 in mock_keys
        assert k2 != k1

        target._mark_key_exhausted(k2)
        k3 = target._get_next_key()
        assert k3 not in [k1, k2]

        target._mark_key_exhausted(k3)
        assert target._get_next_key() is None


@pytest.mark.asyncio
async def test_track_matcher_redis_cache_hit():
    mock_target = MagicMock(spec=MatchTarget)
    mock_target.target_name = "youtube"
    mock_target.search = AsyncMock()

    matcher = TrackMatcher(targets=[mock_target])
    track = SourceTrack(position=1, artist="The Weeknd", title="Blinding Lights", album=None, source_track_id="3")

    cached_result = MatchResult(
        found=True,
        confidence=0.98,
        url="https://youtube.com/watch?v=cached123",
        title="Blinding Lights",
        artist="The Weeknd",
        source="cache",
    )

    with patch.object(matcher, "_cache_get", new=AsyncMock(return_value=cached_result)):
        result = await matcher.match(track)
        assert result == cached_result
        mock_target.search.assert_not_called()


@pytest.mark.asyncio
async def test_track_matcher_redis_cache_miss_and_store():
    mock_target = MagicMock(spec=MatchTarget)
    mock_target.target_name = "youtube"
    candidate = MatchResult(
        found=True,
        confidence=0.95,
        url="https://youtube.com/watch?v=new123",
        title="Blinding Lights",
        artist="The Weeknd",
        source="youtube",
    )
    mock_target.search = AsyncMock(return_value=candidate)

    matcher = TrackMatcher(targets=[mock_target])
    track = SourceTrack(position=1, artist="The Weeknd", title="Blinding Lights", album=None, source_track_id="4")

    mock_cache_set = AsyncMock()
    with patch.object(matcher, "_cache_get", new=AsyncMock(return_value=None)), \
         patch.object(matcher, "_cache_set", new=mock_cache_set):
        result = await matcher.match(track)
        assert result.found is True
        assert result.url == "https://youtube.com/watch?v=new123"
        mock_cache_set.assert_called_once()
