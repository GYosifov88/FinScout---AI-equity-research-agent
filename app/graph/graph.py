from langgraph.graph import END, START, StateGraph

from app.graph.analyst import make_analyst_node
from app.graph.nodes import (
    make_fetch_filings_node,
    make_market_data_node,
    make_retrieve_node,
)
from app.graph.planner import make_planner_node
from app.graph.report import finalize
from app.graph.state import ResearchState
from app.llm.structured import StructuredLLM
from app.tools.filings import FilingsProvider
from app.tools.market import MarketDataProvider
from app.tools.retrieval import Retriever


def _after_market_data(state: ResearchState) -> str:
    return "finalize" if state.get("status") == "failed" else "planner"


def _after_fetch_filings(state: ResearchState) -> str:
    return "finalize" if state.get("status") == "failed" else "retrieve"


def build_graph(
    market_provider: MarketDataProvider,
    filings_provider: FilingsProvider,
    retriever: Retriever,
    planner_llm: StructuredLLM,
    analyst_llm: StructuredLLM,
    checkpointer=None,
    top_k: int = 4,
):
    g = StateGraph(ResearchState)
    g.add_node("planner", make_planner_node(planner_llm))
    g.add_node("market_data", make_market_data_node(market_provider))
    g.add_node("fetch_filings", make_fetch_filings_node(filings_provider))
    g.add_node("retrieve", make_retrieve_node(filings_provider, retriever, top_k))
    g.add_node("analyst", make_analyst_node(analyst_llm))
    g.add_node("finalize", finalize)
    # Market data comes first: it rejects unsupported tickers before any model spend, and
    # tells the planner the company's sector.
    g.add_edge(START, "market_data")
    g.add_conditional_edges("market_data", _after_market_data, ["planner", "finalize"])
    g.add_edge("planner", "fetch_filings")
    g.add_conditional_edges("fetch_filings", _after_fetch_filings, ["retrieve", "finalize"])
    g.add_edge("retrieve", "analyst")
    g.add_edge("analyst", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
