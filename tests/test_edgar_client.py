import httpx
import pytest

from app.tools.edgar_client import EdgarClient, RateLimiter
from app.tools.filings import FilingsError, FilingsNotFound

USER_AGENT = "FinScout tests test@example.org"
URL = "https://data.sec.gov/x"


def client(*responses, user_agent=USER_AGENT):
    """A client that answers with `responses` in order; also returns what it saw and slept."""
    queue, seen, sleeps = list(responses), [], []

    def handler(request):
        seen.append(request)
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def sleep(seconds):
        sleeps.append(seconds)

    c = EdgarClient(user_agent, RateLimiter(0), httpx.MockTransport(handler), sleep)
    return c, seen, sleeps


async def test_sends_declared_user_agent():
    c, seen, _ = client(httpx.Response(200, content=b"ok"))
    assert await c.get(URL) == b"ok"
    assert seen[0].headers["User-Agent"] == USER_AGENT


@pytest.mark.parametrize("agent", ["", "Your Name your@email.com"])
async def test_missing_user_agent_sends_nothing(agent):
    c, seen, _ = client(user_agent=agent)
    with pytest.raises(FilingsError, match="EDGAR_USER_AGENT"):
        await c.get(URL)
    assert seen == []


async def test_retries_with_backoff_and_honours_retry_after():
    c, _, sleeps = client(
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.ConnectError("down"),
        httpx.Response(200, content=b"ok"),
    )
    assert await c.get(URL) == b"ok"
    assert sleeps == [7, 2]
    assert c.request_count == 3


async def test_gives_up_after_four_attempts():
    c, seen, sleeps = client(*[httpx.Response(503)] * 4)
    with pytest.raises(FilingsError, match="after 4 attempts"):
        await c.get(URL)
    assert len(seen) == 4
    assert sleeps == [1, 2, 4]


@pytest.mark.parametrize(
    "status, error", [(404, FilingsNotFound), (403, FilingsError), (301, FilingsError)]
)
async def test_other_statuses_are_not_retried(status, error):
    c, seen, _ = client(httpx.Response(status))
    with pytest.raises(error):
        await c.get(URL)
    assert len(seen) == 1


async def test_rate_limiter_spaces_request_starts():
    now, starts = [100.0], []

    async def sleep(seconds):
        now[0] += seconds

    limiter = RateLimiter(0.125, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        await limiter.wait()
        starts.append(now[0])
    assert starts == [100.0, 100.125, 100.25]
