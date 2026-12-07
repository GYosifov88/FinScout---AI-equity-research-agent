"""Critic node: the deterministic number check, then the LLM's review, then where to go next.

The two results are only ever added together: whatever the number check rejects stays rejected,
however the model rates the draft.

Only a substantive problem costs a revision: a claim the number check rejects, or one the model
finds unsupported, overclaimed or advice. Coverage gaps and requests for more evidence are
listed in the report as open issues. When a revision happens anyway, it is given them too, and
the requested evidence is searched for first.
"""

from dataclasses import asdict

from app.evidence.models import Figure
from app.evidence.wording import PLACEHOLDER, fill
from app.graph.analyst import build_prompt, passage_ids
from app.graph.state import ResearchState
from app.llm.prompts import load_prompt
from app.llm.schemas import Critique, Thesis
from app.llm.structured import LLMError, StructuredLLM
from app.verification.claims import ClaimIssue, check_thesis, cited_ids, claims_of

MAX_DATA_REQUESTS = 3


def _reads(text: str, figures: dict[str, Figure]) -> str:
    if any(i not in figures for i in PLACEHOLDER.findall(text)):
        return text
    return fill(text, figures)[0]


def build_critic_prompt(
    state: ResearchState,
    thesis: Thesis,
    figures: dict[str, Figure],
    issues: list[ClaimIssue],
) -> str:
    parts = [build_prompt(state, list(figures.values()), passage_ids(state))]
    claims = "\n".join(
        f"{section}.{index} [{', '.join(cited_ids(claim))}]\n"
        f"  text: {claim.text}\n  reads: {_reads(claim.text, figures)}"
        for section, index, claim in claims_of(thesis)
    )
    parts.append(f"## Draft thesis\n{claims}")
    if issues:
        found = "\n".join(f"- {i.section}.{i.index}: {'; '.join(i.problems)}" for i in issues)
        parts.append(f"## Already rejected by the automatic check\n{found}")
    if searches := state.get("searches"):
        done = "\n".join(f"- {s['question']} ({s['found']} new passages)" for s in searches)
        parts.append(f"## Already searched on request\n{done}")
    return "\n\n".join(parts)


def _route(
    issues: list[ClaimIssue], review: Critique | None, revisions: int, max_revisions: int
) -> str:
    substantive = bool(issues) or bool(review and review.claim_issues)
    if not substantive or revisions >= max_revisions:
        return "finalize"
    return "fetch_filings" if review and review.data_requests else "analyst"


def make_critic_node(llm: StructuredLLM, max_revisions: int):
    async def critic(state: ResearchState) -> dict:
        usage = state.get("usage", [])
        revisions = state.get("revision_count", 0)
        thesis = Thesis.model_validate(state["draft"])
        figures = {f["id"]: Figure.model_validate(f) for f in state.get("figures", [])}

        issues = check_thesis(thesis, figures, passage_ids(state))  # first, and final

        review, error, spent = None, None, None
        try:
            result = await llm.generate(
                Critique,
                load_prompt("critic"),
                build_critic_prompt(state, thesis, figures, issues),
            )
            review, spent = result.output, result.usage
        except LLMError as e:
            error, spent = str(e), e.usage
        if spent:
            usage = [*usage, {"node": "critic", **asdict(spent)}]

        if review:
            review.data_requests = review.data_requests[:MAX_DATA_REQUESTS]
        route = _route(issues, review, revisions, max_revisions)
        passed = bool(review and not issues and not review.claim_issues)
        listed = review.model_dump() if review else {}
        return {
            "draft_issues": [i.model_dump() for i in issues],
            "critique": {
                "claim_issues": [],
                "coverage_gaps": [],
                "data_requests": [],
                **listed,
                "confidence": min(max(review.confidence, 0.0), 1.0) if review else None,
                "verdict": "pass" if passed else "fail",
                "error": error,
                "route": route,
            },
            "revision_count": revisions + (route != "finalize"),
            "data_requests": listed.get("data_requests", []) if route == "fetch_filings" else [],
            "usage": usage,
        }

    return critic
