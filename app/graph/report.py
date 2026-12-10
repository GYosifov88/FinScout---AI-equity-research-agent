"""Finalize node: renders the reviewed thesis as a cited Markdown report.

A draft can arrive here still failing (the revision limit, or a revision that did not happen).
Claims the number check rejects are left out, and so are numeric claims the critic disputes.
Disputed claims without a number stay, marked. Everything open is listed under Issues.

Coverage gaps and unmet evidence requests are listed there too, but on their own leave the report
`completed`. Anything else listed makes it `completed_with_warnings`: a claim removed or disputed,
data that could not be had, or a review or revision that did not happen.

Two shorter forms go to chat: the summary (headline, confidence, top risk, latest filing) for
the digest, and the thesis (every section, without the evidence appendix) for a reply on demand.
Both are taken from the claims the report keeps, so nothing removed from the report can reach them.
"""

import re
from collections import Counter

from app.evidence.models import Figure
from app.evidence.wording import PLACEHOLDER, fill
from app.graph.analyst import passage_ids
from app.graph.state import ResearchState
from app.llm.schemas import THESIS_SECTIONS, Claim, Thesis
from app.verification.claims import cited_ids, claims_of, is_numeric
from app.verification.numbers import redact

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
    text, _ = fill(claim.text.strip(), figures)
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


def _comment(text: str, figures: dict[str, Figure]) -> str:
    """The reviewer's text without the numbers it typed, and with its placeholders filled.

    Not `fill`, which may rewrite the words before a placeholder: here they can be the point
    ("do not say grew {F3}").
    """

    def value(match: re.Match) -> str:
        if not (figure := figures.get(match[1])):
            return match[1]  # a passage, or no such figure: the bare ID
        noun = figure.noun if match[0].rstrip("} ").endswith("noun") else None
        return noun or figure.words or figure.display

    return PLACEHOLDER.sub(value, redact(text))


def _gaps(critique: dict, figures: dict[str, Figure]) -> list[str]:
    """What the report does not cover."""
    points = [f"not covered: {_comment(gap, figures)}" for gap in critique.get("coverage_gaps", [])]
    points += [
        f"further evidence wanted: {_comment(r['question'], figures)}"
        for r in critique.get("data_requests", [])
    ]
    return points


def _sentence(claim: Claim, marked: set[int], figures: dict[str, Figure]) -> str:
    """For chat: no evidence IDs, since the appendix they point to is not sent."""
    text, _ = fill(claim.text.strip(), figures)
    return f"{text} (disputed)" if id(claim) in marked else text


def _warnings(flagged: Counter[tuple[str, str]]) -> list[str]:
    """One short line per section and kind of problem: claims removed or disputed, nothing else."""
    return [
        f"{HEADINGS.get(section, 'Headline')}: {n} claim{'s' if n > 1 else ''} {what}"
        for (section, what), n in flagged.items()
    ]


def _thesis_body(
    kept: dict[str, list[Claim]],
    marked: set[int],
    figures: dict[str, Figure],
    flagged: Counter[tuple[str, str]],
) -> dict:
    """Every section in report order; one with no supported claims has an empty list."""
    headline = [_sentence(c, marked, figures) for c in kept["headline"]]
    return {
        "headline": headline[0] if headline else None,
        "sections": [
            {"title": title, "claims": [_sentence(c, marked, figures) for c in kept[section]]}
            for section, title in HEADINGS.items()
        ],
        "warnings": _warnings(flagged),
    }


def _summary(
    state: ResearchState,
    kept: dict[str, list[Claim]],
    marked: set[int],
    figures: dict[str, Figure],
) -> dict:
    """The headline and one risk, preferably an undisputed one."""

    def sentence(claims: list[Claim]) -> str | None:
        if not claims:
            return None
        claim = next((c for c in claims if id(c) not in marked), claims[0])
        return _sentence(claim, marked, figures)

    filings = state.get("filings", [])
    latest = max(filings, key=lambda f: f["report_date"], default=None)
    return {
        "headline": sentence(kept["headline"]),
        "confidence": state.get("critique", {}).get("confidence"),
        "top_risk": sentence(kept["risks"]),
        "filing_url": latest["url"] if latest else None,
    }


