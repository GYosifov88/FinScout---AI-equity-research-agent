"""Live check: fetch a ticker's filings and fundamentals from SEC EDGAR.

uv run python scripts/fetch_filings.py AAPL

Run it twice: the second run should report 0 SEC requests.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.schemas import ResearchRequest
from app.config import get_settings
from app.storage.cache import SourceCache
from app.tools.edgar import EdgarProvider
from app.tools.filings import FilingsError


async def run(ticker: str) -> int:
    settings = get_settings()
    provider = EdgarProvider(
        user_agent=settings.edgar_user_agent,
        cache=SourceCache(settings.cache_db_path),
        timeout_s=settings.edgar_timeout_s,
    )
    try:
        bundle = await provider.get_filings(ticker)
    except FilingsError as e:
        print(f"{type(e).__name__}: {e}")
        return 1

    print(f"{bundle.ticker}: {bundle.company_name} (CIK {bundle.cik})")
    for filing in bundle.filings:
        print(f"\n{filing.form} for {filing.report_date}, filed {filing.filing_date}")
        print(f"  {filing.url}")
        for section in filing.sections:
            print(f"  {section.name:14} {section.chars:>10,} chars  {section.title}")
    if bundle.facts:
        print("\nLatest reported values (XBRL):")
        for name, metric in bundle.facts.metrics.items():
            periods = metric.annual or metric.instant or metric.quarterly or metric.year_to_date
            latest = periods[-1]
            period = f"{latest.start} to {latest.end}" if latest.start else f"at {latest.end}"
            print(f"  {name:26} {latest.value:>20,.2f} {metric.unit:11} {period}")
    for warning in bundle.warnings:
        print(f"WARNING: {warning}")
    print(f"\nSEC requests this run: {provider.request_count}")
    return 0


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    sys.stdout.reconfigure(encoding="utf-8")
    return asyncio.run(run(ResearchRequest(ticker=sys.argv[1]).ticker))


if __name__ == "__main__":
    sys.exit(main())
