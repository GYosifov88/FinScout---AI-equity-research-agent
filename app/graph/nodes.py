from datetime import date

from app.graph.state import ResearchState
from app.tools.market import (
    MarketDataError,
    MarketDataProvider,
    TickerNotFound,
    UnsupportedSecurity,
)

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


def make_market_data_node(provider: MarketDataProvider):
    async def market_data(state: ResearchState) -> dict:
        errors = state.get("errors", [])
        today = date.today().isoformat()
        if state.get("as_of_date", today) != today:
            # The source only has today's key stats, so a past date would mix periods.
            return {
                "status": "failed",
                "errors": [*errors, f"as_of_date must be today ({today})"],
            }
        try:
            snapshot = await provider.get_snapshot(state["ticker"])
        except (TickerNotFound, UnsupportedSecurity) as e:
            return {"status": "failed", "errors": [*errors, str(e)]}
        except MarketDataError as e:
            return {"errors": [*errors, f"market data unavailable: {e}"]}
        return {
            "market_data": snapshot.model_dump(mode="json"),
            "sources": [*state.get("sources", []), snapshot.source_url],
            "errors": [*errors, *(f"market data: {w}" for w in snapshot.warnings)],
        }

    return market_data


def finalize(state: ResearchState) -> dict:
    """S0/S1 stub report: S2 replaces the body with the reviewed thesis."""
    errors = state.get("errors", [])
    if state.get("status") == "failed":
        status, lines = "failed", [f"# {state['ticker']}: research not completed"]
    else:
        status = "completed_with_warnings" if errors else "completed"
        lines = [
            f"# {state['ticker']} research (stub)",
            f"Plan: {'; '.join(state.get('plan', []))}",
        ]
        if market := state.get("market_data"):
            price = market["price"]
            lines.append(
                f"Last close: {price['last_close']:.2f} {market.get('currency') or ''} "
                f"on {price['last_close_date']} [{market['source']}]"
            )
    if errors:
        lines.append("Issues:\n" + "\n".join(f"- {e}" for e in errors))
    lines.append(f"_{DISCLAIMER}_")
    return {
        "final_report": "\n\n".join(lines),
        "sources": sorted(set(state.get("sources", []))),
        "status": status,
    }
