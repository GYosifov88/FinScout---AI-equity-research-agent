from datetime import date

import pandas as pd
import pytest
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.graph.graph import build_graph as build_full_graph
from app.graph.nodes import DISCLAIMER
from tests.edgar_fakes import FakeSec, edgar_provider
from tests.edgar_fixtures import ANNUAL
from tests.fakes import provider


@pytest.fixture
def build_graph(tmp_path):
    def build(market, saver=None, sec=None):
        return build_full_graph(market, edgar_provider(tmp_path, sec), saver)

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
    assert "Last close: 350.95 USD on 2026-12-02" in out["final_report"]
    assert DISCLAIMER in out["final_report"]
    assert out["revision_count"] == 0


async def test_source_outage_degrades_the_report(build_graph):
    out = await build_graph(provider(error=RuntimeError("down"))).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "market data unavailable" in out["errors"][0]
    assert "market_data" not in out
    assert DISCLAIMER in out["final_report"]


async def test_unsupported_security_fails_clearly(build_graph):
    sec = FakeSec()
    graph = build_graph(provider(info={"quoteType": "ETF"}), sec=sec)
    out = await graph.ainvoke(request("SPY"))
    assert out["status"] == "failed"
    assert "only company shares" in out["final_report"]
    assert sec.requests == []  # a failed run skips the filings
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


async def test_checkpoint_survives_reopen(build_graph, tmp_path):
    db = str(tmp_path / "cp.sqlite")
    cfg = {"configurable": {"thread_id": "t1"}}
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        await build_graph(provider(), saver).ainvoke(request(), cfg)
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        state = await build_graph(provider(), saver).aget_state(cfg)
    assert state.values["status"] == "completed"
    assert state.values["market_data"]["currency"] == "USD"
