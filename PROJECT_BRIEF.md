# FinScout — AI equity research agent

_Project brief · as of 2026-12-02_

Учебен проект: AI агент който по подаден тикер сам планира проучване, тегли безплатни данни (yfinance, SEC EDGAR), пише инвестиционна теза, после критикува и преработва собствения си извод, и се оркестрира през n8n — за да упражняваш LangGraph, LangChain и n8n автоматизации върху реален, но безопасен обхват (без изпълнение на сделки, без съвети).

## Какво строим и защо

Проблемът: ровенето във filings (10-K/10-Q), новини и финансови данни за една компания отнема часове; инструментите или струват пари, или връщат сурови данни без теза.

FinScout автоматизира тази част — подаваш тикер и получаваш структурирана, цитирана инвестиционна теза (bull/bear, рискове, валуация в контекст), която ти решаваш дали да ползваш.

Учебна цел — да минеш end-to-end през реален агентен pattern, а не toy chain:

- **LangGraph** — stateful граф с цикъл и self-correction, не линеен pipeline
- **LangChain** — LLM извиквания, tool wrappers, structured output парсене
- **n8n** — оркестрация, разписания, доставка (Telegram/email/Sheet)
- **Automations** — от cron до webhook, end-to-end

Защо е добър проект: реален проблем, безопасен обхват (не търгува, не съветва), безплатни данни, и разделена архитектура каквато се търси в реални проекти.

## Обхват на MVP

**В обхвата:**

- Single-ticker deep research по заявка (API + Telegram команда)
- Автоматичен дневен дайджест за watchlist през n8n
- Self-critique цикъл с до 2 преработки
- Цитирани източници във всеки отчет

**Извън обхвата (нарочно):**

- Изпълнение на сделки или движение на пари — никога
- Персонализирани инвестиционни/финансови съвети — не (дисклеймър в изхода)
- Real-time / intraday данни — не; работим с EOD и filings
- Multi-user / production auth — не; single-user локално

**Guardrails:**

- Агентът ползва само числа от изтеглените данни; `critic` node флагва нецитирани/измислени числа
- Всеки отчет носи дисклеймър „educational, not financial advice“
- Контрол на разхода: евтин модел по подразбиране + кап на преработките + кеш на filings

## Стек

| Слой | Технология | Защо / безплатно? |
| --- | --- | --- |
| Език | Python 3.12 (uv или venv) | стандарт за LangGraph/LangChain |
| Агент | LangGraph | stateful граф, цикли, HITL, checkpointer |
| LLM glue | LangChain + langchain-openai | tools, structured output (Pydantic) |
| LLM (reasoning) | OpenAI `gpt-6-luna` / `gpt-5.6-luna` | най-евтиният клас — за ~90% от извикванията |
| LLM (synthesis/critic) | OpenAI `gpt-6.1-sol` | балансиран flagship, само за финала |
| Embeddings | `sentence-transformers` (bge-small, локално) | безплатно, пази OpenAI кредита |
| Vector store | Chroma (локално, на диск) | безплатно, без сървър |
| Data: цени/фундамент | yfinance | безплатно, без ключ |
| Data: filings | SEC EDGAR REST API | безплатно, иска descriptive User-Agent |
| Data: макро (опц.) | FRED API | безплатен ключ |
| API | FastAPI + Uvicorn + Pydantic | излага агента като webhook за n8n |
| Storage | SQLite | runs, кеш, checkpointer |
| Оркестрация | n8n на Hostinger | cron, HTTP, Telegram/email, Sheets |
| Опаковка (опц.) | Docker Compose | лесно вдигане на сервиса |