def _thesis_blocks(
    state: ResearchState,
) -> tuple[list[str], list[str], list[str], dict]:
    """The report body, the problems with it, its coverage gaps and its chat forms."""
    thesis = Thesis.model_validate(state["draft"])
    figures = {f["id"]: Figure.model_validate(f) for f in state.get("figures", [])}
    rejected = {(i["section"], i["index"]): i["problems"] for i in state.get("draft_issues", [])}
    critique = state.get("critique", {})
    disputed: dict[str, list[dict]] = {}
    for issue in critique.get("claim_issues", []):
        disputed.setdefault(issue["claim"].strip(), []).append(issue)

    kept: dict[str, list[Claim]] = {section: [] for section in THESIS_SECTIONS}
    marked: set[int] = set()
    flagged: Counter[tuple[str, str]] = Counter()  # (section, what happened to a claim)
    issues = []
    for section, index, claim in claims_of(thesis):
        reviews = disputed.pop(f"{section}.{index}", [])
        verdicts = ", ".join(dict.fromkeys(r["problem"] for r in reviews))
        if problems := rejected.get((section, index)):
            kinds = "; ".join(p.split(":")[0] for p in problems)  # without the unverified values
            issues.append(f"removed a {section} claim that failed the evidence check: {kinds}")
            flagged[section, "removed (failed the evidence check)"] += 1
            continue
        if reviews and is_numeric(claim):
            issues.append(f"removed a {section} claim with a number the review found {verdicts}")
            flagged[section, f"removed ({verdicts})"] += 1
            continue
        kept[section].append(claim)
        if reviews:
            marked.add(id(claim))
            flagged[section, f"disputed ({verdicts})"] += 1
            fixes = " ".join(_comment(r["fix"], figures) for r in reviews)
            issues.append(
                f'disputed {section} claim "{_excerpt(claim.text, 60)}" ({verdicts}): {fixes}'
            )
    # Comments the critic did not tie to a claim that exists.
    issues += [
        f"review: {_comment(r['fix'], figures)}" for reviews in disputed.values() for r in reviews
    ]
    if error := critique.get("error"):
        issues.append(f"critic unavailable, support and coverage were not checked: {error}")
    gaps = _gaps(critique, figures)
    if not any(kept.values()):
        return [], issues, gaps, {}

    def render(claim: Claim) -> str:
        note = " _(disputed, see Issues)_" if id(claim) in marked else ""
        return _render(claim, figures) + note

    blocks = [f"**{render(c)}**" for c in kept["headline"]]
    for section, heading in HEADINGS.items():
        bullets = "\n".join(f"- {render(c)}" for c in kept[section])
        blocks.append(f"## {heading}\n{bullets or '_No supported claims._'}")

    urls: list[str] = []
    cited = {i for claims in kept.values() for c in claims for i in cited_ids(c)}
    lines = _evidence_lines(cited, figures, passage_ids(state), urls)
    blocks.append("## Evidence\n" + "\n".join(lines))
    blocks.append("## Sources\n" + "\n".join(f"- S{n}: {u}" for n, u in enumerate(urls, 1)))
    chat = {
        "summary": _summary(state, kept, marked, figures),
        "thesis": _thesis_body(kept, marked, figures, flagged),
    }
    return blocks, issues, gaps, chat


def finalize(state: ResearchState) -> dict:
    ticker = state["ticker"]
    errors = state.get("errors", [])
    body, gaps, chat = [], [], {}
    if state.get("status") != "failed" and state.get("draft"):
        body, issues, gaps, chat = _thesis_blocks(state)
        errors = [*errors, *issues]

    if body:
        status = "completed_with_warnings" if errors else "completed"
        name = state.get("market_data", {}).get("name")
        title = f"# {ticker}: {name}" if name else f"# {ticker}"
        lines = [title, f"_As of {state.get('as_of_date')}_", *body]
    else:
        status = "failed"
        lines = [f"# {ticker}: research not completed"]
    errors = [*errors, *gaps]  # listed like the rest, after the status is decided
    if errors:
        lines.append("## Issues\n" + "\n".join(f"- {e}" for e in errors))
    lines.append(f"_{DISCLAIMER}_")
    return {
        "final_report": "\n\n".join(lines),
        "sources": sorted(set(state.get("sources", []))),
        "status": status,
        "errors": errors,
        "summary": chat.get("summary"),
        "thesis": chat.get("thesis"),
    }
