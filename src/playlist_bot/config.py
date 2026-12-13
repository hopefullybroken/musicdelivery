from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"


def _split_list_setting(value) -> list[str]:
    """Read a list from .env: ``a,b,c``, ``[a, b]``, ``["a", "b"]`` or empty."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        items = [str(item) for item in value]
    else:
        text = str(value).strip()
        if text.startswith("[") and text.endswith("]"):
            text = text[1:-1]
        items = text.split(",")
    cleaned = (item.strip().strip("'\"").strip() for item in items)
    return [item for item in cleaned if item]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_ENV_PATH, ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: str
    # Channel users must join before importing playlists. Leave empty to
    # disable the subscription gate.
    channel_id: str = ""
    # Comma-separated in .env (ADMIN_IDS=111,222). NoDecode keeps
    # pydantic-settings from parsing it as JSON before our validator runs.
    admin_ids: Annotated[list[int], NoDecode] = Field(default_factory=list)

    # When True, messages sent while the bot was offline are discarded on
    # start. Keep False so users who wrote during a restart still get answers.
    drop_pending_updates: bool = False

    database_url: str = "sqlite+aiosqlite:///./data/playlist_bot.db"
    redis_url: str = "redis://localhost:6379/0"
    use_inline_worker: bool = True

    match_batch_commit_every: int = 20

    spotify_client_id: str = ""
    spotify_client_secret: str = ""
    spotify_refresh_token: str = ""

    # Yandex Music blocks anonymous API access from outside Russia/CIS
    # (HTTP 451). Either an OAuth token of a Yandex account or an HTTP(S)/SOCKS
    # proxy in a supported region makes playlists and albums load again.
    yandex_music_token: str = ""
    yandex_proxy_url: str = ""

    # Optional client_id of your own SoundCloud app. When empty the bot reads
    # the public web client_id from soundcloud.com and refreshes it on expiry.
    soundcloud_client_id: str = ""

    # Single key (backwards-compat) — used when youtube_api_keys is empty
    youtube_api_key: str = ""
    # Multiple keys for rotation — set YOUTUBE_API_KEYS=key1,key2,key3
    youtube_api_keys: Annotated[list[str], NoDecode] = Field(default_factory=list)

    youtube_cookies_file: str = ""  # Path to Netscape cookies.txt for yt-dlp (fixes age-restriction)
    youtube_cookies: str = ""       # Raw Netscape cookie content from YOUTUBE_COOKIES env var (for Railway/Docker)

    progress_update_interval: int = 5
    match_confidence_threshold: float = 0.60
    max_playlist_tracks: int = 3000
    # Upper bound for reading a playlist from Spotify/Yandex/SoundCloud.
    playlist_fetch_timeout: float = 90.0
    search_delay_seconds: float = 1.0  # Delay between per-track YouTube searches (avoids 429)

    # Global queue guard: reject new playlists when this many are already active
    max_global_queue: int = 200

    log_level: str = "INFO"

    @field_validator("admin_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: str | int | list[int]) -> list[int]:
        return [int(item) for item in _split_list_setting(value)]

    @field_validator("youtube_api_keys", mode="before")
    @classmethod
    def parse_youtube_api_keys(cls, value) -> list[str]:
        return _split_list_setting(value)

    @field_validator("database_url", mode="before")
    @classmethod
    def parse_database_url(cls, value: str) -> str:
        if not value or not isinstance(value, str):
            return value
        if value.startswith("postgres://"):
            return "postgresql+asyncpg://" + value[len("postgres://"):]
        if value.startswith("postgresql://") and not value.startswith("postgresql+"):
            return "postgresql+asyncpg://" + value[len("postgresql://"):]
        return value

    @field_validator("use_inline_worker", "drop_pending_updates", mode="before")
    @classmethod
    def parse_bool(cls, value) -> bool:
        if isinstance(value, bool):
            return value
        return str(value).lower() in ("1", "true", "yes", "on")

    def get_youtube_api_keys(self) -> list[str]:
        """Return the combined list of all configured YouTube API keys."""
        keys = list(self.youtube_api_keys)
        if self.youtube_api_key and self.youtube_api_key not in keys:
            keys.insert(0, self.youtube_api_key)
        return keys


@lru_cache
def get_settings() -> Settings:
    return Settings()
