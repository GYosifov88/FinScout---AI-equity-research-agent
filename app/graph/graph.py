from langgraph.graph import END, START, StateGraph

from app.graph.nodes import finalize, make_market_data_node, planner
from app.graph.state import ResearchState
from app.tools.market import MarketDataProvider


def build_graph(market_provider: MarketDataProvider, checkpointer=None):
    g = StateGraph(ResearchState)
    g.add_node("planner", planner)
    g.add_node("market_data", make_market_data_node(market_provider))
    g.add_node("finalize", finalize)
    g.add_edge(START, "planner")
    g.add_edge("planner", "market_data")
    g.add_edge("market_data", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
