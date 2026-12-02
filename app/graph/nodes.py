from app.graph.state import ResearchState

DISCLAIMER = "Educational, not financial advice."


def planner(state: ResearchState) -> dict:
    """S0 stub: S2 replaces this with an LLM-built research plan."""
    ticker = state["ticker"]
    return {
        "plan": [f"What does {ticker} do?", f"Key risks for {ticker}?"],
        "revision_count": 0,
        "errors": [],
        "status": "running",
    }


def finalize(state: ResearchState) -> dict:
    sources = sorted(set(state.get("sources", [])))
    body = f"# {state['ticker']} research (stub)\n\nPlan: {'; '.join(state.get('plan', []))}"
    return {
        "final_report": f"{body}\n\n_{DISCLAIMER}_",
        "sources": sources,
        "status": "completed",
    }
