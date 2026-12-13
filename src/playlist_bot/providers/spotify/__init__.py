"""Spotify playlist provider."""

from playlist_bot.providers.spotify.provider import SpotifyProvider
from playlist_bot.providers.spotify.scraper import SpotifyScraperProvider

__all__ = ["SpotifyProvider", "SpotifyScraperProvider"]
