"""HTTP helpers shared by the playlist providers."""
import asyncio

import httpx

from playlist_bot.logging_setup import get_logger

logger = get_logger(__name__)

TRANSIENT_STATUSES = frozenset({429, 500, 502, 503, 504})
DEFAULT_RETRY_DELAYS: tuple[float, ...] = (1.0, 3.0)

BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


async def request_with_retries(
    client: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    retry_delays: tuple[float, ...] = DEFAULT_RETRY_DELAYS,
    **kwargs,
) -> httpx.Response:
    """Send a request, retrying timeouts, network errors, 429 and 5xx.

    The last response is returned even when its status is still transient; the
    last network error is re-raised. Callers turn both into user messages.
    """
    attempts = len(retry_delays) + 1
    for attempt in range(attempts):
        last_attempt = attempt == attempts - 1
        try:
            response = await client.request(method, url, **kwargs)
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            logger.warning(
                "provider_request_failed",
                url=url,
                attempt=attempt + 1,
                error=f"{type(exc).__name__}: {exc}",
            )
            if last_attempt:
                raise
        else:
            if response.status_code not in TRANSIENT_STATUSES or last_attempt:
                return response
            logger.warning(
                "provider_request_retrying",
                url=url,
                attempt=attempt + 1,
                http_status=response.status_code,
            )
        await asyncio.sleep(retry_delays[attempt])
    raise AssertionError("unreachable")
