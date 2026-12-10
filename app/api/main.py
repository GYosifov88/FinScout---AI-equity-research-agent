import logging
from contextlib import asynccontextmanager
from datetime import date

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.api.auth import MIN_KEY_LENGTH, ApiGate, require_api_key
from app.api.jobs import JobRunner
from app.api.schemas import ResearchAccepted, ResearchRequest, RunResponse
from app.config import get_settings
from app.graph.graph import build_graph
from app.llm.structured import OpenAIStructuredLLM, StructuredLLM
from app.storage.cache import SourceCache
from app.storage.db import LimitReached, QueueFull, RunStore, open_db
from app.tools.edgar import EdgarProvider
from app.tools.embeddings import SentenceTransformerEmbedder
from app.tools.filings import FilingsProvider
from app.tools.market import MarketDataProvider
from app.tools.rag import ChromaRetriever
from app.tools.retrieval import Retriever
from app.tools.yfinance_provider import YFinanceProvider

log = logging.getLogger(__name__)


def make_market_provider() -> MarketDataProvider:
    return YFinanceProvider(timeout_s=get_settings().market_timeout_s)


def make_filings_provider() -> FilingsProvider:
    settings = get_settings()
    return EdgarProvider(
        user_agent=settings.edgar_user_agent,
        cache=SourceCache(settings.cache_db_path),
        timeout_s=settings.edgar_timeout_s,
    )


def make_retriever() -> Retriever:
    settings = get_settings()
    return ChromaRetriever(
        path=settings.chroma_path,
        embedder=SentenceTransformerEmbedder(settings.embedding_model),
        timeout_s=settings.rag_timeout_s,
    )


def make_planner_llm() -> StructuredLLM:
    return OpenAIStructuredLLM("cheap", max_tokens=4000, timeout_s=get_settings().llm_timeout_s)


def make_analyst_llm() -> StructuredLLM:
    return OpenAIStructuredLLM("cheap", max_tokens=16000, timeout_s=get_settings().llm_timeout_s)


def make_revision_llm() -> StructuredLLM:
    settings = get_settings()
    return OpenAIStructuredLLM(
        settings.revision_role, max_tokens=16000, timeout_s=settings.llm_timeout_s
    )


def make_critic_llm() -> StructuredLLM:
    return OpenAIStructuredLLM("flagship", max_tokens=12000, timeout_s=get_settings().llm_timeout_s)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if len(settings.api_key) < MIN_KEY_LENGTH:
        raise RuntimeError(
            f"API_KEY is unset or shorter than {MIN_KEY_LENGTH} characters; generate one with"
            ' python -c "import secrets; print(secrets.token_urlsafe(32))" and put it in .env'
        )
    db = await open_db(settings.db_path)
    try:
        store = RunStore(db, settings.max_runs_per_day)
        if interrupted := await store.fail_unfinished():
            log.warning("marked %d interrupted run(s) as failed", interrupted)
        async with AsyncSqliteSaver.from_conn_string(str(settings.db_path)) as saver:
            graph = build_graph(
                make_market_provider(),
                make_filings_provider(),
                make_retriever(),
                make_planner_llm(),
                make_analyst_llm(),
                make_revision_llm(),
                make_critic_llm(),
                saver,
                top_k=settings.retrieval_top_k,
                max_revisions=settings.max_revisions,
            )
            runner = JobRunner(graph, store, settings.run_timeout_s, settings.max_queued_runs)
            runner.start()
            app.state.store, app.state.runner = store, runner
            try:
                yield
            finally:
                await runner.stop()
    finally:
        await db.close()


# No /docs, /redoc or /openapi.json: they need no key, and the tunnel would publish them.
app = FastAPI(title="FinScout", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
# Every path but /health needs the key, checked before routing (see auth.py) and again here.
app.add_middleware(ApiGate)
protected = APIRouter(dependencies=[Depends(require_api_key)])


@app.get("/health")
async def health():
    return {"status": "ok"}


@protected.post("/research", status_code=202, response_model=ResearchAccepted)
async def research(req: ResearchRequest, request: Request, response: Response):
    """Queues a run and returns at once; poll the `Location` for the result.

    Asking again for a ticker returns the run already queued or running, or today's report.
    `force` skips the report, not a run in progress, and only once per ticker a day.
    A new run past the daily limit gets 429; one with the queue full gets 503.
    """
    runner = request.app.state.runner
    try:
        run_id, status, reused = await request.app.state.store.claim(
            req.ticker, date.today().isoformat(), req.force, runner.has_room
        )
    except LimitReached as e:
        raise HTTPException(status_code=429, detail=str(e)) from e
    except QueueFull as e:
        raise HTTPException(status_code=503, detail=str(e), headers={"Retry-After": "300"}) from e
    if not reused:
        runner.submit(run_id, req.ticker)  # no await since the claim, so there is still room
    response.headers["Location"] = f"/research/{run_id}"
    return ResearchAccepted(run_id=run_id, ticker=req.ticker, status=status, reused=reused)


@protected.get("/research/{run_id}", response_model=RunResponse)
async def research_result(run_id: str, request: Request):
    run = await request.app.state.store.get(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="no such run")
    return run


app.include_router(protected)
