from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.graph.graph import build_graph
from app.graph.nodes import DISCLAIMER


async def test_stub_graph_runs_with_disclaimer():
    out = await build_graph().ainvoke({"ticker": "AAPL", "as_of_date": "2026-12-02"})
    assert out["status"] == "completed"
    assert DISCLAIMER in out["final_report"]
    assert out["revision_count"] == 0


async def test_checkpoint_survives_reopen(tmp_path):
    db = str(tmp_path / "cp.sqlite")
    cfg = {"configurable": {"thread_id": "t1"}}
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        await build_graph(saver).ainvoke({"ticker": "MSFT"}, cfg)
    async with AsyncSqliteSaver.from_conn_string(db) as saver:
        state = await build_graph(saver).aget_state(cfg)
    assert state.values["ticker"] == "MSFT"
    assert state.values["status"] == "completed"