Имената на моделите са към дек. 2026 — виж [OpenAI API pricing](https://openai.com/api/pricing/); провери актуалните имена в dashboard-а си преди старт и ги дръж в env.

## Архитектура

Принцип: **n8n оркестрира и интегрира; LangGraph мисли.** Агентът живее като Python сервис (FastAPI), изложен като HTTP endpoint; n8n го вика, подава тикер, получава отчет и го разнася.

```mermaid
flowchart LR
  subgraph n8n["n8n (Hostinger)"]
    cron[Cron / Webhook] --> wl[Чете watchlist]
    wl --> http[HTTP POST /research]
    http --> fmt[Форматира дайджест]
    fmt --> out[Telegram / Email]
    fmt --> log[Append в Google Sheet]
  end
  subgraph svc["FastAPI + LangGraph сервис"]
    api[/research endpoint/] --> graph[LangGraph агент]
    graph --> data[(yfinance / EDGAR)]
    graph --> vec[(Chroma)]
    graph --> llm[(OpenAI)]
  end
  http -->|ticker| api
  api -->|report JSON| http
```

Кратко: n8n не знае нищо за LLM-а — вика един endpoint. Целият reasoning е капсулиран в сервиса, което го прави тестваем самостоятелно и преизползваем.

## LangGraph агентът (ядрото)

**State** (Pydantic/TypedDict), подава се между нодовете:

- `ticker`, `as_of_date`
- `plan` — какви въпроси/данни да се съберат
- `market_data` — цени, ratios, валуация (yfinance)
- `filings` — кои filings са дръпнати + chunk refs
- `retrieved` — релевантни пасажи + source refs (RAG)
- `draft` — чернова на тезата
- `critique` — issues, verdict (pass/fail), confidence
- `revision_count`
- `final_report`, `sources`, `status`, `errors`

**Nodes:**

1. `planner` — от тикера прави research plan (кои данни, кои въпроси към filings)
2. `market_data` — yfinance: история на цената, key stats, валуационни multiples
3. `fetch_filings` — EDGAR: последни 10-K + 10-Q (+ 8-K опц.); вади секции (MD&A, Risk Factors), chunk + embed в Chroma
4. `retrieve` — RAG по въпросите от плана → top-k пасажи със source
5. `analyst` — синтезира структурирана теза (бизнес, тренд, bull, bear, рискове, валуация) с inline [source] референции; числа само от събраните данни
6. `critic` — self-review: флагва нецитирани/измислени числа, липсващи точки от плана, overclaiming; връща verdict + конкретен feedback + confidence
7. `finalize` — сглобява финален отчет + дедуп източници + дисклеймър

**Edges (с цикъла):**

```mermaid
flowchart TD
  start([START]) --> planner
  planner --> market_data
  market_data --> fetch_filings
  fetch_filings --> retrieve
  retrieve --> analyst
  analyst --> critic
  critic -->|pass или revision_count = MAX| finalize
  critic -->|fail и под лимита| analyst
  finalize --> done([END])
```

**Self-critique:** ако `critic` върне fail и `revision_count < MAX` (напр. 2) → обратно към `analyst` с feedback-а (или към `fetch_filings`, ако липсва данна); иначе → `finalize`. Това е същината на LangGraph — conditional edge + state, не линеен chain.

**HITL (опционално, S4):** `interrupt` преди `finalize` за human approve/edit; изисква checkpointer (SQLite), който и без това дава resumable runs.

## Данни и източници

| Източник | Какви данни | Достъп |
| --- | --- | --- |
| yfinance | цени (OHLCV), key stats, валуационни multiples, фундамент | безплатно, без ключ (неофициално — дръж зад tool интерфейс) |
| SEC EDGAR REST API | 10-K, 10-Q, 8-K; секции MD&A, Risk Factors, бележки | безплатно, иска descriptive `User-Agent` + rate limit |
| FRED (опц.) | макро серии (лихви, CPI) за контекст | безплатен API ключ |

Забележка: EDGAR иска `User-Agent` с име/имейл и ~10 req/s таван → кеширай filings локално (SQLite + Chroma), за да не дърпаш повторно.

## n8n автоматизация

**Workflow A — дневен дайджест (Cron):**

1. Cron trigger — делнични дни, 08:00 Europe/Sofia
2. Чете watchlist (статичен node или Google Sheet)
3. Loop по тикери → HTTP Request POST `/research`
4. Merge → Function node форматира дайджест (на тикер: headline на тезата, confidence, топ риск, линк)
5. Telegram (или SMTP email) изпраща дайджеста
6. Append ред в Google Sheet (run log)

**Workflow B — по заявка (Webhook):**

1. Webhook trigger (от Telegram бот или ръчно) с тикер
2. HTTP Request POST `/research`
3. Връща форматиран отчет обратно в чата

Това покрива и двата automation pattern-а: scheduled и on-demand.

## Структура на repo-то

```text
finscout/
├─ app/
│  ├─ graph/        # state.py, nodes.py, graph.py
│  ├─ tools/        # market.py (yfinance), edgar.py, rag.py (chroma+embeddings)
│  ├─ llm/          # models.py, prompts/ (planner.md, analyst.md, critic.md)
│  ├─ api/          # main.py (FastAPI), schemas.py
│  └─ storage/      # db.py (sqlite), cache.py
├─ n8n/             # workflow.json (export) + README
├─ tests/
├─ .env.example     # OPENAI_API_KEY, EDGAR_USER_AGENT, ...
├─ pyproject.toml
├─ docker-compose.yml   # опционално
├─ README.md
└─ PROJECT_BRIEF.md     # този документ
```

## Спринтове

| Спринт | Цел | Резултат |
| --- | --- | --- |
| S0 — Scaffold | repo, env, deps, OpenAI connectivity | FastAPI `/health`, LangGraph скелет (planner→finalize stub), SQLite checkpointer |
| S1 — Tools | данните текат | `market_data` (yfinance) + `fetch_filings` (EDGAR) + Chroma RAG работят на 1 тикер |
| S2 — Reasoning loop | ядрото | `analyst` + `critic` + conditional self-correction edge; структуриран отчет; проверка за integrity на числата |
| S3 — Serve + automate | end-to-end | хардиран `/research` (timeouts, errors, кеш); n8n cron → дайджест → Telegram + Sheet log; webhook on-demand |
| S4 — Stretch | полиране | HITL interrupt/approve; FRED макро; eval harness (golden questions); Docker |

## Рискове и бележки

- **yfinance е неофициално** и може да се чупи → изолирай го зад tool интерфейс, лесен за подмяна
- **EDGAR rate limits** → descriptive User-Agent, кеш, backoff
- **LLM халюцинира числа** → `analyst` ползва само structured data; `critic` verifies; никога числа от LLM паметта
- **Контрол на разхода** → евтин модел по подразбиране, кап на преработките (MAX=2), кеширай filings/embeddings
- **Prompt-ите са код** → дръж ги във файлове (`llm/prompts/`), версионирай ги
- **Не е съвет** → дисклеймър в изхода; проектът е учебен

## Git workflow (branch-per-feature)

Правило: **`main` винаги е стабилен и работещ.** Нищо не влиза директно в `main` — всеки фийчър си има собствен бранч, който се мърджва обратно през PR (или локален merge).

**Именуване на бранчове:**

- `feat/<кратко>` — нов фийчър (напр. `feat/edgar-tool`, `feat/critic-node`)
- `fix/<кратко>` — поправка
- `chore/<кратко>` — инфра/поддръжка (deps, config)

**По спринтове** (грубо един бранч на фийчър вътре в спринта):

- S0 → `feat/s0-scaffold`
- S1 → `feat/s1-market-data`, `feat/s1-edgar`, `feat/s1-rag`
- S2 → `feat/s2-analyst`, `feat/s2-critic-loop`
- S3 → `feat/s3-api`, `feat/s3-n8n`
- S4 → `feat/s4-hitl`, `feat/s4-evals`

**Цикъл на един фийчър:**

1. От актуален `main`: `git switch -c feat/xyz`
2. Малки комити с conventional messages (`feat:`, `fix:`, `chore:`, `docs:`)
3. Push + PR към `main`; преглед; squash merge
4. Обратно: `git switch main && git pull && git branch -d feat/xyz`

За соло проект PR-ът към себе си е отлична практика — виждаш diff-а, пишеш описание, държиш историята чиста.

## Setup команди за старт

В терминала на VS Code, вътре в папката на проекта (Windows / PowerShell вариантите са отбелязани):

```bash
# 1) Git
git init
git branch -M main

# 2) Python среда
python -m venv .venv
.venv\Scripts\Activate.ps1      # PowerShell  (bash/mac: source .venv/bin/activate)
python -m pip install --upgrade pip

# 3) Core deps (S0)
pip install langgraph langchain langchain-openai fastapi uvicorn pydantic python-dotenv
pip freeze > requirements.txt

# 4) .gitignore  (PowerShell)
@('.venv/','__pycache__/','.env','*.sqlite','chroma/','data/') | Set-Content .gitignore

# 5) Първи комит на main (само скелет)
git add -A
git commit -m "chore: initial scaffold"

# 6) GitHub repo
#   Най-лесно: бутонът "Publish Branch" в Source Control на VS Code (ползва GitHub login).
#   С gh CLI (ако е инсталиран): gh repo create finscout --private --source=. --remote=origin --push
```

Нататък всеки фийчър върви по своя бранч:

```bash
git switch -c feat/s0-scaffold
# ... работа + малки комити ...
git push -u origin feat/s0-scaffold
# PR към main → squash merge, после:
git switch main && git pull && git branch -d feat/s0-scaffold
```

`.env` (не се комитва) носи поне: `OPENAI_API_KEY`, `EDGAR_USER_AGENT` (име + имейл), опц. `FRED_API_KEY`.

## Kickoff prompt за Claude Code

Копирай блока по-долу в Claude Code (Opus 5.5). Подходът е като с FlowOps: първо архитект и план, после код.

```text
You are the architect for a new greenfield learning project. Act in plan mode first — do NOT write implementation code until I approve the plan.

## Project
FinScout — an AI equity research agent. Given a stock ticker, it autonomously plans research, pulls free data (yfinance for prices/fundamentals, SEC EDGAR for filings), writes a cited investment thesis (bull/bear, risks, valuation context), then critiques and revises its own output. It is orchestrated by n8n and exposed as an HTTP service.

This is a LEARNING project to practice LangGraph, LangChain, and n8n automations. No real client. Scope is deliberately safe: no trade execution, no personalized financial advice, no real-time data.

## Constraints & resources
- Python 3.12. LangGraph for the agent (stateful graph with a self-critique loop — not a linear chain). LangChain + langchain-openai for LLM calls, tool wrappers, and Pydantic-structured outputs.
- OpenAI API is available (credits loaded). Use a cheap model (gpt-6-luna / gpt-5.6-luna) for most calls and a flagship (gpt-6.1-sol) only for final synthesis/critique. Make model names configurable via env; verify current names against the OpenAI dashboard.
- Embeddings: local sentence-transformers (e.g. bge-small) + Chroma on disk, to keep OpenAI spend on reasoning only.
- Data: yfinance (free, no key); SEC EDGAR REST API (free, needs a descriptive User-Agent + rate limiting); FRED optional (free key).
- Serve the agent as a FastAPI endpoint (POST /research {ticker}). n8n (self-hosted on Hostinger) orchestrates: a daily cron digest over a watchlist, plus an on-demand webhook. n8n calls the endpoint — it holds no LLM logic.
- Storage: SQLite (runs, cache, LangGraph checkpointer). Cache filings/embeddings.
- Git: branch-per-feature. `main` stays stable and always working — never commit directly to main. Each feature gets its own branch (feat/..., fix/..., chore/...), merged back via PR (squash). Conventional commit messages (feat:, fix:, chore:, docs:).

## Agent design (target)
State: ticker, as_of_date, plan, market_data, filings, retrieved, draft, critique, revision_count, final_report, sources, status, errors.
Nodes: planner -> market_data -> fetch_filings -> retrieve -> analyst -> critic -> finalize.
Conditional edge: if critic fails and revision_count < MAX (2), loop back to analyst (or fetch_filings on a data gap); else finalize.
Guardrails: analyst may only use fetched structured data; critic flags uncited/hallucinated numbers; every report carries a "not financial advice" disclaimer.

## What I want from you now
1. Read this brief and ask me any clarifying questions (max ~5) before planning.
2. Produce a phased implementation plan (sprints S0-S4): S0 scaffold, S1 data tools + RAG, S2 reasoning loop with self-critique, S3 serve + n8n automation, S4 stretch (HITL, FRED, evals, Docker).
3. Propose the repo structure and the key module boundaries.
4. Call out the main risks and how the design mitigates them (yfinance fragility, EDGAR limits, hallucinated numbers, cost).
5. Recommend the exact dependencies and a minimal first milestone (S0) I can run to verify the skeleton end-to-end.
6. Propose the git branch plan (one branch per feature, mapped to sprints S0-S4) and the exact commands to start each feature branch and merge it back into main.

Then stop and wait for my approval before writing code. Work one feature branch at a time; never commit straight to main.
```
