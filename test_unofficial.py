"""Test Spotify unofficial API provider."""
import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv
from playlist_bot.providers.spotify.unofficial import SpotifyUnofficialProvider

pytestmark = pytest.mark.integration

load_dotenv(ROOT / ".env")

async def test_unofficial():
    print("Testing Spotify unofficial API provider...")
    
    provider = SpotifyUnofficialProvider()
    
    # Test with a known public playlist
    test_playlist_id = "37i9dQZF1DXcBWIGoYBM5M"  # Today's Top Hits
    print(f"Testing with playlist: {test_playlist_id}")
    
    try:
        playlist = await provider.fetch_playlist(test_playlist_id)
        print(f"Success! Playlist: {playlist.title}")
        print(f"Author: {playlist.author}")
        print(f"Tracks: {playlist.track_count}")
        
        if playlist.track_count > 0:
            print("\nFirst few tracks:")
            for track in playlist.tracks[:5]:
                print(f"  {track.position}. {track.title} - {track.artist}")
        else:
            print("No tracks found")
            
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    asyncio.run(test_unofficial())
