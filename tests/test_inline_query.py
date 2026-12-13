"""Unit tests for inline query and song search helpers."""
import pytest
from unittest.mock import AsyncMock, MagicMock
from playlist_bot.bot.handlers.inline_query import handle_inline_query
from playlist_bot.bot.handlers.song_search import _song_choices_keyboard


def test_song_choices_keyboard():
    items = [
        {"video_id": "v1", "title": "Song 1", "channel": "Artist 1"},
        {"video_id": "v2", "title": "Song 2", "channel": "Artist 2"},
    ]
    kb = _song_choices_keyboard(items)
    assert len(kb.inline_keyboard) == 2
    assert kb.inline_keyboard[0][0].callback_data == "dl_song:v1"
    assert "Artist 1" in kb.inline_keyboard[0][0].text


@pytest.mark.asyncio
async def test_handle_inline_query_empty():
    query_mock = AsyncMock()
    query_mock.query = ""
    await handle_inline_query(query_mock)
    query_mock.answer.assert_called_once_with(results=[], cache_time=1)
