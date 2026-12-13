from abc import ABC, abstractmethod

from playlist_bot.logging_setup import get_logger
from playlist_bot.matching.normalizer import build_search_query, strip_noise
from playlist_bot.providers.base import MatchResult, SourceTrack

logger = get_logger(__name__)

# Cache TTL: 7 days — popular tracks rarely change their best YouTube/SoundCloud match
_CACHE_TTL_SECONDS = 604_800


class MatchTarget(ABC):
    target_name: str

    @abstractmethod
    async def search(self, query: str, source_track: SourceTrack) -> MatchResult | None:
        """Search for a matching track. Returns best candidate or None."""


class TrackMatcher:
    def __init__(
        self,
        targets: list[MatchTarget],
        confidence_threshold: float = 0.60,
        fast_exit_threshold: float = 0.92,
    ):
        self.targets = targets
        self.confidence_threshold = confidence_threshold
        # Only stop searching early when a result is this confident — avoids
        # accepting a barely-passing first match when a later query would do better
        self.fast_exit_threshold = fast_exit_threshold

    async def match(self, track: SourceTrack) -> MatchResult:
        # --- Redis cache check ---
        cached = await self._cache_get(track.artist, track.title)
        if cached is not None:
            logger.debug(
                "matcher_cache_hit",
                artist=track.artist,
                title=track.title,
                confidence=round(cached.confidence, 3),
            )
            return cached

        primary_query = build_search_query(track.artist, track.title)
        full_artist_query = f"{track.artist} {strip_noise(track.title)}"
        title_query = strip_noise(track.title)

        queries = [primary_query]
        if full_artist_query != primary_query:
            queries.append(full_artist_query)
        if title_query not in queries:
            queries.append(title_query)

        # Collect ALL results across all queries/targets, then pick the best one.
        # Fast-exit only when confidence is very high (fast_exit_threshold) to
        # avoid committing to a barely-passing match too early.
        all_results: list[MatchResult] = []

        for query in queries:
            for target in self.targets:
                try:
                    candidate = await target.search(query, track)
                except Exception as exc:
                    logger.debug(
                        "matcher_target_error",
                        target=target.target_name,
                        query=query,
                        error=str(exc),
                    )
                    continue
                if candidate is None:
                    continue
                all_results.append(candidate)
                # Fast exit only for very high-confidence hits
                if candidate.confidence >= self.fast_exit_threshold:
                    logger.debug(
                        "matcher_fast_exit",
                        target=target.target_name,
                        query=query,
                        confidence=round(candidate.confidence, 3),
                    )
                    break
            else:
                continue
            break  # propagate the inner break

        best = max(all_results, key=lambda r: r.confidence) if all_results else None

        if best:
            logger.debug(
                "matcher_best_result",
                title=track.title,
                artist=track.artist,
                confidence=round(best.confidence, 3),
                source=best.source,
                found=best.confidence >= self.confidence_threshold,
            )

        if best and best.confidence >= self.confidence_threshold:
            result = MatchResult(
                found=True,
                confidence=best.confidence,
                url=best.url,
                title=best.title,
                artist=best.artist,
                source=best.source,
            )
        else:
            result = MatchResult(
                found=False,
                confidence=best.confidence if best else 0.0,
                url=best.url if best else None,
                title=best.title if best else None,
                artist=best.artist if best else None,
                source=best.source if best else "none",
            )

        # --- Persist to Redis cache (only when a real match was attempted) ---
        await self._cache_set(track.artist, track.title, result)

        return result

    # ------------------------------------------------------------------
    # Helpers: Redis cache (fail-safe — errors never break matching)
    # ------------------------------------------------------------------

    async def _cache_get(self, artist: str, title: str) -> MatchResult | None:
        try:
            from playlist_bot.cache.redis import RedisCache
            cache = await RedisCache.create()
            data = await cache.get_match(artist, title)
            await cache.close()
            if data:
                return MatchResult(
                    found=data["found"],
                    confidence=data["confidence"],
                    url=data.get("url"),
                    title=data.get("title"),
                    artist=data.get("artist"),
                    source=data.get("source", "cache"),
                )
        except Exception as exc:
            logger.debug("matcher_cache_get_error", error=str(exc))
        return None

    async def _cache_set(self, artist: str, title: str, result: MatchResult) -> None:
        try:
            from playlist_bot.cache.redis import RedisCache
            cache = await RedisCache.create()
            await cache.set_match(
                artist,
                title,
                {
                    "found": result.found,
                    "confidence": result.confidence,
                    "url": result.url,
                    "title": result.title,
                    "artist": result.artist,
                    "source": result.source,
                },
                ttl=_CACHE_TTL_SECONDS,
            )
            await cache.close()
        except Exception as exc:
            logger.debug("matcher_cache_set_error", error=str(exc))
