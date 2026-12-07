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


def _add(errors: list[str], *new: str) -> list[str]:
    """A node that runs again must not report the same problem twice."""
    return list(dict.fromkeys([*errors, *new]))


def make_fetch_filings_node(provider: FilingsProvider):
    async def fetch_filings(state: ResearchState) -> dict:
        errors = state.get("errors", [])
        # On the critic's request there is a draft already: a failure now must not discard it.
        requested = bool(state.get("data_requests"))
        try:
            bundle = await provider.get_filings(state["ticker"])
        except (FilingsNotFound, UnsupportedFiler) as e:
            return {"errors": _add(errors, str(e))} | ({} if requested else {"status": "failed"})
        except FilingsError as e:
            return {"errors": _add(errors, f"filings unavailable: {e}")}
        sources = [*state.get("sources", []), *(f.url for f in bundle.filings)]
        update = {
            "filings": [f.model_dump(mode="json") for f in bundle.filings],
            "errors": _add(errors, *(f"filings: {w}" for w in bundle.warnings)),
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
        if requests := state.get("data_requests"):
            update = await _search_requested(retriever, ticker, indexed, requests, state, top_k)
            return update | {"errors": _add(errors, *problems, *update.pop("problems"))}
        try:
            # Without a share of its own, a newer 10-Q loses to the longer 10-K and the
            # latest quarter goes unexplained.
            queries = [_query(q) for q in state["plan"]]
            passages = await retriever.search(ticker, indexed, queries, top_k)
        except RetrievalError as e:
            passages = []
            problems.append(f"retrieval unavailable: {e}")
        return {
            "retrieved": [p.model_dump(mode="json") for p in passages],
            "errors": _add(errors, *problems),
        }

    return retrieve


def _query(question: dict) -> Query:
    # Results are discussed per period, so MD&A is searched in each filing (see above).
    return Query(
        text=question["text"],
        section=question["section"],
        each_filing=question["section"] == "mdna",
    )


async def _search_requested(
    retriever: Retriever,
    ticker: str,
    accessions: list[str],
    requests: list[dict],
    state: ResearchState,
    top_k: int,
) -> dict:
    """Appends up to `top_k` passages per request that are not already held.

    Existing passages keep their places: their IDs are positions, and the draft cites them.
    """
    passages = list(state.get("retrieved", []))
    held = {p["id"] for p in passages}
    searches = list(state.get("searches", []))
    problems = []
    for request in requests:
        query = _query({"text": request["question"], "section": request["section"]})
        try:
            # Search deeper than usual: the nearest matches may be the ones already held.
            hits = await retriever.search(ticker, accessions, [query], top_k * 3)
        except RetrievalError as e:
            problems.append(f"retrieval unavailable: {e}")
            hits = []
        new = [p for p in hits if p.id not in held][:top_k]
        held.update(p.id for p in new)
        passages += [p.model_dump(mode="json") for p in new]
        searches.append({"question": request["question"], "found": len(new)})
    return {
        "retrieved": passages,
        "searches": searches,
        "data_requests": [],
        "problems": problems,
    }
