"""Spotify provider using Selenium for JavaScript rendering."""
import asyncio
import re
import time
from typing import Any

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from selenium.common.exceptions import TimeoutException, NoSuchElementException

from playlist_bot.logging_setup import get_logger
from playlist_bot.providers.base import PlaylistInfo, SourceTrack
from playlist_bot.providers.registry import SPOTIFY_PATTERNS, DetectedLink, PlaylistProvider
from playlist_bot.providers.spotify.errors import SpotifyAccessError, SpotifyNotFoundError

logger = get_logger(__name__)

BASE_URL = "https://open.spotify.com"


class SpotifySeleniumProvider(PlaylistProvider):
    """Spotify provider using Selenium for JavaScript rendering."""
    
    service_name = "spotify"
    
    def __init__(self) -> None:
        self._driver: webdriver.Chrome | None = None
    
    @classmethod
    def detect_url(cls, url: str) -> DetectedLink | None:
        for pattern in SPOTIFY_PATTERNS:
            match = pattern.search(url.strip())
            if match:
                return DetectedLink(service=cls.service_name, playlist_id=match.group("id"), url=url)
        return None
    
    def _get_driver(self) -> webdriver.Chrome:
        """Create and configure Chrome driver."""
        if self._driver is None:
            chrome_options = Options()
            chrome_options.add_argument("--headless")  # Run in background
            chrome_options.add_argument("--no-sandbox")
            chrome_options.add_argument("--disable-dev-shm-usage")
            chrome_options.add_argument("--disable-gpu")
            chrome_options.add_argument("--window-size=1920,1080")
            chrome_options.add_argument("--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
            
            # Disable some logging
            chrome_options.add_experimental_option('excludeSwitches', ['enable-logging'])
            chrome_options.add_experimental_option('useAutomationExtension', False)
            
            self._driver = webdriver.Chrome(options=chrome_options)
            self._driver.set_page_load_timeout(30)
        
        return self._driver
    
    async def fetch_playlist(self, playlist_id: str) -> PlaylistInfo:
        """Fetch playlist data using Selenium for JavaScript rendering."""
        url = f"{BASE_URL}/playlist/{playlist_id}"
        
        logger.info(f"Fetching Spotify playlist with Selenium: {url}")
        
        try:
            # Run Selenium in a thread pool to avoid blocking async
            loop = asyncio.get_event_loop()
            playlist_info = await loop.run_in_executor(None, self._fetch_with_selenium, url, playlist_id)
            return playlist_info
        except Exception as e:
            logger.error(f"Selenium scraping failed: {e}")
            raise SpotifyAccessError(f"Failed to fetch playlist: {e}")
    
    def _fetch_with_selenium(self, url: str, playlist_id: str) -> PlaylistInfo:
        """Synchronous method to fetch playlist using Selenium."""
        driver = self._get_driver()
        
        try:
            # Navigate to the playlist
            driver.get(url)
            
            # Wait for page to load
            time.sleep(3)  # Initial wait for page load
            
            # Wait for playlist title to be present
            try:
                WebDriverWait(driver, 10).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, 'h1[data-testid="playlist-title"]'))
                )
            except TimeoutException:
                logger.warning("Playlist title not found, trying alternative selectors")
            
            # Extract playlist title
            title = "Unknown Playlist"
            title_selectors = [
                'h1[data-testid="playlist-title"]',
                'h1',
            ]
            for selector in title_selectors:
                try:
                    element = driver.find_element(By.CSS_SELECTOR, selector)
                    title = element.text.strip()
                    if title:
                        break
                except NoSuchElementException:
                    continue
            
            # Extract author
            author = "Unknown"
            author_selectors = [
                'span[data-testid="playlist-owner"]',
                'a[data-testid="user-link"]',
            ]
            for selector in author_selectors:
                try:
                    element = driver.find_element(By.CSS_SELECTOR, selector)
                    author = element.text.strip()
                    if author:
                        break
                except NoSuchElementException:
                    continue
            
            # Extract tracks
            tracks = []
            
            # Wait for track list to load
            try:
                WebDriverWait(driver, 15).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, '[data-testid="playlist-track-list"]'))
                )
            except TimeoutException:
                logger.warning("Track list not found, trying to scroll and wait")
                # Try scrolling to trigger lazy loading
                driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                time.sleep(2)
            
            # Find all track rows
            try:
                track_rows = driver.find_elements(By.CSS_SELECTOR, '[data-testid="playlist-track-list"] tr')
                
                if not track_rows:
                    # Alternative: try to find track elements with different selector
                    track_rows = driver.find_elements(By.CSS_SELECTOR, 'div[class*="track"]')
                
                logger.info(f"Found {len(track_rows)} track elements")
                
                for idx, row in enumerate(track_rows, 1):
                    try:
                        # Extract track name
                        track_name = "Unknown"
                        track_name_selectors = [
                            '[data-testid="track-title"]',
                            'span[class*="title"]',
                            'div[class*="title"]',
                        ]
                        for selector in track_name_selectors:
                            try:
                                element = row.find_element(By.CSS_SELECTOR, selector)
                                track_name = element.text.strip()
                                if track_name:
                                    break
                            except NoSuchElementException:
                                continue
                        
                        # Extract artist name
                        artist_name = "Unknown Artist"
                        artist_selectors = [
                            '[data-testid="track-artist"]',
                            'span[class*="artist"]',
                            'a[class*="artist"]',
                        ]
                        for selector in artist_selectors:
                            try:
                                element = row.find_element(By.CSS_SELECTOR, selector)
                                artist_name = element.text.strip()
                                if artist_name:
                                    break
                            except NoSuchElementException:
                                continue
                        
                        if track_name and track_name != "Unknown":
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
                
                # If we still don't have tracks, try scrolling more
                if len(tracks) < 10:
                    logger.info("Few tracks found, trying to scroll more")
                    for _ in range(3):
                        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
                        time.sleep(2)
                        
                        # Try to find additional tracks
                        new_rows = driver.find_elements(By.CSS_SELECTOR, '[data-testid="playlist-track-list"] tr')
                        if len(new_rows) > len(track_rows):
                            track_rows = new_rows
                            # Re-parse tracks (simplified)
                            break
                
            except Exception as e:
                logger.error(f"Error extracting tracks: {e}")
            
            if not tracks:
                raise SpotifyAccessError("Could not extract tracks from playlist - may need different selectors")
            
            logger.info(f"Successfully extracted {len(tracks)} tracks")
            
            return PlaylistInfo(
                playlist_id=playlist_id,
                title=title,
                author=author,
                track_count=len(tracks),
                tracks=tracks
            )
            
        except Exception as e:
            logger.error(f"Selenium error: {e}")
            raise
        finally:
            # Don't close driver here, keep it for reuse
            pass
    
    def close(self):
        """Close the Selenium driver."""
        if self._driver:
            self._driver.quit()
            self._driver = None
    
    async def __aenter__(self):
        return self
    
    async def __aexit__(self, exc_type, exc_val, exc_tb):
        loop = asyncio.get_event_loop()
        await loop.run_in_executor(None, self.close)
