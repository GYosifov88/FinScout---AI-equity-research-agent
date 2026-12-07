import uuid
from contextlib import asynccontextmanager
from datetime import date

from fastapi import FastAPI, Request
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.api.schemas import ResearchRequest, ResearchResponse
from app.config import get_settings
from app.graph.graph import build_graph
from app.llm.structured import OpenAIStructuredLLM, StructuredLLM
from app.storage.cache import SourceCache
from app.storage.db import open_db
from app.tools.edgar import EdgarProvider
from app.tools.embeddings import SentenceTransformerEmbedder
from app.tools.filings import FilingsProvider
from app.tools.market import MarketDataProvider
from app.tools.rag import ChromaRetriever
from app.tools.retrieval import Retriever
from app.tools.yfinance_provider import YFinanceProvider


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
    db = await open_db(settings.db_path)
    async with AsyncSqliteSaver.from_conn_string(str(settings.db_path)) as saver:
        app.state.db = db
        app.state.graph = build_graph(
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
        yield
    await db.close()


app = FastAPI(title="FinScout", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.post("/research", response_model=ResearchResponse)
async def research(req: ResearchRequest, request: Request):
    """Synchronous for now. S3 turns this into 202 + run_id + polling."""
    run_id = uuid.uuid4().hex
    cfg = {"configurable": {"thread_id": run_id}}
    out = await request.app.state.graph.ainvoke(
        {"ticker": req.ticker, "as_of_date": date.today().isoformat()}, cfg
    )
    db = request.app.state.db
    await db.execute(
        "INSERT INTO runs (run_id, ticker, status, report) VALUES (?, ?, ?, ?)",
        (run_id, req.ticker, out["status"], out["final_report"]),
    )
    await db.commit()
    return ResearchResponse(
        run_id=run_id,
        ticker=req.ticker,
        status=out["status"],
        report=out["final_report"],
        sources=out["sources"],
        errors=out.get("errors", []),
    )
