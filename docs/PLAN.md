# FinScout: implementation plan (S0–S4)

_Approved 2026-12-02. Status updated 2026-12-10._

FinScout turns a ticker into a cited equity thesis through a LangGraph self-critique loop, served by FastAPI and orchestrated by n8n. It is a learning project: no trades, no personal advice, no real-time data. The requirements are in [PROJECT_BRIEF.md](../PROJECT_BRIEF.md).

Work goes one feature branch at a time, with a stop for review at the end of each.

## Status

| Step | State |
|---|---|
| `chore/untrack-venv` | Done, in `main` |
| S0: scaffold | Done, in `main` |
| S1: data tools + RAG | Done, in `main` |
| S2: reasoning loop | Done, in `main` |
| S3: serve + automate | `feat/s3-api` done, in `main`; `feat/s3-n8n` templates built, awaiting review; accounts and tunnel not set up |
| S4: stretch | Not started |

All three configured models answered `scripts/check_openai.py` on 2026-12-07.

## Decisions

- The API runs on the **local PC behind a tunnel**; n8n stays on Hostinger.
- **Async jobs:** `POST /research` returns 202 + `run_id`; n8n polls `GET /research/{run_id}`. This differs from the brief's synchronous call.
- Reports and digest are in **English**.
- `.venv` was untracked with a normal commit, so it remains in git history.
- Dependencies are managed with uv (`pyproject.toml` + `uv.lock`).

## Models

Standard-tier prices from OpenAI's pricing page, checked 2026-12-02.

| Model | $/1M input | $/1M output | Use |
|---|---|---|---|
| gpt-6-luna | 0.10 | 0.50 | planner, first draft (default) |
| gpt-5.6-luna | 0.20 | 1.20 | fallback, set through env |
| gpt-6.1-sol | 2.00 | 10.00 | critic, revisions |

Model names are configurable in `.env`.

## S0: scaffold (done)

- `app/config.py`: settings from env, including `MAX_REVISIONS=2` and `DATA_DIR`.
- `app/graph/`: full research state, stub `planner → finalize` graph with the disclaimer.
- `app/llm/models.py`: `get_model(role)` factory.
- `app/storage/db.py`: `runs` table. The API opens `AsyncSqliteSaver` in its lifespan.
- `app/api/`: `/health` and a synchronous stub `/research` (replaced in S3).
- `scripts/check_openai.py`, and tests for the graph, API and checkpointer.

Check it with:

```powershell
uv sync
uv run ruff check .
uv run pytest
uv run python scripts/check_openai.py      # needs OPENAI_API_KEY in .env
uv run python -m app.api                   # needs API_KEY in .env (since S3)
```

## S1: data tools + RAG

New dependencies: yfinance, httpx (runtime), beautifulsoup4, lxml, tenacity, chromadb, sentence-transformers.

- **`feat/s1-market-data`**: `MarketDataProvider` protocol + yfinance implementation, run in `asyncio.to_thread`. Pydantic snapshot; missing values stay null.
- **`feat/s1-edgar`**: ticker → CIK, submissions, latest 10-K/10-Q, XBRL company facts (the authoritative source for fundamentals), MD&A and Risk Factors extraction with whole-document fallback. Throttled below 10 req/s, backoff, SQLite cache keyed by accession number.
- **`feat/s1-rag`**: bge-small + Chroma, deterministic chunk IDs, filter by ticker and accession, source metadata on every passage.

**Done when:** one live ticker returns data, filings and cited passages, and a second run makes no filing downloads. Unit tests use saved fixtures.

### Addition: Item 1, Business (`feat/s1-business`)

Not in the original S1 plan, which extracted only MD&A and Risk Factors. Added so that the S2 analyst has filing text for what the company does.

- 10-K only (Item 1 of a 10-Q is the financial statements). The combined "Items 1 and 2. Business and Properties" heading is recognised.
- Same rules as the other sections: heading patterns, a 2,000-character minimum, and the whole document when the section cannot be located.
- `PARSER_VERSION` is 2, so cached filings are parsed again without a download, and the next run embeds the new passages.
- Passages are indexed and retrieved like any other section. The planner's "What products and services does the company sell?" question needed no change.

Checked offline on the cached 10-Ks (2026-12-04):

- Business extracted for AAPL, MSFT, KO, JPM and Berkshire. Intel does not use the standard headings and gets the whole document, as before.
- For AAPL, MSFT and KO, all four passages retrieved for that question came from Business. Retrieval was not checked for JPM, Berkshire or Intel.

ETFs and 20-F/40-F filers get a clear "unsupported" result. The MVP accepts only today's `as_of_date`, because yfinance key stats have no history.

## S2: reasoning loop

