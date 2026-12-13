"""Spotify provider using oEmbed endpoint (no authentication required)."""
import json
import re
from typing import Any

import httpx

from playlist_bot.logging_setup import get_logger
from playlist_bot.providers.base import PlaylistInfo, SourceTrack
from playlist_bot.providers.registry import SPOTIFY_PATTERNS, DetectedLink, PlaylistProvider
from playlist_bot.providers.spotify.errors import SpotifyAccessError, SpotifyNotFoundError

logger = get_logger(__name__)

OEMBED_URL = "https://open.spotify.com/oembed"


class SpotifyOEmbedProvider(PlaylistProvider):
    """Spotify provider using oEmbed endpoint (limited functionality)."""
    
    service_name = "spotify"
    
    @classmethod
    def detect_url(cls, url: str) -> DetectedLink | None:
        for pattern in SPOTIFY_PATTERNS:
            match = pattern.search(url.strip())
            if match:
                return DetectedLink(service=cls.service_name, playlist_id=match.group("id"), url=url)
        return None
    
    async def fetch_playlist(self, playlist_id: str) -> PlaylistInfo:
        """Fetch basic playlist info using oEmbed."""
        url = f"https://open.spotify.com/playlist/{playlist_id}"
        
        logger.info(f"Fetching Spotify playlist via oEmbed: {url}")
        
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.get(
                    OEMBED_URL,
                    params={"url": url},
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
                )
                
                if response.status_code == 404:
                    raise SpotifyNotFoundError(f"Playlist not found: {playlist_id}")
                
                if response.status_code != 200:
                    raise SpotifyAccessError(f"oEmbed request failed: {response.status_code}")
                
                data = response.json()
                
                # Extract basic info from oEmbed
                title = data.get("title", "Unknown Playlist")
                author = data.get("author_name", "Unknown")
                
                # oEmbed doesn't provide track list, so we need to inform user
                logger.warning("oEmbed provides limited info - track list not available")
                
                # Return minimal playlist info with no tracks
                return PlaylistInfo(
                    playlist_id=playlist_id,
                    title=title,
                    author=author,
                    track_count=0,
                    tracks=[]
                )
                
        except httpx.HTTPError as e:
            logger.error(f"oEmbed request failed: {e}")
            raise SpotifyAccessError(f"Failed to fetch playlist via oEmbed: {e}")
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse oEmbed response: {e}")
            raise SpotifyAccessError(f"Invalid oEmbed response: {e}")
