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
            # Results are discussed per period: without a share of its own, a newer 10-Q
            # loses to the longer 10-K and the latest quarter goes unexplained.
            queries = [
                Query.model_validate(q | {"each_filing": q["section"] == "mdna"})
                for q in state["plan"]
            ]
            passages = await retriever.search(ticker, indexed, queries, top_k)
        except RetrievalError as e:
            passages = []
            problems.append(f"retrieval unavailable: {e}")
        return {
            "retrieved": [p.model_dump(mode="json") for p in passages],
            "errors": [*errors, *problems],
        }

    return retrieve