- **`feat/s2-analyst`**: real planner; structured thesis where each claim lists evidence IDs. Python precomputes all derived figures (growth, margins).
- **`feat/s2-critic-loop`**: a **deterministic number checker** (value, unit, period, rounding tolerance against the cited evidence) runs first, then the LLM critic checks coverage and overclaiming. The LLM cannot overrule a checker failure.

### As built: `feat/s2-analyst`

- **Graph:** `market_data → planner → fetch_filings → retrieve → analyst → finalize`. The planner moved after market data (the brief has it first), so it knows the company's sector and no model call is spent on an unsupported ticker.
- **Planner:** up to 6 questions, each with a target section (`business`, `mdna`, `risk_factors`), every section covered. Default questions stand in if the model fails.
- **Retrieval:** a question searches its section plus `full_document` text, and everything if that matches nothing. MD&A questions split their results between the 10-K and the 10-Q.
- **Figures** (`app/evidence`): growth, margins and their changes, free cash flow, 3-year revenue CAGR, balance-sheet ratios and price position, computed in Python with IDs and inputs. No change is computed from or into a loss, or across different XBRL tags or period lengths.
- **Thesis:** headline, business, trend, bull, bear, risks, valuation. Each claim lists evidence IDs. Figures are written as `{F3}` placeholders that Python fills in; for a change it also writes the direction word from the sign (`app/evidence/wording.py`), and a model-typed word that contradicts the sign rejects the claim.
- **Evidence check** (`app/verification/claims.py`): unknown or missing IDs, and typed numbers that are not written in the cited evidence. Failing claims are left out of the report and listed as issues.

For the critic branch:

- The number checker still has to verify **unit and period**: a number copied from a passage passes today even if the claim attaches it to the wrong thing.
- Nothing checks that a cited passage actually supports its sentence.
- Feed `draft_issues` to the first revision, and give revisions the flagship model.

Live runs on AAPL, INTC, MSFT and JPM (2026-12-07): all completed with no claim rejected. A run used about 11–12k input and 3–5k output tokens, about $0.003 on gpt-6-luna.

Routing:

- Pass → `finalize`.
- Fail → `analyst` with the feedback.
- Data gap → `fetch_filings` with the critic's specific request.
- Every loop increments the same `revision_count`.
- At the cap, finalize as `completed_with_warnings`, remove unverified numeric claims and list the open issues.

**Done when:** tests cover pass, one revision, data gap, cap reached, and a planted fake number being caught.

### As built: `feat/s2-critic-loop`

- **Graph:** `analyst → critic`, then `finalize`, `analyst` or `fetch_filings → retrieve → analyst`.
- **Number check** (`app/verification`): runs first inside the critic node. A typed number may be rounded to its written digits or rescaled, but not change unit, scale, sign or period. A bare table cell has a scale only if its passage states one. Placeholders are checked for the period the sentence gives them and for units typed around them. This replaces the exact-copy rule of `feat/s2-analyst`.
- **LLM critic** (flagship): `unsupported`, `overclaim` and `advice` per claim, coverage gaps, data requests (at most 3) and a confidence. The verdict is computed in Python from both results, so the model has no way to lift a rejection.
- **What costs a revision** (tuned for cost): a claim rejected by the number check, or found unsupported, overclaimed or advice. Coverage gaps and data requests alone do not; they are listed as open issues. This narrows the routing above.
- **Revisions** get the previous draft with every finding. They use the cheap model; `REVISION_ROLE` changes that. Only the critic is on the flagship.
- **Data gap:** searched only when a revision is happening anyway. The request becomes a retrieval query. New passages are appended, so cited IDs do not move. Only the latest 10-K and 10-Q can be searched.
- **At the cap:** claims the number check rejects and numeric claims the critic disputes are removed; other disputed claims stay, marked. Open issues are listed, with numbers in the model's comments blanked.
- **Change wording** (`fix/report-polish`): `{F3}` prints a change as a verb ("grew 18.0%") and `{F3:noun}` as a noun phrase ("growth of 18.0%"); the analyst picks. Nothing detects a verb form used where a noun was needed.
- **Status** (`fix/report-polish`): coverage gaps and evidence requests alone leave a report `completed`, still listed under Issues. `completed_with_warnings` means a claim was removed or disputed, data could not be had, or the critic or a revision call failed.
- **Failures:** if a revision call fails, the reviewed draft is published under the same rules. If the critic is unavailable, the number check still applies and the report says the rest was not checked.

Limits of the number check: it does not tell what a number is about (revenue presented as profit is left to the critic), reads no amounts written in words, and misses two periods swapped inside one clause.

Live runs on AAPL, INTC and JPM (2026-12-07), before and after the cost tuning (the statuses predate the rule above). Costs are worked out from the logged tokens at the prices above.

