"""Finalize node: renders the checked thesis as a cited Markdown report."""

from app.evidence.models import Figure
from app.graph.analyst import passage_ids
from app.graph.state import ResearchState
from app.llm.schemas import THESIS_SECTIONS, Claim, Thesis
from app.verification.claims import PLACEHOLDER, cited_ids, claims_of

DISCLAIMER = "Educational, not financial advice."

HEADINGS = {
    "business": "What the company does",
    "trend": "Recent trend",
    "bull": "Bull case",
    "bear": "Bear case",
    "risks": "Key risks",
    "valuation": "Valuation in context",
}


def _excerpt(text: str, limit: int = 200) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else f"{flat[:limit].rsplit(' ', 1)[0]}..."


def _render(claim: Claim, figures: dict[str, Figure]) -> str:
    text = PLACEHOLDER.sub(lambda m: figures[m[1]].display, claim.text.strip())
    return f"{text} [{', '.join(cited_ids(claim))}]"


def _evidence_lines(
    cited: set[str], figures: dict[str, Figure], passages: dict[str, dict], urls: list[str]
) -> list[str]:
    """One line per cited ID, plus the inputs of any computed figure cited."""
    pending = [i for i in cited if i in figures]
    while pending:
        for source in figures[pending.pop()].inputs:
            if source not in cited:
                cited.add(source)
                pending.append(source)

    def reference(url: str) -> str:
        if url not in urls:
            urls.append(url)
        return f"S{urls.index(url) + 1}"

    lines = []
    for figure_id, f in figures.items():
        if figure_id in cited:
            computed = f", computed from {', '.join(f.inputs)}" if f.inputs else ""
            lines.append(
                f"- {figure_id}: {f.label}, {f.period}: {f.display}{computed} "
                f"({reference(f.source_url)})"
            )
    for passage_id, p in passages.items():
        if passage_id in cited:
            lines.append(
                f"- {passage_id}: {p['form']} for {p['report_date']}, {p['section_title']}: "
                f'"{_excerpt(p["text"])}" ({reference(p["url"])})'
            )
    return lines


def _thesis_blocks(state: ResearchState) -> tuple[list[str], list[str]]:
    """The report body, and what had to be left out of it."""
    thesis = Thesis.model_validate(state["draft"])
    figures = {f["id"]: Figure.model_validate(f) for f in state.get("figures", [])}
    rejected = {(i["section"], i["index"]): i["problems"] for i in state.get("draft_issues", [])}
    kept: dict[str, list[Claim]] = {section: [] for section in THESIS_SECTIONS}
    removed = []
    for section, index, claim in claims_of(thesis):
        if problems := rejected.get((section, index)):
            kinds = "; ".join(p.split(":")[0] for p in problems)  # without the unverified values
            removed.append(f"removed a {section} claim that failed the evidence check: {kinds}")
        else:
            kept[section].append(claim)
    if not any(kept.values()):
        return [], removed

    blocks = [f"**{_render(c, figures)}**" for c in kept["headline"]]
    for section, heading in HEADINGS.items():
        bullets = "\n".join(f"- {_render(c, figures)}" for c in kept[section])
        blocks.append(f"## {heading}\n{bullets or '_No supported claims._'}")

    urls: list[str] = []
    cited = {i for claims in kept.values() for c in claims for i in cited_ids(c)}
    lines = _evidence_lines(cited, figures, passage_ids(state), urls)
    blocks.append("## Evidence\n" + "\n".join(lines))
    blocks.append("## Sources\n" + "\n".join(f"- S{n}: {u}" for n, u in enumerate(urls, 1)))
    return blocks, removed


def finalize(state: ResearchState) -> dict:
    ticker = state["ticker"]
    errors = state.get("errors", [])
    body: list[str] = []
    if state.get("status") != "failed" and state.get("draft"):
        body, removed = _thesis_blocks(state)
        errors = [*errors, *removed]

    if body:
        status = "completed_with_warnings" if errors else "completed"
        name = state.get("market_data", {}).get("name")
        title = f"# {ticker}: {name}" if name else f"# {ticker}"
        lines = [title, f"_As of {state.get('as_of_date')}_", *body]
    else:
        status = "failed"
        lines = [f"# {ticker}: research not completed"]
    if errors:
        lines.append("## Issues\n" + "\n".join(f"- {e}" for e in errors))
    lines.append(f"_{DISCLAIMER}_")
    return {
        "final_report": "\n\n".join(lines),
        "sources": sorted(set(state.get("sources", []))),
        "status": status,
        "errors": errors,
    }
