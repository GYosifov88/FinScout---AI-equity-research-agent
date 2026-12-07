from datetime import date

import pandas as pd
import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.graph.graph import build_graph as build_full_graph
from app.graph.report import DISCLAIMER
from app.llm.schemas import Claim
from app.llm.structured import LLMError
from app.tools.rag import ChromaRetriever
from tests.edgar_fakes import FakeSec, edgar_provider
from tests.edgar_fixtures import ANNUAL
from tests.fakes import provider
from tests.llm_fakes import FakeLLM, analyst_llm, planner_llm
from tests.rag_fakes import WordHashEmbedder


@pytest.fixture
def build_graph(tmp_path):
    def build(market, saver=None, sec=None, embedder=None, planner=None, analyst=None):
        retriever = ChromaRetriever(tmp_path / "chroma", embedder or WordHashEmbedder())
        return build_full_graph(
            market,
            edgar_provider(tmp_path, sec),
            retriever,
            planner or planner_llm(),
            analyst or analyst_llm(),
            saver,
        )

    return build


def request(ticker="AAPL", **extra) -> dict:
    return {"ticker": ticker, "as_of_date": date.today().isoformat(), **extra}


async def test_graph_puts_market_data_and_source_in_state(build_graph):
    out = await build_graph(provider()).ainvoke(request())
    assert out["status"] == "completed"
    assert out["market_data"]["price"]["last_close_date"] == "2026-12-02"
    assert out["filings"][0]["accession"] == ANNUAL
    assert "text" not in out["filings"][0]["sections"][0]  # references only
    assert out["company_facts"]["metrics"]["revenue"]["annual"][-1]["value"] == 478_834_000_000
    assert len(out["sources"]) == 3  # Yahoo, the 10-K, company facts
    assert "10-K for 2026-09-26" in out["final_report"]
    assert "**Revenue was $478.8B. [F1]**" in out["final_report"]
    assert "- The filing describes the business. [P1]" in out["final_report"]
    assert "- F1: Revenue, fiscal year ended 2026-09-26: $478.8B (S1)" in out["final_report"]
    assert "## Bull case\n_No supported claims._" in out["final_report"]
    assert "{F" not in out["final_report"]
    assert [u["node"] for u in out["usage"]] == ["planner", "analyst"]
    passage = out["retrieved"][0]
    assert passage["accession"] == ANNUAL
    assert passage["url"] in out["sources"]
    assert passage["section"] == "business"  # the first question targets it
    assert DISCLAIMER in out["final_report"]
    assert out["revision_count"] == 0


async def test_source_outage_degrades_the_report(build_graph):
    out = await build_graph(provider(error=RuntimeError("down"))).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "market data unavailable" in out["errors"][0]
    assert "market_data" not in out
    assert DISCLAIMER in out["final_report"]


async def test_unsupported_security_fails_clearly(build_graph):
    sec, planner = FakeSec(), planner_llm()
    graph = build_graph(provider(info={"quoteType": "ETF"}), sec=sec, planner=planner)
    out = await graph.ainvoke(request("SPY"))
    assert out["status"] == "failed"
    assert "only company shares" in out["final_report"]
    assert sec.requests == []  # a failed run skips the filings
    assert planner.calls == []  # and costs nothing
    assert DISCLAIMER in out["final_report"]


async def test_unknown_ticker_fails(build_graph):
    graph = build_graph(provider(info={}, history=pd.DataFrame()))
    assert (await graph.ainvoke(request("ZZZZQ")))["status"] == "failed"


async def test_past_as_of_date_is_rejected_without_fetching(build_graph):
    symbols: list[str] = []
    out = await build_graph(provider(symbols=symbols)).ainvoke(request(as_of_date="2020-01-01"))
    assert out["status"] == "failed"
    assert symbols == []


async def test_foreign_filer_fails_the_run(build_graph):
    body = b'{"filings": {"recent": {"form": ["20-F"], "filingDate": ["2026-04-01"],'
    body += b'"reportDate": ["2025-12-31"], "accessionNumber": ["a"], "primaryDocument": ["d"]}}}'
    out = await build_graph(provider(), sec=FakeSec({"submissions": body})).ainvoke(request())
    assert out["status"] == "failed"
    assert "20-F" in out["final_report"]


async def test_edgar_outage_keeps_market_data(build_graph):
    out = await build_graph(provider(), sec=FakeSec({"sec.gov": 503})).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert out["errors"][0].startswith("filings unavailable")
    assert "market_data" in out
    assert "filings" not in out
    assert out["retrieved"] == []


async def test_second_run_downloads_and_embeds_nothing(build_graph):
    first = await build_graph(provider()).ainvoke(request())
    sec, embedder = FakeSec(), WordHashEmbedder()
    second = await build_graph(provider(), sec=sec, embedder=embedder).ainvoke(request())
    assert sec.requests == []
    assert embedder.passages_embedded == 0
    assert second["retrieved"] == first["retrieved"]


async def test_embedding_failure_keeps_filings_and_facts(build_graph):
    class Broken(WordHashEmbedder):
        def count_tokens(self, text):
            raise OSError("model download failed")

    out = await build_graph(provider(), embedder=Broken()).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "could not index the 10-K" in out["errors"][0]
    assert out["retrieved"] == []
    assert out["filings"] and out["company_facts"]


async def test_checkpoint_survives_reopen(build_graph, tmp_path):
    db = str(tmp_path / "cp.sqlite")
    cfg = {"configurable": {"thread_id": "t1"}}
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        await build_graph(provider(), saver).ainvoke(request(), cfg)
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        state = await build_graph(provider(), saver).aget_state(cfg)
    assert state.values["status"] == "completed"
    assert state.values["market_data"]["currency"] == "USD"


async def test_analyst_sees_precomputed_figures_and_labelled_passages(build_graph):
    analyst = analyst_llm()
    out = await build_graph(provider(), analyst=analyst).ainvoke(request())
    [(system, user)] = analyst.calls
    assert "Never calculate" in system
    assert "| Revenue, change from a year earlier |" in user
    assert '<passage id="P1" source="10-K for the period ended 2026-09-26' in user
    assert user.count("<passage id=") == len(out["retrieved"])


async def test_unverified_claim_is_removed_and_reported(build_graph):
    invented = Claim(text="Revenue will reach $999 billion.", evidence=["F1"])
    graph = build_graph(provider(), analyst=analyst_llm(bull=[invented]))
    out = await graph.ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "999" not in out["final_report"]
    assert "removed a bull claim" in out["errors"][0]
    assert out["draft"]["bull"][0]["text"] == invented.text  # kept for the critic


async def test_analyst_failure_fails_the_run(build_graph):
    out = await build_graph(provider(), analyst=FakeLLM(LLMError("timed out"))).ainvoke(request())
    assert out["status"] == "failed"
    assert "analyst unavailable: timed out" in out["final_report"]
    assert out["figures"]
    assert DISCLAIMER in out["final_report"]
