from datetime import date

import pandas as pd
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.graph.graph import build_graph
from app.graph.nodes import DISCLAIMER
from tests.fakes import provider


def request(ticker="AAPL", **extra) -> dict:
    return {"ticker": ticker, "as_of_date": date.today().isoformat(), **extra}


async def test_graph_puts_market_data_and_source_in_state():
    out = await build_graph(provider()).ainvoke(request())
    assert out["status"] == "completed"
    assert out["market_data"]["price"]["last_close_date"] == "2026-12-02"
    assert out["sources"] == ["https://finance.yahoo.com/quote/AAPL"]
    assert "Last close: 350.95 USD on 2026-12-02" in out["final_report"]
    assert DISCLAIMER in out["final_report"]
    assert out["revision_count"] == 0


async def test_source_outage_degrades_the_report():
    out = await build_graph(provider(error=RuntimeError("down"))).ainvoke(request())
    assert out["status"] == "completed_with_warnings"
    assert "market data unavailable" in out["errors"][0]
    assert "market_data" not in out
    assert DISCLAIMER in out["final_report"]


async def test_unsupported_security_fails_clearly():
    graph = build_graph(provider(info={"quoteType": "ETF"}))
    out = await graph.ainvoke(request("SPY"))
    assert out["status"] == "failed"
    assert "only company shares" in out["final_report"]
    assert DISCLAIMER in out["final_report"]


async def test_unknown_ticker_fails():
    graph = build_graph(provider(info={}, history=pd.DataFrame()))
    assert (await graph.ainvoke(request("ZZZZQ")))["status"] == "failed"


async def test_past_as_of_date_is_rejected_without_fetching():
    symbols: list[str] = []
    out = await build_graph(provider(symbols=symbols)).ainvoke(request(as_of_date="2020-01-01"))
    assert out["status"] == "failed"
    assert symbols == []


async def test_checkpoint_survives_reopen(tmp_path):
    db = str(tmp_path / "cp.sqlite")
    cfg = {"configurable": {"thread_id": "t1"}}
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        await build_graph(provider(), saver).ainvoke(request(), cfg)
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        state = await build_graph(provider(), saver).aget_state(cfg)
    assert state.values["status"] == "completed"
    assert state.values["market_data"]["currency"] == "USD"
