"""Polite HTTP access to SEC: declared User-Agent, throttling and backoff."""

import asyncio
import time
from collections.abc import Awaitable, Callable

import httpx
from tenacity import AsyncRetrying, RetryCallState, retry_if_exception_type, stop_after_attempt

from app.tools.filings import FilingsError, FilingsNotFound

MIN_INTERVAL_S = 0.125  # 8 requests/s; SEC allows 10
MAX_ATTEMPTS = 4
MAX_WAIT_S = 30.0
PLACEHOLDER_AGENT = "your@email.com"


class _Retryable(Exception):
    def __init__(self, reason: str, retry_after: float | None = None):
        super().__init__(reason)
        self.retry_after = retry_after


class RateLimiter:
    """Spaces request starts. Share one instance for everything that talks to SEC."""

    def __init__(
        self,
        min_interval_s: float = MIN_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._min_interval_s = min_interval_s
        self._clock, self._sleep = clock, sleep
        self._lock = asyncio.Lock()
        self._next_start = 0.0

    async def wait(self) -> None:
        async with self._lock:
            delay = self._next_start - self._clock()
            if delay > 0:
                await self._sleep(delay)
            self._next_start = self._clock() + self._min_interval_s


def _wait(state: RetryCallState) -> float:
    error = state.outcome.exception() if state.outcome else None
    backoff = 2.0 ** (state.attempt_number - 1)
    retry_after = getattr(error, "retry_after", None) or 0.0
    return min(max(backoff, retry_after), MAX_WAIT_S)


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return float(response.headers["Retry-After"])
    except (KeyError, ValueError):
        return None


class EdgarClient:
    def __init__(
        self,
        user_agent: str,
        limiter: RateLimiter,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._user_agent = user_agent.strip()
        self._limiter = limiter
        self._transport = transport
        self._sleep = sleep
        self.request_count = 0

    async def get(self, url: str) -> bytes:
        if not self._user_agent or PLACEHOLDER_AGENT in self._user_agent:
            raise FilingsError("set EDGAR_USER_AGENT (name and email) in .env; SEC requires it")
        retrying = AsyncRetrying(
            retry=retry_if_exception_type(_Retryable),
            stop=stop_after_attempt(MAX_ATTEMPTS),
            wait=_wait,
            sleep=self._sleep,
            reraise=True,
        )
        try:
            return await retrying(self._get_once, url)
        except _Retryable as e:
            raise FilingsError(f"SEC request failed after {MAX_ATTEMPTS} attempts: {e}") from e

    async def _get_once(self, url: str) -> bytes:
        await self._limiter.wait()
        self.request_count += 1
        try:
            async with httpx.AsyncClient(
                headers={"User-Agent": self._user_agent},
                timeout=60.0,
                transport=self._transport,
            ) as client:
                response = await client.get(url)
        except httpx.TransportError as e:
            raise _Retryable(f"{type(e).__name__} for {url}") from e

        status = response.status_code
        if status == 429 or status >= 500:
            raise _Retryable(f"HTTP {status} for {url}", _retry_after(response))
        if status == 404:
            raise FilingsNotFound(f"SEC has no resource at {url}")
        if status == 403:
            # SEC blocks for minutes at a time, so retrying now would only prolong it.
            raise FilingsError("SEC refused the request (403): check EDGAR_USER_AGENT or wait")
        if status != 200:
            raise FilingsError(f"SEC returned HTTP {status} for {url}")
        return response.content
