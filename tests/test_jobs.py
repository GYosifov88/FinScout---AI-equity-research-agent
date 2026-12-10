import asyncio
from typing import TypedDict

import pytest
from langgraph.graph import END, START, StateGraph

from app.api.jobs import JobRunner
from app.storage.db import RunStore, open_db

DONE = {"status": "completed", "final_report": "# report", "sources": [], "errors": []}


class FakeGraph:
    """Behaves by ticker, and records how many runs were in progress at once."""

    def __init__(self):
        self.active = 0
        self.most_active = 0
        self.started: list[str] = []

    async def ainvoke(self, state, config):
        ticker = state["ticker"]
        self.started.append(ticker)
        self.active += 1
        self.most_active = max(self.most_active, self.active)
        try:
            if ticker == "SLOW":
                await asyncio.sleep(60)
            if ticker == "BOOM":
                raise RuntimeError("secret detail")
            if ticker == "SOCK":
                raise TimeoutError  # from inside the run, not its deadline
            await asyncio.sleep(0.01)
            return DONE
        finally:
            self.active -= 1


@pytest.fixture
async def store(tmp_path):
    conn = await open_db(tmp_path / "runs.sqlite")
    yield RunStore(conn)
    await conn.close()


async def _run(store, graph, tickers, timeout_s=5.0):
    runner = JobRunner(graph, store, timeout_s)
    ids = []
    for ticker in tickers:
        run_id, _, _ = await store.claim(ticker, "2026-12-08")
        runner.submit(run_id, ticker)
        ids.append(run_id)
    runner.start()
    await asyncio.wait_for(runner._queue.join(), 10)
    await runner.stop()
    return [await store.get(i) for i in ids]


async def test_runs_happen_one_at_a_time_in_order(store):
    graph = FakeGraph()

    runs = await _run(store, graph, ["AAPL", "MSFT", "KO"])

    assert [r["status"] for r in runs] == ["completed"] * 3
    assert graph.started == ["AAPL", "MSFT", "KO"]
    assert graph.most_active == 1


async def test_a_run_past_the_time_limit_fails_and_the_next_one_runs(store):
    slow, after = await _run(store, FakeGraph(), ["SLOW", "AAPL"], timeout_s=0.1)

    assert (slow["status"], slow["errors"]) == ("failed", ["run timed out after 0.1s"])
    assert after["status"] == "completed"


async def test_a_crashing_run_fails_without_leaking_details(store):
    boom, sock, after = await _run(store, FakeGraph(), ["BOOM", "SOCK", "AAPL"])

    assert (boom["status"], boom["errors"]) == ("failed", ["run failed: RuntimeError"])
    assert sock["errors"] == ["run failed: TimeoutError"]
    assert after["status"] == "completed"


async def test_the_time_limit_cancels_the_node_inside_a_langgraph(store):
    cancelled = asyncio.Event()

    async def hang(state):
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    class State(TypedDict, total=False):
        ticker: str

    graph = StateGraph(State)
    graph.add_node("hang", hang)
    graph.add_edge(START, "hang")
    graph.add_edge("hang", END)

    (run,) = await _run(store, graph.compile(), ["AAPL"], timeout_s=0.2)

    assert run["errors"] == ["run timed out after 0.2s"]
    assert cancelled.is_set()


async def test_the_queue_has_room_for_max_queued_runs(store):
    runner = JobRunner(FakeGraph(), store, 5.0, max_queued=2)  # not started: nothing is taken
    runner.submit("a", "AAPL")
    assert runner.has_room()
    runner.submit("b", "MSFT")

    assert not runner.has_room()
    with pytest.raises(asyncio.QueueFull):
        runner.submit("c", "KO")
    assert JobRunner(FakeGraph(), store, 5.0).has_room()  # no limit by default
