from dataclasses import dataclass
from playlist_bot.processing.progress import build_export_messages


@dataclass
class MockTrack:
    position: int
    artist: str
    title: str
    match_status: str
    match_url: str | None = None


def test_build_export_messages_single_chunk():
    tracks = [
        MockTrack(position=1, artist="The Weeknd", title="Blinding Lights", match_status="found", match_url="https://youtube.com/watch?v=123"),
        MockTrack(position=2, artist="Dua Lipa", title="Levitating", match_status="not_found", match_url=None),
    ]
    messages = build_export_messages("Test Playlist", tracks)
    assert len(messages) == 1
    assert "📄 <b>Список треков — Test Playlist</b>" in messages[0]
    assert "1.</b> ✅ <b>The Weeknd</b> — Blinding Lights" in messages[0]
    assert "YouTube" in messages[0]
    assert "2.</b> ⚠️ <b>Dua Lipa</b> — Levitating" in messages[0]


def test_build_export_messages_chunking():
    tracks = [
        MockTrack(position=i, artist=f"Artist {i}", title=f"Track Title {i}", match_status="found", match_url=f"https://youtube.com/watch?v={i}")
        for i in range(1, 100)
    ]
    messages = build_export_messages("Long Playlist", tracks, max_chars=500)
    assert len(messages) > 1
    assert "Список треков — Long Playlist" in messages[0]
    assert "(продолжение)" in messages[1]
