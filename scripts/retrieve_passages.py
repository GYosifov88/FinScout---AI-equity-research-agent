"""Live check: index a ticker's filings and print the passages retrieved for some questions.

uv run python scripts/retrieve_passages.py AAPL ["your own question" ...]

The first run downloads the embedding model (about 130 MB) and embeds the filings.
Run it twice: the second should report 0 SEC requests and 0 new passages.
"""

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.api.main import make_filings_provider, make_retriever
from app.api.schemas import ResearchRequest
from app.config import get_settings
from app.graph.planner import DEFAULT_PLAN
from app.tools.filings import FilingsError
from app.tools.retrieval import Query, RetrievalError


async def run(ticker: str, queries: list[Query]) -> int:
    filings, retriever = make_filings_provider(), make_retriever()
    try:
        bundle = await filings.get_filings(ticker)
        for filing in bundle.filings:
            document = await filings.get_document(filing.accession)
            started = time.monotonic()
            added = await retriever.index(ticker, document)
            seconds = time.monotonic() - started
            print(f"{filing.form} {filing.report_date}: {added} new passages in {seconds:.1f}s")
        passages = await retriever.search(
            ticker,
            [f.accession for f in bundle.filings],
            queries,
            get_settings().retrieval_top_k,
        )
    except (FilingsError, RetrievalError) as e:
        print(f"{type(e).__name__}: {e}")
        return 1

    for query in queries:
        print(f"\n## {query.text} (target: {query.section or 'any section'})")
        for p in (p for p in passages if query.text in p.questions):
            print(f"  [{p.score:.2f}] {p.form} {p.report_date}, {p.section_title}")
            print(f"         {' '.join(p.text.split())[:220]}")
    print(f"\n{len(passages)} passages; SEC requests this run: {filings.request_count}")
    return 0


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    sys.stdout.reconfigure(encoding="utf-8")
    ticker = ResearchRequest(ticker=sys.argv[1]).ticker
    queries = [Query(text=q) for q in sys.argv[2:]] or DEFAULT_PLAN
    return asyncio.run(run(ticker, queries))


if __name__ == "__main__":
    sys.exit(main())
