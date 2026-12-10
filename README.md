# FinScout

AI equity research agent (LangGraph + LangChain + FastAPI, orchestrated by n8n).
Educational project, **not financial advice**. See [PROJECT_BRIEF.md](PROJECT_BRIEF.md).

## Quick start (Windows / PowerShell)

    uv sync
    Copy-Item .env.example .env        # then fill in OPENAI_API_KEY, EDGAR_USER_AGENT and API_KEY
    uv run pytest
    uv run python scripts/check_openai.py
    uv run python -m app.api           # http://127.0.0.1:8000

## API

A research run takes a while, so it is a job: submit it, then poll.

    $headers = @{ "X-API-Key" = "<API_KEY from .env>" }
    $run = Invoke-RestMethod -Method Post http://127.0.0.1:8000/research -Headers $headers `
        -ContentType application/json -Body '{"ticker":"AAPL"}'
    Invoke-RestMethod "http://127.0.0.1:8000/research/$($run.run_id)" -Headers $headers

| Request | Answer |
|---|---|
| `GET /health` | 200, no key needed |
| `POST /research` `{"ticker":"AAPL"}`, optionally `"force":true` | 202 with `run_id`, `status` and `reused` |
| `GET /research/{run_id}` | 200 with `status`, and `report`, `summary`, `thesis`, `sources`, `errors`, `usage` when finished; 404 if unknown |

- `summary` has the `headline`, `confidence`, `top_risk` and latest `filing_url`, for the n8n digest.
- `thesis` has the `headline` and every section's claims, without the evidence appendix, for the Telegram reply.
- `status` is `queued` or `running` while you wait, then `completed`, `completed_with_warnings` or `failed`.
- A missing or wrong key is 401; a malformed ticker is 422.
- FastAPI's `/docs`, `/redoc` and `/openapi.json` are turned off, because the tunnel would make them public.
- One run executes at a time; the rest wait in the order they arrived. A run is failed after `RUN_TIMEOUT_S`
  (900 s) of running.
- Asking for a ticker again returns the run already queued or running, or today's finished report
  (`reused: true`), at no extra cost. A failed run is not reused.
- `"force": true` skips today's finished report and queues a new run. A run already queued or running is still
  joined (`reused: true`). A retry sent after the forced run has finished starts another, billed run.
- If the service stops, runs still queued or running are marked `failed` at the next start.
- It listens on 127.0.0.1 only and runs as a single process. If you start uvicorn yourself, keep both:
  `uv run uvicorn app.api.main:app --host 127.0.0.1 --workers 1`.

The weekday digest and the Telegram bot are n8n workflows: see [n8n/README.md](n8n/README.md).

Check live market data for one ticker:

    uv run python scripts/fetch_market.py AAPL

Check SEC filings and fundamentals (set `EDGAR_USER_AGENT` in `.env` first):

    uv run python scripts/fetch_filings.py AAPL     # run twice: the second makes 0 SEC requests

Check retrieval over the filing text (add your own questions after the ticker if you like):

    uv run python scripts/retrieve_passages.py AAPL # run twice: the second embeds nothing

Run the whole agent for one ticker (needs `OPENAI_API_KEY`; about $0.03, or $0.09 with a revision, mostly the
flagship critic):

    uv run python scripts/research.py AAPL

Status: S2 and S3 built; the n8n workflows are not yet connected to real accounts. The graph is `market_data -> planner -> fetch_filings -> retrieve -> analyst -> critic ->
finalize`. A claim that fails the number check, or is unsupported, overclaimed or advice, sends the draft back
to `analyst` (through `fetch_filings` if the critic also wants more evidence), at most `MAX_REVISIONS` (2)
times. Coverage gaps alone are listed in the report instead.

## How numbers stay honest

- Every derived figure (growth, margins, free cash flow, ratios) is computed in Python.
- The model refers to a figure by ID and Python writes the value into the report.
- Every claim lists its evidence. A deterministic check compares each number with it: value (rounding is
  allowed), unit, scale, sign and the period the sentence names.
- A second model then checks that the evidence supports each sentence, and looks for overclaiming, advice and
  gaps. It cannot overrule the number check.
- After the last revision, claims that still fail the number check, and disputed claims containing numbers,
  are removed. The report lists what is still open.

## Data sources

- **Market data:** Yahoo Finance (unofficial), completed daily bars only, company shares.
- **Filings:** SEC EDGAR, latest 10-K plus a newer 10-Q if there is one. 20-F/40-F filers are unsupported.
  Business (10-K only), Risk Factors and MD&A are extracted by their "Item" headings; filers that do not use them
  (or incorporate a section by page reference) also get the whole document.
- **Fundamentals:** SEC XBRL company facts, as reported. Each value carries its period, tag and accession.
- **Cache:** `DATA_DIR/cache.sqlite`. Filing documents are kept for good; SEC's index and facts JSON for
  12 hours, so a new filing can take that long to appear. Delete the file to force a refresh.
- **Retrieval:** filing sections are split into passages, embedded locally with `bge-small-en-v1.5` and stored
  in Chroma under `DATA_DIR/chroma`. Each passage carries its filing, section and URL. The model (about
  130 MB) is downloaded from Hugging Face on first use; no filing text leaves the machine.
- **First run per filing is slow** on CPU: seconds for most companies, about two minutes for a very large
  filer such as JPM. Later runs reuse the embeddings.
