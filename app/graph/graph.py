from langgraph.graph import END, START, StateGraph

from app.graph.analyst import make_analyst_node
from app.graph.critic import make_critic_node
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


def _after_analyst(state: ResearchState) -> str:
    stop = state.get("status") == "failed" or state.get("revision_failed")
    return "finalize" if stop else "critic"


def _after_critic(state: ResearchState) -> str:
    return state["critique"]["route"]


def build_graph(
    market_provider: MarketDataProvider,
    filings_provider: FilingsProvider,
    retriever: Retriever,
    planner_llm: StructuredLLM,
    analyst_llm: StructuredLLM,
    revision_llm: StructuredLLM,
    critic_llm: StructuredLLM,
    checkpointer=None,
    top_k: int = 4,
    max_revisions: int = 2,
):
    g = StateGraph(ResearchState)
    g.add_node("planner", make_planner_node(planner_llm))
    g.add_node("market_data", make_market_data_node(market_provider))
    g.add_node("fetch_filings", make_fetch_filings_node(filings_provider))
    g.add_node("retrieve", make_retrieve_node(filings_provider, retriever, top_k))
    g.add_node("analyst", make_analyst_node(analyst_llm, revision_llm))
    g.add_node("critic", make_critic_node(critic_llm, max_revisions))
    g.add_node("finalize", finalize)
    # Market data comes first: it rejects unsupported tickers before any model spend, and
    # tells the planner the company's sector.
    g.add_edge(START, "market_data")
    g.add_conditional_edges("market_data", _after_market_data, ["planner", "finalize"])
    g.add_edge("planner", "fetch_filings")
    g.add_conditional_edges("fetch_filings", _after_fetch_filings, ["retrieve", "finalize"])
    g.add_edge("retrieve", "analyst")
    g.add_conditional_edges("analyst", _after_analyst, ["critic", "finalize"])
    g.add_conditional_edges("critic", _after_critic, ["analyst", "fetch_filings", "finalize"])
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
