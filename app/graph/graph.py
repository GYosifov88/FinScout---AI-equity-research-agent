from langgraph.graph import END, START, StateGraph

from app.graph.nodes import finalize, planner
from app.graph.state import ResearchState


def build_graph(checkpointer=None):
    g = StateGraph(ResearchState)
    g.add_node("planner", planner)
    g.add_node("finalize", finalize)
    g.add_edge(START, "planner")
    g.add_edge("planner", "finalize")
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer)
