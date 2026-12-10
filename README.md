# FinScout

An AI equity research agent. Give it a US stock ticker and it plans the research, reads the company's SEC
filings and market data, writes a cited thesis, then reviews and revises its own work before you see it.

> **Educational, not financial advice.** FinScout is a learning project. It does not trade, give personal
> advice or recommend buying, selling or holding anything.

**You get:**

- A thesis with six sections: what the company does, recent trend, bull case, bear case, key risks and
  valuation in context.
- Evidence for every claim, with numbers checked in code against that evidence.
- An HTTP API, plus n8n workflows for a weekday Telegram digest and on-demand requests.

Built with LangGraph, LangChain, FastAPI, Chroma and n8n.

## Contents

[Architecture](#architecture) · [Data sources](#data-sources) · [Quickstart](#quickstart) · [API](#api) ·
[Telegram and n8n](#telegram-and-n8n) · [Cost](#cost) · [Limitations](#limitations) ·
[Repository structure](#repository-structure) · [License](#license)

## Architecture

n8n handles scheduling and delivery and holds no LLM logic. All the reasoning is inside the service, behind
one HTTP API.

```mermaid
flowchart LR
  tg[Telegram] <--> n8n[n8n<br/>schedule and delivery]
  n8n --> sheet[(Google Sheets<br/>run log)]
  n8n <-->|HTTPS tunnel<br/>X-API-Key| api[FastAPI<br/>job queue]
  api <--> graph[LangGraph agent]
  graph --> yf[(Yahoo Finance)]
  graph --> edgar[(SEC EDGAR)]
  graph <--> chroma[(Chroma<br/>local embeddings)]
  graph <--> openai[(OpenAI)]
  api <--> db[(SQLite)]
```

The service runs on your own machine and listens on `127.0.0.1` only. A tunnel such as Tailscale Funnel gives
n8n an HTTPS address for it.

### The agent

```mermaid
flowchart LR
  start([ticker]) --> market_data --> planner --> fetch_filings --> retrieve --> analyst --> critic
  critic -->|needs a rewrite| analyst
  critic -->|needs more evidence| fetch_filings
  critic -->|passes, or revision limit| finalize --> done([report])
```

| Step | What it does |
|---|---|
| `market_data` | Prices, key stats and valuation multiples. An unsupported ticker stops here, before any model call |
| `planner` | Writes the research questions |
| `fetch_filings` | Latest 10-K and any newer 10-Q, plus reported financials |
| `retrieve` | Finds the filing passages that answer each question |
| `analyst` | Writes the thesis, citing evidence for each claim |
| `critic` | Checks the numbers in code, then has a second model check support, overclaiming and advice |
| `finalize` | Removes what failed and assembles the report with its sources |

A rejected claim sends the draft back for a rewrite, at most `MAX_REVISIONS` times (default 2). Missing topics
alone do not; they are listed in the report.

### How numbers stay honest

- Growth, margins, free cash flow and ratios are computed in Python, never by the model.
- The model refers to a figure by ID, and Python writes the value into the report.
- A deterministic check compares each number with its cited evidence: value (rounding is allowed), unit,
  scale, sign and period.
- A second model checks that the evidence supports each sentence. It cannot overrule the number check.
- After the last revision, claims that still fail the number check, and disputed claims containing numbers,
  are removed. Other disputed claims stay and are marked.

## Data sources

| Source | Used for | Notes |
|---|---|---|
| Yahoo Finance, through `yfinance` | Prices, key stats, valuation multiples | No key. Unofficial, so it can break. Completed daily bars only |
| SEC EDGAR filings | Business, risk factors and MD&A text from the latest 10-K and any newer 10-Q | No key, but SEC requires a User-Agent with your name and email |
| SEC XBRL company facts | Reported financials | Each value keeps its period, tag and filing number |

- Filing sections are found by their "Item" headings. When a filer does not use them, the whole document is
  searched.
- Passages are embedded on your machine with `bge-small-en-v1.5` and stored in Chroma. Embedding sends nothing
  to an outside service. The passages retrieved for a report are sent to OpenAI with the prompt.
- Filings are cached for good, SEC's indexes for 12 hours, so a new filing can take that long to appear. To
  force a refresh, delete `cache.sqlite` in the data folder.

## Quickstart

You need Python 3.12, [uv](https://docs.astral.sh/uv/) and an OpenAI API key. Node.js is needed only to work on
the n8n workflows.

**1. Install**

```bash
uv sync
cp .env.example .env          # PowerShell: Copy-Item .env.example .env
```

**2. Configure** `.env`. Three values are required:

| Variable | Value |
|---|---|
| `OPENAI_API_KEY` | Your OpenAI key |
| `EDGAR_USER_AGENT` | Your name and email, for example `Jane Doe jane@example.com` |
| `API_KEY` | A long random secret that clients must send. Generate one with `uv run python -c "import secrets; print(secrets.token_urlsafe(32))"` |

Common optional settings (all are listed in [.env.example](.env.example)):

| Variable | Default | Meaning |
|---|---|---|
| `MODEL_CHEAP` | `gpt-6-luna` | Planner, analyst and, by default, revisions |
| `MODEL_FLAGSHIP` | `gpt-6.1-sol` | Critic |
| `REVISION_ROLE` | `cheap` | Which model rewrites a rejected draft: `cheap`, `fallback` or `flagship` |
| `MAX_REVISIONS` | `2` | Rewrite limit |
| `RUN_TIMEOUT_S` | `900` | A run is failed after this many seconds of running |
| `API_PORT` | `8000` | Local port |
| `DATA_DIR` | `data` | Where the databases and cache are kept |

**3. Run**

```bash
uv run python scripts/check_openai.py    # confirms the key and model names work
uv run python -m app.api                 # serves http://127.0.0.1:8000
```

The first run downloads the embedding model (about 130 MB). Embedding a company's filings for the first time
takes seconds for most companies and about two minutes for a very large filer; later runs reuse the result.

To try the agent without the server (this calls OpenAI):

```bash
uv run python scripts/research.py AAPL
```

## API

A research run takes a while, so it is a job: **submit it, then poll for the result.**

| Endpoint | Key | Returns |
|---|---|---|
| `GET /health` | no | `200 {"status": "ok"}` |
| `POST /research` | yes | `202` with the run's ID |
| `GET /research/{run_id}` | yes | `200` with the run's status and, once finished, its result |

Send the key in the `X-API-Key` header. The base URL is `http://127.0.0.1:8000` locally, or your tunnel's
HTTPS address. There are no interactive docs: `/docs`, `/redoc` and `/openapi.json` are turned off so the
tunnel does not publish them.

### Submit: `POST /research`

```bash
curl -X POST http://127.0.0.1:8000/research \
  -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"ticker": "AAPL"}'
```

| Field | Type | |
|---|---|---|
| `ticker` | string, required | 1–5 letters, optionally a class suffix (`BRK.B` or `BRK-B`). Case does not matter |
| `force` | boolean, default `false` | Make a new report even if today's already exists |

Response `202`, with a `Location: /research/{run_id}` header:

```json
{
  "run_id": "b5605c6a94e848408ed186615bd4a1df",
  "ticker": "AAPL",
  "status": "queued",
  "reused": false
}
```

Submitting is safe to repeat. If a run for the ticker is already queued or running, or finished today, you get
that run back with `"reused": true` and pay nothing more. Failed runs are not reused. `force` skips a finished
report but still joins a run in progress.

### Poll: `GET /research/{run_id}`

Ask every 10–30 seconds until `status` is final.

| `status` | Final | Meaning |
|---|---|---|
| `queued` | no | Waiting; one run executes at a time |
| `running` | no | In progress |
| `completed` | yes | Report ready. It may still note topics it did not cover |
| `completed_with_warnings` | yes | Report ready, but a claim was removed or disputed, some data was unavailable, or part of the review did not happen |
| `failed` | yes | No usable report. The reason is in `errors` |

A finished run (values are illustrative and lists are shortened):

```json
{
  "run_id": "b5605c6a94e848408ed186615bd4a1df",
  "ticker": "AAPL",
  "status": "completed_with_warnings",
  "as_of_date": "2026-12-10",
  "created_at": "2026-12-10 06:00:01",
  "started_at": "2026-12-10 06:00:01",
  "finished_at": "2026-12-10 06:02:14",
  "summary": {
    "headline": "Revenue grew, led by services.",
    "confidence": 0.8,
    "top_risk": "The company depends on a small number of suppliers.",
    "filing_url": "https://www.sec.gov/Archives/edgar/data/..."
  },
  "thesis": {
    "headline": "Revenue grew, led by services.",
    "sections": [
      { "title": "What the company does", "claims": ["It designs and sells consumer devices."] },
      { "title": "Recent trend", "claims": ["Services revenue rose in the latest fiscal year."] },
      { "title": "Bull case", "claims": ["Services carry higher margins than devices."] },
      { "title": "Bear case", "claims": [] },
      { "title": "Key risks", "claims": ["The company depends on a small number of suppliers."] },
      { "title": "Valuation in context", "claims": ["The shares trade above their price a year ago. (disputed)"] }
    ],
    "warnings": [
      "Bear case: 1 claim removed (failed the evidence check)",
      "Valuation in context: 1 claim disputed (overclaim)"
    ]
  },
  "report": "# AAPL: Apple Inc.\n\n_As of 2026-12-10_\n\n...",
  "sources": ["https://finance.yahoo.com/quote/AAPL", "https://www.sec.gov/Archives/edgar/data/..."],
  "errors": ["removed a bear claim that failed the evidence check: ..."],
  "usage": [{ "node": "planner", "model": "gpt-6-luna", "input_tokens": 900, "output_tokens": 300 }]
}
```

| Field | Content |
|---|---|
| `thesis` | The reviewed thesis as plain text, for showing in your own UI. `null` until the run completes, and for failed runs |
| `thesis.headline` | One sentence, or `null` if none passed the checks |
| `thesis.sections` | Always the six sections above, in that order. `claims` is empty when nothing in a section held up. A claim the reviewer disputed ends in ` (disputed)` |
| `thesis.warnings` | One line per section and kind of problem, for claims removed or disputed. Can be empty even when `status` is `completed_with_warnings` |
| `summary` | The short form: `headline`, `top_risk`, the latest `filing_url`, and the reviewer's `confidence` from 0 to 1. Any of them can be `null`; so is the whole object when `thesis` is |
| `report` | The full report in Markdown, with evidence IDs, an evidence appendix, sources, issues and the disclaimer. A failed run has `null` or a short note |
| `sources` | URLs of the data used |
| `errors` | Every problem and gap, in words |
| `usage` | Tokens per model call |
| `as_of_date` | The date of the report, by the server's clock |
| `created_at`, `started_at`, `finished_at` | UTC; the last two are `null` until reached |

Reports created before a field was added return `null` for it.

If you display a report, show the disclaimer with it: `thesis` and `summary` do not include it.

### Errors

| Code | When |
|---|---|
| `401` | Missing or wrong `X-API-Key` |
| `404` | Unknown `run_id` |
| `422` | Malformed request or ticker |

A well-formed ticker that does not exist or is not supported is accepted, then ends as `failed`.

### Python example

```python
import os
import time

import httpx

with httpx.Client(
    base_url="http://127.0.0.1:8000",
    headers={"X-API-Key": os.environ["API_KEY"]},
    timeout=30,
) as client:
    accepted = client.post("/research", json={"ticker": "AAPL"})
    accepted.raise_for_status()
    run_id = accepted.json()["run_id"]

    for _ in range(120):  # give up after about 30 minutes
        response = client.get(f"/research/{run_id}")
        response.raise_for_status()
        run = response.json()
        if run["status"] not in ("queued", "running"):
            break
        time.sleep(15)
    else:
        raise TimeoutError(f"run {run_id} has not finished")

if run["thesis"]:
    print(run["thesis"]["headline"])
    for section in run["thesis"]["sections"]:
        print(f"\n{section['title']}")
        for claim in section["claims"]:
            print(f"- {claim}")
    print("\nEducational, not financial advice.")
else:
    print("No report:", run["errors"])
```

### Integration notes

- Call the API from a server, not from browser code: the key grants the right to spend your OpenAI credit, and
  no CORS headers are sent.
- There is one key, no user accounts and no rate limit. It is built for a single user.
- Runs execute one at a time, in order. The queue is in memory: if the service restarts, unfinished runs are
  marked `failed`.
- Run it as a single process. If you start uvicorn yourself:
  `uv run uvicorn app.api.main:app --host 127.0.0.1 --workers 1`.

## Telegram and n8n

Two workflow templates are included:

- **Weekday digest:** at 08:00 Europe/Sofia, a short summary of each ticker on your watchlist, sent to
  Telegram and logged to a Google Sheet.
- **On demand:** send your bot a ticker and get the full thesis back.

Both tell you when the service is offline. Setup is in [n8n/README.md](n8n/README.md).

## Cost

The data sources and embeddings are free. You pay OpenAI per new report:

| Report | Approximate cost |
|---|---|
| Passes review the first time | $0.03 |
| Needs one revision | $0.09 |
| Needs two revisions (estimate) | up to about $0.28 |

The first two were measured in December 2026 with the default models; most of it is the critic, which uses the
flagship model. Your costs depend on current [OpenAI pricing](https://openai.com/api/pricing/) and the size of
the filings. Asking again for the same ticker on the same day is free.

## Limitations

- **Not advice.** Output can be wrong or incomplete. Check it against the linked filings.
- **US filers only.** Companies that file 10-K and 10-Q. ETFs and foreign filers (20-F, 40-F) are not supported.
- **Today only.** End-of-day data; no real-time prices and no reports for past dates.
- **The number check has blind spots.** It does not tell what a number is about (revenue presented as profit is
  left to the second model), does not read amounts written in words, and can miss two periods swapped within a
  clause.
- **Latest filings only.** Only the most recent 10-K and 10-Q are searched; no news or earnings calls.
- **Yahoo Finance is unofficial** and may change or fail without notice.
- **Local, single user.** Your computer has to be on, and one report is produced at a time.
- **English only.**

## Repository structure

```text
app/
  api/            HTTP endpoints, API key, job queue
  graph/          the LangGraph agent: state, nodes, routing, report
  tools/          Yahoo Finance, SEC EDGAR, filing parsing, retrieval
  llm/            model setup, output schemas, prompts (prompts/*.md)
  evidence/       reported and derived figures
  verification/   claim and number checks
  storage/        SQLite: runs and cache
  config.py       settings from the environment
n8n/
  workflows/      the two importable workflows (generated)
  lib/            JavaScript used inside them
  build.js        generates the workflows
  test/           JavaScript tests
scripts/          command-line checks for each stage
tests/            pytest suite, runs offline
docs/PLAN.md      implementation plan and design decisions
PROJECT_BRIEF.md  the original brief (in Bulgarian)
```

## Development

```bash
uv run ruff check .
uv run pytest                  # no network or API key needed; also runs the n8n tests if Node is installed
node n8n/build.js              # after changing n8n/lib or n8n/build.js
```

Scripts for checking one stage at a time against live data:

| Command | Checks |
|---|---|
| `uv run python scripts/fetch_market.py AAPL` | Market data |
| `uv run python scripts/fetch_filings.py AAPL` | SEC filings and financials; a second run makes no SEC requests |
| `uv run python scripts/retrieve_passages.py AAPL` | Passage retrieval; a second run embeds nothing |
| `uv run python scripts/research.py AAPL` | The whole agent (calls OpenAI) |

## License

[MIT](LICENSE) © 2026 Georgi Yosifov. The license covers this code, not the data it retrieves, which remains
subject to its providers' terms.
