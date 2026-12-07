"""Analyst node: computes the figures, asks for a cited thesis and checks its evidence."""

from dataclasses import asdict

from app.evidence.figures import build_figures
from app.evidence.models import Figure
from app.graph.state import ResearchState
from app.llm.prompts import load_prompt
from app.llm.schemas import Thesis
from app.llm.structured import LLMError, StructuredLLM
from app.tools.filings import CompanyFacts
from app.tools.market import MarketSnapshot
from app.verification.claims import check_thesis, tidy


def passage_ids(state: ResearchState) -> dict[str, dict]:
    return {f"P{n}": p for n, p in enumerate(state.get("retrieved", []), 1)}


def _passage_block(passage_id: str, passage: dict) -> str:
    # Filing text cannot close its own block.
    text = passage["text"].replace("</passage", "< /passage")
    return (
        f'<passage id="{passage_id}" source="{passage["form"]} for the period ended '
        f'{passage["report_date"]}, {passage["section_title"]}">\n{text}\n</passage>'
    )


def build_prompt(state: ResearchState, figures: list[Figure], passages: dict[str, dict]) -> str:
    market = state.get("market_data", {})
    company = " | ".join(
        str(v)
        for v in (state["ticker"], market.get("name"), market.get("sector"), market.get("industry"))
        if v
    )
    parts = [f"Company: {company}", f"Report date: {state.get('as_of_date')}"]
    if errors := state.get("errors"):
        parts.append("Known gaps in the data:\n" + "\n".join(f"- {e}" for e in errors))
    parts.append(
        "Questions the research set out to answer:\n"
        + "\n".join(f"- {q['text']}" for q in state.get("plan", []))
    )
    if figures:
        rows = "\n".join(
            f"{f.id} | {f.label} | {f.period} | {f.words or f.display}" for f in figures
        )
        parts.append(f"## Figures (ID | what | period | prints as)\n{rows}")
    else:
        parts.append("## Figures\nNone are available.")
    blocks = "\n\n".join(_passage_block(i, p) for i, p in passages.items())
    parts.append(f"## Passages\n{blocks or 'None are available.'}")
    return "\n\n".join(parts)


def make_analyst_node(llm: StructuredLLM):
    async def analyst(state: ResearchState) -> dict:
        errors = state.get("errors", [])
        usage = state.get("usage", [])
        market = state.get("market_data")
        facts = state.get("company_facts")
        figures = build_figures(
            MarketSnapshot.model_validate(market) if market else None,
            CompanyFacts.model_validate(facts) if facts else None,
        )
        passages = passage_ids(state)
        dumped = [f.model_dump(mode="json") for f in figures]
        if not figures and not passages:
            return {"status": "failed", "errors": [*errors, "no evidence to analyse"]}
        try:
            result = await llm.generate(
                Thesis, load_prompt("analyst"), build_prompt(state, figures, passages)
            )
        except LLMError as e:
            if e.usage:
                usage = [*usage, {"node": "analyst", **asdict(e.usage)}]
            return {
                "figures": dumped,
                "usage": usage,
                "status": "failed",
                "errors": [*errors, f"analyst unavailable: {e}"],
            }
        thesis = tidy(result.output)
        issues = check_thesis(
            thesis,
            {f.id: f for f in figures},
            {i: p["text"] for i, p in passages.items()},
        )
        return {
            "figures": dumped,
            "draft": thesis.model_dump(),
            "draft_issues": [i.model_dump() for i in issues],
            "usage": [*usage, {"node": "analyst", **asdict(result.usage)}],
        }

    return analyst
