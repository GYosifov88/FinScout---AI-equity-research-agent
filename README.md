# FinScout

AI equity research agent (LangGraph + LangChain + FastAPI, orchestrated by n8n).
Educational project, **not financial advice**. See [PROJECT_BRIEF.md](PROJECT_BRIEF.md).

## Quick start (Windows / PowerShell)

    uv sync
    Copy-Item .env.example .env        # then fill in OPENAI_API_KEY
    uv run pytest
    uv run python scripts/check_openai.py
    uv run uvicorn app.api.main:app --port 8000

Then: `GET http://localhost:8000/health`, `POST http://localhost:8000/research {"ticker":"AAPL"}`.

Check live market data for one ticker:

    uv run python scripts/fetch_market.py AAPL

Check SEC filings and fundamentals (set `EDGAR_USER_AGENT` in `.env` first):

    uv run python scripts/fetch_filings.py AAPL     # run twice: the second makes 0 SEC requests

Status: S1 in progress. The graph is `planner -> market_data -> fetch_filings -> finalize`; the report is a
stub until S2. RAG over the filing text is next.

## Data sources

- **Market data:** Yahoo Finance (unofficial), completed daily bars only, company shares.
- **Filings:** SEC EDGAR, latest 10-K plus a newer 10-Q if there is one. 20-F/40-F filers are unsupported.
  Risk Factors and MD&A are extracted by their "Item" headings; filers that do not use them
  (or incorporate a section by page reference) also get the whole document.
- **Fundamentals:** SEC XBRL company facts, as reported. Each value carries its period, tag and accession.
- **Cache:** `DATA_DIR/cache.sqlite`. Filing documents are kept for good; SEC's index and facts JSON for
  12 hours, so a new filing can take that long to appear. Delete the file to force a refresh.
