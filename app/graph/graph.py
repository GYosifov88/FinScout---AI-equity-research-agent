from langgraph.graph import END, START, StateGraph

from app.graph.nodes import (
    finalize,
    make_fetch_filings_node,
    make_market_data_node,
    planner,
)
from app.graph.state import ResearchState
from app.tools.filings import FilingsProvider
from app.tools.market import MarketDataProvider


def _after_market_data(state: ResearchState) -> str:
    return "finalize" if state.get("status") == "failed" else "fetch_filings"


def build_graph(
    market_provider: MarketDataProvider,
    filings_provider: FilingsProvider,
    checkpointer=None,
):
    g = StateGraph(ResearchState)
    g.add_node("planner", planner)
    g.add_node("market_data", make_market_data_node(market_provider))
    g.add_node("fetch_filings", make_fetch_filings_node(filings_provider))
    g.add_node("finalize", finalize)
    g.add_edge(START, "planner")
    g.add_edge("planner", "market_data")
    g.add_conditional_edges("market_data", _after_market_data, ["fetch_filings", "finalize"])
    g.add_edge("fetch_filings", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
