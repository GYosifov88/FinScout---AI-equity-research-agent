from datetime import date

from app.graph.state import ResearchState
from app.tools.filings import (
    FilingsError,
    FilingsNotFound,
    FilingsProvider,
    UnsupportedFiler,
)
from app.tools.market import (
    MarketDataError,
    MarketDataProvider,
    TickerNotFound,
    UnsupportedSecurity,
)
from app.tools.retrieval import Query, RetrievalError, Retriever

DISCLAIMER = "Educational, not financial advice."

# Worded like filing text: the questions are also the retrieval queries.
DEFAULT_PLAN = [
    Query(text="What products and services does the company sell?", section="business"),
    Query(
        text="Results of operations: what drove changes in revenue, gross margin and "
        "operating income?",
        section="mdna",
    ),
    Query(text="What are the most significant risks to the business?", section="risk_factors"),
]


def planner(state: ResearchState) -> dict:
    """S0 stub: S2 replaces this with an LLM-built research plan."""
    return {
        "plan": [q.model_dump() for q in DEFAULT_PLAN],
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


def make_fetch_filings_node(provider: FilingsProvider):
    async def fetch_filings(state: ResearchState) -> dict:
        errors = state.get("errors", [])
        try:
            bundle = await provider.get_filings(state["ticker"])
        except (FilingsNotFound, UnsupportedFiler) as e:
            return {"status": "failed", "errors": [*errors, str(e)]}
        except FilingsError as e:
            return {"errors": [*errors, f"filings unavailable: {e}"]}
        sources = [*state.get("sources", []), *(f.url for f in bundle.filings)]
        update = {
            "filings": [f.model_dump(mode="json") for f in bundle.filings],
            "errors": [*errors, *(f"filings: {w}" for w in bundle.warnings)],
        }
        if bundle.facts and bundle.facts.metrics:
            update["company_facts"] = bundle.facts.model_dump(mode="json")
            sources.append(bundle.facts.source_url)
        return {**update, "sources": sources}

    return fetch_filings


def make_retrieve_node(filings_provider: FilingsProvider, retriever: Retriever, top_k: int):
    async def retrieve(state: ResearchState) -> dict:
        errors = state.get("errors", [])
        ticker = state["ticker"]
        indexed, problems = [], []
        for filing in state.get("filings", []):
            try:
                document = await filings_provider.get_document(filing["accession"])
                await retriever.index(ticker, document)
                indexed.append(filing["accession"])
            except (FilingsError, RetrievalError) as e:
                problems.append(f"could not index the {filing['form']}: {e}")
        try:
            queries = [Query.model_validate(q) for q in state["plan"]]
            passages = await retriever.search(ticker, indexed, queries, top_k)
        except RetrievalError as e:
            passages = []
            problems.append(f"retrieval unavailable: {e}")
        return {
            "retrieved": [p.model_dump(mode="json") for p in passages],
            "errors": [*errors, *problems],
        }

    return retrieve


def _excerpt(text: str, limit: int = 200) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[:limit].rsplit(' ', 1)[0]}..."


def finalize(state: ResearchState) -> dict:
    """S0/S1 stub report: S2 replaces the body with the reviewed thesis."""
    errors = state.get("errors", [])
    if state.get("status") == "failed":
        status, lines = "failed", [f"# {state['ticker']}: research not completed"]
    else:
        status = "completed_with_warnings" if errors else "completed"
        lines = [
            f"# {state['ticker']} research (stub)",
            "Plan: " + "; ".join(q["text"] for q in state.get("plan", [])),
        ]
        if market := state.get("market_data"):
            price = market["price"]
            lines.append(
                f"Last close: {price['last_close']:.2f} {market.get('currency') or ''} "
                f"on {price['last_close_date']} [{market['source']}]"
            )
        for filing in state.get("filings", []):
            sections = ", ".join(s["name"] for s in filing["sections"])
            lines.append(
                f"{filing['form']} for {filing['report_date']}, filed {filing['filing_date']} "
                f"(sections: {sections}) [{filing['url']}]"
            )
        if facts := state.get("company_facts"):
            lines.append(f"XBRL fundamentals: {len(facts['metrics'])} metrics [SEC company facts]")
        if passages := state.get("retrieved"):
            cited = "\n".join(
                f'{n}. "{_excerpt(p["text"])}" ({p["form"]} for {p["report_date"]}, '
                f"{p['section_title']}) [{p['url']}]"
                for n, p in enumerate(passages, 1)
            )
            lines.append(f"Retrieved passages:\n{cited}")
    if errors:
        lines.append("Issues:\n" + "\n".join(f"- {e}" for e in errors))
    lines.append(f"_{DISCLAIMER}_")
    return {
        "final_report": "\n\n".join(lines),
        "sources": sorted(set(state.get("sources", []))),
        "status": status,
    }
