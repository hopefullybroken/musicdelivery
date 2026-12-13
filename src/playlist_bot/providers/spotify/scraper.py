"""Web scraping Spotify provider using fake user agent."""
import re
import time
from typing import Any

import httpx
from bs4 import BeautifulSoup
from fake_useragent import UserAgent

from playlist_bot.logging_setup import get_logger
from playlist_bot.providers.base import PlaylistInfo, SourceTrack
from playlist_bot.providers.registry import SPOTIFY_PATTERNS, DetectedLink, PlaylistProvider
from playlist_bot.providers.spotify.errors import SpotifyAccessError, SpotifyNotFoundError

logger = get_logger(__name__)

BASE_URL = "https://open.spotify.com"


class SpotifyScraperProvider(PlaylistProvider):
    """Spotify provider using web scraping instead of official API."""
    
    service_name = "spotify"
    
    def __init__(self) -> None:
        self._ua = UserAgent()
        self._session: httpx.AsyncClient | None = None
    
    @classmethod
    def detect_url(cls, url: str) -> DetectedLink | None:
        for pattern in SPOTIFY_PATTERNS:
            match = pattern.search(url.strip())
            if match:
                return DetectedLink(service=cls.service_name, playlist_id=match.group("id"), url=url)
        return None
    
    async def _get_session(self) -> httpx.AsyncClient:
        if self._session is None:
            headers = {
                "User-Agent": self._ua.random,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.5",
                "Accept-Encoding": "gzip, deflate, br",
                "Connection": "keep-alive",
                "Upgrade-Insecure-Requests": "1",
            }
            self._session = httpx.AsyncClient(
                headers=headers,
                timeout=30,
                follow_redirects=True
            )
        return self._session
    
    async def _get_page(self, url: str) -> str:
        """Fetch a page with fake user agent and retry logic."""
        session = await self._get_session()
        
        # Rotate user agent occasionally
        session.headers["User-Agent"] = self._ua.random
        
        for attempt in range(3):
            try:
                response = await session.get(url)
                if response.status_code == 200:
                    return response.text
                elif response.status_code == 404:
                    raise SpotifyNotFoundError(f"Playlist not found: {url}")
                elif response.status_code == 429:
                    wait_time = 2 ** attempt
                    logger.warning(f"Rate limited, waiting {wait_time}s")
                    time.sleep(wait_time)
                else:
                    logger.warning(f"Unexpected status {response.status_code}, attempt {attempt + 1}")
                    time.sleep(1)
            except Exception as e:
                logger.warning(f"Request failed (attempt {attempt + 1}): {e}")
                if attempt < 2:
                    time.sleep(2)
        
        raise SpotifyAccessError(f"Failed to fetch Spotify page after multiple attempts: {url}")
    
    def _extract_from_json(self, html: str) -> dict[str, Any]:
        """Extract JSON data from Spotify's embedded script tags."""
        # Spotify embeds data in <script> tags with id="__NEXT_DATA__" or similar
        soup = BeautifulSoup(html, 'html.parser')
        
        # Try different possible script tags
        for script_id in ['__NEXT_DATA__', '__STATE__']:
            script = soup.find('script', {'id': script_id})
            if script:
                try:
                    import json
                    return json.loads(script.string)
                except (json.JSONDecodeError, AttributeError):
                    continue
        
        # Fallback: try to find JSON in any script tag
        for script in soup.find_all('script'):
            if script.string and 'Spotify' in script.string:
                try:
                    import json
                    # Try to extract JSON-like structures
                    matches = re.findall(r'\{[^{}]*"[^"]*"[^{}]*\}', script.string)
                    if matches:
                        return {"raw": matches[0]}
                except:
                    continue
        
        return {}
    
    async def fetch_playlist(self, playlist_id: str) -> PlaylistInfo:
        """Fetch playlist data by scraping the web page."""
        url = f"{BASE_URL}/playlist/{playlist_id}"
        
        logger.info(f"Scraping Spotify playlist: {url}")
        html = await self._get_page(url)
        
        # Try to extract from embedded JSON first
        json_data = self._extract_from_json(html)
        
        if json_data:
            return self._parse_from_json(json_data, playlist_id)
        else:
            return self._parse_from_html(html, playlist_id)
    
    def _parse_from_json(self, json_data: dict[str, Any], playlist_id: str) -> PlaylistInfo:
        """Parse playlist from extracted JSON data."""
        # This is a simplified version - actual JSON structure may vary
        # You may need to inspect the actual JSON structure from Spotify
        
        try:
            # Try to navigate the JSON structure (this is speculative)
            if 'props' in json_data:
                props = json_data['props']
                if 'pageProps' in props:
                    page_props = props['pageProps']
                    if 'data' in page_props:
                        data = page_props['data']
                        # Extract playlist info from data structure
                        title = data.get('name', 'Unknown Playlist')
                        author = data.get('owner', {}).get('display_name', 'Unknown')
                        
                        tracks = []
                        track_items = data.get('tracks', {}).get('items', [])
                        for idx, item in enumerate(track_items, 1):
                            track = item.get('track', {})
                            if track:
                                artists = track.get('artists', [])
                                artist_name = ', '.join(a.get('name', '') for a in artists)
                                
                                tracks.append(SourceTrack(
                                    position=idx,
                                    title=track.get('name', 'Unknown'),
                                    artist=artist_name or 'Unknown Artist',
                                    album=track.get('album', {}).get('name'),
                                    source_track_id=track.get('id', str(idx))
                                ))
                        
                        return PlaylistInfo(
                            playlist_id=playlist_id,
                            title=title,
                            author=author,
                            track_count=len(tracks),
                            tracks=tracks
                        )
        except Exception as e:
            logger.warning(f"Failed to parse JSON data: {e}")
        
        # Fallback to HTML parsing
        raise SpotifyAccessError("Could not extract playlist data from JSON")
    
    def _parse_from_html(self, html: str, playlist_id: str) -> PlaylistInfo:
        """Parse playlist by scraping HTML directly."""
        soup = BeautifulSoup(html, 'html.parser')
        
        # Extract playlist title
        title = "Unknown Playlist"
        title_selectors = [
            'h1[data-testid="playlist-title"]',
            'h1',
            'meta[property="og:title"]',
        ]
        for selector in title_selectors:
            element = soup.select_one(selector)
            if element:
                if element.name == 'meta':
                    title = element.get('content', title)
                else:
                    title = element.get_text(strip=True) or title
                break
        
        # Extract author
        author = "Unknown"
        author_selectors = [
            'span[data-testid="playlist-owner"]',
            'a[data-testid="user-link"]',
            'meta[property="og:description"]',
        ]
        for selector in author_selectors:
            element = soup.select_one(selector)
            if element:
                if element.name == 'meta':
                    content = element.get('content', '')
                    # Extract author from description like "Playlist by X"
                    if 'by' in content.lower():
                        author = content.split('by')[-1].strip()
                else:
                    author = element.get_text(strip=True) or author
                break
        
        # Extract tracks - this is the tricky part as Spotify uses dynamic rendering
        tracks = []
        track_elements = soup.select('[data-testid="playlist-track-list"] tr')
        
        if not track_elements:
            # If tracks are loaded dynamically, we might need a different approach
            logger.warning("No track elements found - playlist may be dynamically loaded")
            # Try to find any track-like elements
            track_elements = soup.select('div[class*="track"]')
        
        for idx, element in enumerate(track_elements, 1):
            try:
                # Try to extract track info from the element
                track_name_elem = element.select_one('[data-testid="track-title"]') or element.select_one('span[class*="title"]')
                artist_elem = element.select_one('[data-testid="track-artist"]') or element.select_one('span[class*="artist"]')
                
                if track_name_elem:
                    track_name = track_name_elem.get_text(strip=True)
                    artist_name = artist_elem.get_text(strip=True) if artist_elem else "Unknown Artist"
                    
                    tracks.append(SourceTrack(
                        position=idx,
                        title=track_name,
                        artist=artist_name,
                        album=None,
                        source_track_id=str(idx)
                    ))
            except Exception as e:
                logger.debug(f"Failed to parse track {idx}: {e}")
                continue
        
        if not tracks:
            raise SpotifyAccessError("Could not extract tracks from playlist - it may require JavaScript rendering")
        
        return PlaylistInfo(
            playlist_id=playlist_id,
            title=title,
            author=author,
            track_count=len(tracks),
            tracks=tracks
        )
    
    async def __aenter__(self):
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if self._session:
            await self._session.aclose()
