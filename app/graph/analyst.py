"""Analyst node: computes the figures and asks for a cited thesis, or for a revision of it."""

import re
from dataclasses import asdict

from app.evidence.figures import build_figures
from app.evidence.models import Figure
from app.graph.state import ResearchState
from app.llm.prompts import load_prompt
from app.llm.schemas import Thesis
from app.llm.structured import LLMError, StructuredLLM
from app.tools.filings import CompanyFacts
from app.tools.market import MarketSnapshot
from app.verification.claims import cited_ids, claims_of, tidy

# Any spelling of a passage tag, opening or closing: "</PASSAGE", "< / passage", "<Passage".
_PASSAGE_TAG = re.compile(r"<(?=\s*/?\s*passage)", re.IGNORECASE)


def quote_passage_text(text: str) -> str:
    """Filing text can neither close its own block nor open one that looks like evidence."""
    return _PASSAGE_TAG.sub("&lt;", text)


def passage_ids(state: ResearchState) -> dict[str, dict]:
    return {f"P{n}": p for n, p in enumerate(state.get("retrieved", []), 1)}


def _passage_block(passage_id: str, passage: dict) -> str:
    text = quote_passage_text(passage["text"])
    return (
        f'<passage id="{passage_id}" source="{passage["form"]} for the period ended '
        f'{passage["report_date"]}, {passage["section_title"]}">\n{text}\n</passage>'
    )


def _prints_as(figure: Figure) -> str:
    if figure.noun:
        return f"{figure.words} (as {{{figure.id}:noun}}: {figure.noun})"
    return figure.words or figure.display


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
        rows = "\n".join(f"{f.id} | {f.label} | {f.period} | {_prints_as(f)}" for f in figures)
        parts.append(f"## Figures (ID | what | period | prints as)\n{rows}")
    else:
        parts.append("## Figures\nNone are available.")
    blocks = "\n\n".join(_passage_block(i, p) for i, p in passages.items())
    parts.append(f"## Passages\n{blocks or 'None are available.'}")
    return "\n\n".join(parts)


def revision_notes(state: ResearchState) -> str:
    """The previous draft and everything the number check and the critic found wrong with it."""
    thesis = Thesis.model_validate(state["draft"])
    claims = "\n".join(
        f"{section}.{index} [{', '.join(cited_ids(claim))}]: {claim.text}"
        for section, index, claim in claims_of(thesis)
    )
    critique = state.get("critique", {})
    problems = [
        f"{i['section']}.{i['index']} (automatic check): {'; '.join(i['problems'])}"
        for i in state.get("draft_issues", [])
    ]
    problems += [
        f"{i['claim']} ({i['problem']}): {i['fix']}" for i in critique.get("claim_issues", [])
    ]
    problems += [f"missing from the thesis: {gap}" for gap in critique.get("coverage_gaps", [])]
    searched = [f"{s['question']}: {s['found']} new passages" for s in state.get("searches", [])]
    parts = [f"## Your previous draft\n{claims}"]
    parts.append("## What to fix\n" + "\n".join(f"- {p}" for p in problems or ["see below"]))
    if searched:
        parts.append(
            "## Searched for on the reviewer's request\n" + "\n".join(f"- {s}" for s in searched)
        )
    return "\n\n".join(parts)


def make_analyst_node(llm: StructuredLLM, revision_llm: StructuredLLM):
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
        revising = state.get("revision_count", 0) > 0 and "draft" in state
        prompt = build_prompt(state, figures, passages)
        if revising:
            prompt = f"{prompt}\n\n{revision_notes(state)}"
        try:
            model = revision_llm if revising else llm
            result = await model.generate(Thesis, load_prompt("analyst"), prompt)
        except LLMError as e:
            if e.usage:
                usage = [*usage, {"node": "analyst", **asdict(e.usage)}]
            if revising:  # the reviewed draft is still there to publish, minus what failed
                return {
                    "usage": usage,
                    "revision_failed": True,
                    "errors": [*errors, f"revision unavailable: {e}"],
                }
            return {
                "figures": dumped,
                "usage": usage,
                "status": "failed",
                "errors": [*errors, f"analyst unavailable: {e}"],
            }
        return {
            "figures": dumped,
            "draft": tidy(result.output).model_dump(),
            "usage": [*usage, {"node": "analyst", **asdict(result.usage)}],
        }

    return analyst
