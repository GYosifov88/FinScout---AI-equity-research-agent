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

Status: S0 scaffold. `/research` is a stub (planner -> finalize) until S2.