| Ticker | Revisions | Cost before | Revisions after | Cost after | Status after |
|---|---|---|---|---|---|
| AAPL | 2 | $0.17 | 0 | $0.03 | completed_with_warnings (open gaps) |
| INTC | 2 | $0.24 | 1 | $0.09 | completed_with_warnings (open gaps) |
| JPM | 1 | $0.10 | 0 | $0.03 | completed_with_warnings (open gaps) |

- Before tuning, no draft passed its first review, and every live finding from the critic was a coverage gap or data request.
- After it, INTC's one revision was for two unsupported claims, and the cheap model fixed both.
- The number check rejected nothing in the tuned runs. An earlier INTC rejection was a false one (a multi-year growth rate held to another figure's year), now fixed and replayed against INTC's figures.
- In a separate probe with planted errors, the critic flagged all four: a mislabelled figure, an unsupported sentence, an overclaim and advice. It was not repeated after the prompt change.

## S3: serve + automate

- **`feat/s3-api`**: async job endpoints, `X-API-Key`, ticker validation, run timeout, concurrency 1, same-day result reuse, interrupted runs marked failed on startup.
- **`feat/s3-n8n`**: exported workflow JSON without credentials.
  - Workflow A: weekdays 08:00 Europe/Sofia, watchlist digest, Telegram, Sheet run log.
  - Workflow B: on demand from Telegram.
  - Both poll for the result with a maximum number of attempts.
- **Tunnel:** Tailscale Funnel, for a stable HTTPS URL without owning a domain. Re-check its terms and setup at the start of S3. Uvicorn binds to 127.0.0.1.
- **PC offline:** n8n calls `/health` first and sends "FinScout offline" instead of failing silently.

**Done when:** both workflows deliver to Telegram, and the offline path is tested.

### As built: `feat/s3-api`

- **Endpoints:** `POST /research` → 202 with `run_id`, `status`, `reused` and a `Location` header; `GET /research/{run_id}` → status, then report, sources, errors and token usage. The README has the details n8n needs.
- **Auth:** `X-API-Key` on both. The service does not start without `API_KEY`. `/health` stays open.
- **No auto-docs** (`fix/disable-public-docs`): `/docs`, `/redoc` and `/openapi.json` are disabled, so the tunnel does not publish the API's description.
- **Jobs** (`app/api/jobs.py`): an in-memory queue with one worker, in one process. `RUN_TIMEOUT_S` (900) counts from the start of a run, not from its submission.
- **Reuse:** a run in progress is joined, and a finished report from the same day (the PC's date) is returned again, including `completed_with_warnings`. Failed runs are retried. `force: true` skips a finished report but still joins a run in progress.
- **Restart:** queued and running rows are marked `failed` before the worker starts.
- **Binding:** `python -m app.api` has 127.0.0.1 fixed in code; `API_PORT` is the only setting.
- **Tickers:** ASCII only; `BRK-B` becomes `BRK.B`.
- **Timeout limit:** model and EDGAR calls are cancelled, but work already in a thread (embedding, Yahoo) finishes in the background, and the next run may wait for the embedding to end.

Checked against a running server (2026-12-08) with an unknown ticker, so no model was called: it listened on 127.0.0.1 only, refused a request without the key, accepted one with it and reported the failed run. A successful live run through the API has not been made.

### As built: `feat/s3-n8n`

The code side only. No Telegram bot, Google Sheet or tunnel exists yet, so the "done when" above is not met.
Setup steps are in [n8n/README.md](../n8n/README.md).

- **API:** `GET /research/{run_id}` also returns `summary` (`headline`, `confidence`, `top_risk`, `filing_url`), taken only from claims the report keeps. A disputed one is marked.
- **Templates:** `n8n/workflows/*.json`, generated by `n8n/build.js` from the JavaScript in `n8n/lib`. Settings are placeholders in a Config node; credentials are referenced by name.
- **Polling:** all tickers are submitted, then checked together until each has a result or reaches `maxAttempts`.
- **Link:** the latest SEC filing, because the report endpoint needs the API key and cannot be opened from a chat.
- **Watchlist:** a setting in the Config node, not a sheet.
- **Access:** workflow B ignores every chat but the configured one.

Run in a local n8n 2.50.8 (2026-12-10) against the real API with offline fakes and a fake Telegram: the digest with one good and one unknown ticker, a request from Telegram, the offline message in both workflows, the attempt cap, a non-ticker message, and a stranger's chat (no reply). The triggers were replaced with a manual one and the Sheets node with a no-op, so the schedule, the incoming Telegram webhook and the Google Sheets append have not been run.

### Addition: full thesis on demand (`feat/on-demand-full-thesis`)

- **API:** `GET /research/{run_id}` also returns `thesis` (`headline`, and `sections` with a `title` and `claims`), from the claims the report keeps, without evidence IDs. A disputed claim is marked.
- **Issues:** `thesis.warnings` has one line per section and kind of problem, for claims removed or disputed only. Workflow B shows them under "Issues"; coverage gaps, evidence requests and other errors stay in the full report.
- **Workflow B** replies with all six sections and the filing link, split between sections into messages of at most 4096 characters. A run stored before this change has no `thesis` and gets the short reply.
- **Workflow A** is unchanged: a short block per ticker.

Run in the local n8n with offline fakes and a fake Telegram: a long thesis arrived as three messages in order, and the digest stayed one short message.

## S4: stretch

- **`feat/s4-hitl`**: `interrupt` before `finalize`, resume endpoint.
- **`feat/s4-fred`**: macro series as evidence.
- **`feat/s4-evals`**: golden questions, number-integrity rate, cost per run.
- **`feat/s4-docker`**: Compose with CPU-only torch; also the path off the local PC.

## Repo structure and module boundaries

The brief's layout, plus `app/config.py`, `app/evidence/` and `app/verification/` (S2) and `scripts/`.

| Module | Owns | Must not |
|---|---|---|
| `app/api` | HTTP, auth, job lifecycle | contain reasoning |
| `app/graph` | state, nodes, routing | call yfinance or EDGAR directly |
| `app/tools` | external data → Pydantic | call LLMs |
| `app/llm` | model factory, prompt files | know about HTTP |
| `app/evidence` | reported and derived figures | use network or LLMs |
| `app/verification` | pure claim and number checks | use network or LLMs |
| `app/storage` | runs, cache, checkpointer | know the graph's logic |
| `n8n` | schedule, delivery | hold LLM logic |

Checkpointed state holds references and compact data; raw filings stay in the cache.

## Risks

| Risk | Mitigation |
|---|---|
| yfinance breaks | Provider interface, fixtures; degraded report from EDGAR with a stated gap |
| EDGAR limits or layout changes | User-Agent, throttle, backoff, cache, section fallback |
| Invented numbers | Evidence IDs, deterministic checker, removal at the cap |
| Prompt injection in filings | Passages treated as data; no node has side-effecting tools |
| Cost | Luna by default, revision cap 2, token limits, usage stored per run |
| PC off or asleep | Health check + offline alert; Docker path in S4 |
| Public tunnel URL | API key, input validation, concurrency 1 |
| Project path has spaces and `—` | `DATA_DIR` can move SQLite and Chroma to a plain path; tested in S1 |

**Rough cost per report** (estimate, assuming 12k input + 3k output tokens per call; measured in S2):

- A `gpt-6.1-sol` call is about $0.054, a luna call under $0.003.
- First-pass success (one critic) is about **$0.06**.
- Worst case (three critic calls and two revisions) is about **$0.28**.
- Measured in S2: $0.03 for a report that passes first time, $0.09 with one revision.

## Git workflow

Never commit directly to `main`. Use conventional commit messages (`feat:`, `fix:`, `chore:`, `docs:`).

```powershell
git switch main; git pull --ff-only
git switch -c feat/<name>
# small commits, then:
uv run ruff check . ; uv run pytest
git push -u origin feat/<name>
# open a PR on github.com → review → squash merge, delete the remote branch
git switch main; git pull --ff-only
git branch -D feat/<name>              # only after confirming the PR merged
```

`-D` rather than the brief's `-d`: after a squash merge, git may not recognise the branch as merged.

Branch order: `s1-market-data` → `s1-edgar` → `s1-rag` → `s1-business` → `s2-analyst` → `s2-critic-loop` → `s3-api` → `s3-n8n` → `s4-*`.

## Future backlog — valuation context (post-plan)

Separate sprint after S0–S4, once the tool is usable. Builds on VERIFIED numbers (the S2 critic), so it comes after the plan. Ordered from most grounded to closest to "advice":

- **Tier 1 (factual, safe):** peer/sector comparison (P/E, growth, margins vs comparables); historical multiple range (where the current P/E sits vs the company's own 5-yr history, percentile).
- **Tier 2 (defensible, with care):** reverse-DCF (what growth the current price implies); DCF/fair value only with explicit assumptions + sensitivity, framed as a scenario, not a verdict number.
- **Tier 3 (careful, opinion):** rule-based "cheap/expensive" signal vs history and peers — a transparent, clearly-labelled rule, not a judgment.
- **Out of scope (deliberate):** no buy/sell/hold recommendation — if actionability is wanted, a factual scorecard; the decision stays with the human. (Holds while the project is educational/personal; selling or sharing moves it into regulated territory.)