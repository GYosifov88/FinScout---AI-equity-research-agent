"""Offline SEC: serves the fixtures through an httpx mock transport."""

import datetime as dt
from pathlib import Path

import httpx

from app.storage.cache import SourceCache
from app.tools.edgar import FACTS_URL, SUBMISSIONS_URL, TICKERS_URL, EdgarProvider
from app.tools.edgar_client import RateLimiter
from tests.edgar_fixtures import fixture_bytes

NOW = dt.datetime(2026, 12, 4, 9, 0, tzinfo=dt.UTC)
CIK = 320193
USER_AGENT = "FinScout tests test@example.org"


async def no_sleep(seconds: float) -> None:
    pass


class FakeSec:
    """Serves the fixtures. `overrides` maps a URL fragment to a status code or a body."""

    def __init__(self, overrides: dict[str, int | bytes] | None = None):
        self.overrides = overrides or {}
        self.requests: list[httpx.Request] = []

    @property
    def urls(self) -> list[str]:
        return [str(r.url) for r in self.requests]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = str(request.url)
        for fragment, result in self.overrides.items():
            if fragment in url:
                if isinstance(result, int):
                    return httpx.Response(result)
                return httpx.Response(200, content=result)
        if url == TICKERS_URL:
            return httpx.Response(200, content=fixture_bytes("company_tickers.json"))
        if url == SUBMISSIONS_URL.format(cik=CIK):
            return httpx.Response(200, content=fixture_bytes("submissions_AAPL.json"))
        if url == FACTS_URL.format(cik=CIK):
            return httpx.Response(200, content=fixture_bytes("companyfacts_AAPL.json"))
        if "/Archives/" in url:
            # The 10-K period ends in September; the other documents are quarterly.
            name = "filing_10k.htm" if url.endswith("20260926.htm") else "filing_10q.htm"
            return httpx.Response(200, content=fixture_bytes(name))
        return httpx.Response(404)


def edgar_provider(cache_dir: Path, sec: FakeSec | None = None, **kwargs) -> EdgarProvider:
    kwargs.setdefault("now", lambda: NOW)
    return EdgarProvider(
        user_agent=USER_AGENT,
        cache=SourceCache(cache_dir / "cache.sqlite"),
        transport=httpx.MockTransport(sec or FakeSec()),
        limiter=RateLimiter(min_interval_s=0),
        sleep=no_sleep,
        **kwargs,
    )
