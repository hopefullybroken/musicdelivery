import hashlib
import json

import redis.asyncio as aioredis

from playlist_bot.config import get_settings


class RedisCache:
    def __init__(self, redis_client: aioredis.Redis):
        self.redis = redis_client

    @classmethod
    async def create(cls) -> "RedisCache":
        settings = get_settings()
        # Short timeouts: the cache is optional, so an unreachable Redis must
        # fail fast instead of stalling every track lookup.
        client = aioredis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        return cls(client)

    async def get_match(self, artist: str, title: str) -> dict | None:
        key = self._match_key(artist, title)
        data = await self.redis.get(key)
        return json.loads(data) if data else None

    async def set_match(self, artist: str, title: str, result: dict, ttl: int = 86400) -> None:
        key = self._match_key(artist, title)
        await self.redis.setex(key, ttl, json.dumps(result))

    async def incr_rate_limit(self, service: str, window: str, limit: int) -> bool:
        """Returns True if under limit, False if exceeded."""
        key = f"ratelimit:{service}:{window}"
        count = await self.redis.incr(key)
        if count == 1:
            await self.redis.expire(key, 60 if window == "minute" else 86400)
        return count <= limit

    def _match_key(self, artist: str, title: str) -> str:
        raw = f"{artist.lower()}|{title.lower()}"
        return f"cache:match:{hashlib.sha256(raw.encode()).hexdigest()[:16]}"

    async def close(self) -> None:
        await self.redis.aclose()
