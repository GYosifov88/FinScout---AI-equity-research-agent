"""Live check: print the market snapshot for a ticker.

uv run python scripts/fetch_market.py AAPL
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.schemas import ResearchRequest
from app.config import get_settings
from app.tools.market import MarketDataError
from app.tools.yfinance_provider import YFinanceProvider


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    ticker = ResearchRequest(ticker=sys.argv[1]).ticker
    provider = YFinanceProvider(timeout_s=get_settings().market_timeout_s)
    try:
        snapshot = asyncio.run(provider.get_snapshot(ticker))
    except MarketDataError as e:
        print(f"{type(e).__name__}: {e}")
        return 1
    print(snapshot.model_dump_json(indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
