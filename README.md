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

Status: S1 in progress. The graph is `planner -> market_data -> finalize`; the report is a stub until S2.
Market data comes from Yahoo Finance (unofficial), uses completed daily bars only, and covers company shares.
