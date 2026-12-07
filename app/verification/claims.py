"""Deterministic check of a thesis, run before the LLM critic and not open to its judgement.

Every claim must cite evidence that exists. Figures reach the report through `{F3}`
placeholders, which Python fills in, so their value and unit are right by construction; what
is checked there is the period the sentence gives them and any unit typed around them. A number
typed into the text must match a cited figure or passage in value, unit and period.

Not checked: whether a figure or passage is about what the sentence says it is about, and
amounts written in words ("doubled", "two billion"). Those are the LLM critic's job.
"""

import re

from pydantic import BaseModel

from app.evidence.models import Figure
from app.evidence.wording import PLACEHOLDER, fill, wrong_direction
from app.llm.schemas import THESIS_SECTIONS, Claim, Thesis
from app.verification.numbers import (
    Number,
    match_figure,
    match_passage,
    parse_numbers,
    table_scale,
)
from app.verification.periods import (
    Named,
    clause_periods,
    figure_mismatch,
    passage_mismatch,
)


class ClaimIssue(BaseModel):
    section: str
    index: int  # position within the section; 0 for the headline
    problems: list[str]


def claims_of(thesis: Thesis) -> list[tuple[str, int, Claim]]:
    out = []
    for section in THESIS_SECTIONS:
        value = getattr(thesis, section)
        claims = [value] if isinstance(value, Claim) else value
        out += [(section, i, claim) for i, claim in enumerate(claims)]
    return out


def cited_ids(claim: Claim) -> list[str]:
    """The listed evidence plus any placeholder the list forgot, once each."""
    listed = [i.strip().strip("[]{}") for i in claim.evidence]
    return list(dict.fromkeys([*listed, *PLACEHOLDER.findall(claim.text)]))


# IDs tacked on after the sentence are citation marks, not places for a value.
_CITATION_TAIL = re.compile(rf"(?<=[.!?])(?:\s*{PLACEHOLDER.pattern})+\s*$")


def tidy(thesis: Thesis) -> Thesis:
    """Moves trailing citation marks out of each claim's text and into its evidence."""

    def clean(claim: Claim) -> Claim:
        text = _CITATION_TAIL.sub("", claim.text)
        return claim if text == claim.text else Claim(text=text, evidence=cited_ids(claim))

    return Thesis(
        **{
            section: clean(value) if isinstance(value, Claim) else [clean(c) for c in value]
            for section, value in ((s, getattr(thesis, s)) for s in THESIS_SECTIONS)
        }
    )


_UNIT_BEFORE = re.compile(r"(?:[$€£¥]|\b(?:USD|EUR) )\s?$")
_UNIT_AFTER = re.compile(
    r"\s*(?:%|(?:per ?cent|percentage[ -]points?|basis points|points?|thousand|million|billion"
    r"|trillion|bn|times|x|dollars)\b)"
)
_LOSS = re.compile(r"\b(?:loss(?:es)?|negative|outflow|deficit|used)\b", re.IGNORECASE)


def is_numeric(claim: Claim) -> bool:
    return bool(PLACEHOLDER.search(claim.text) or parse_numbers(claim.text))


def _added_units(text: str, figures: dict[str, Figure]) -> list[str]:
    """Placeholders given a unit by hand, which then prints twice or contradicts the figure's."""
    wrong = []
    for match in PLACEHOLDER.finditer(text):
        shares = figures[match[1]].unit == "shares"
        after = text[match.end() :]
        if (
            _UNIT_BEFORE.search(text[: match.start()])
            or _UNIT_AFTER.match(after)
            or (shares and re.match(r"\s*shares\b", after))
        ):
            wrong.append(match[1])
    return wrong


def _sign_problem(n: Number, figure: Figure, before: str, clause: str) -> str | None:
    if figure.unit in ("change", "points"):
        if word := wrong_direction(before, figure.value):
            return f'"{word}" for {figure.id}'
    elif figure.value < 0 and not (n.minus or _LOSS.search(clause)):
        return f"{figure.id} is negative"
    if n.minus and figure.value > 0:
        return f"{figure.id} is positive"
    return None


def _typed_number(
    n: Number,
    clause: str,
    named: Named,
    figures: list[Figure],
    passages: dict[str, dict],
    stated: list[Figure],
) -> str | None:
    """Why a number written into the clause is not supported by the cited evidence."""
    at = clause.find(n.written)
    before = clause[:at] if at >= 0 else ""
    reasons, unit_differs = [], False
    for figure in figures:
        found = match_figure(n, figure)
        unit_differs |= found == "other_unit"
        if found == "yes":
            if sign := _sign_problem(n, figure, before, clause):
                reasons.append(f"sign differs from the figure: {sign}")
            elif period := figure_mismatch(figure, named, stated):
                reasons.append(
                    f"period differs from the evidence: {n.written} is said to be {period}, "
                    f"but {figure.id} is for {figure.period}"
                )
            else:
                return None
        # "3 months" or "3 years" taken from the figure's own description
        if n.kind == "plain" and not n.scaled:
            described = parse_numbers(f"{figure.label}. {figure.period}")
            if any(d.value == n.value for d in described):
                return None
    for passage_id, passage in passages.items():
        text = passage["text"]
        found = match_passage(n, parse_numbers(text), table_scale(text))
        unit_differs |= found == "other_unit"
        if found == "yes":
            if period := passage_mismatch(named, text, passage["form"], passage["report_date"]):
                reasons.append(
                    f"period differs from the evidence: {n.written} is said to be {period}, "
                    f"which {passage_id} does not say"
                )
            else:
                return None
    if reasons:
        return reasons[0]
    if unit_differs:
        return f"unit or scale differs from the cited evidence: {n.written}"
    return f"numbers not found in the cited evidence: {n.written}"


def _number_problems(
    claim: Claim, figures: dict[str, Figure], passages: dict[str, dict]
) -> list[str]:
    ids = cited_ids(claim)
    cited = [figures[i] for i in ids if i in figures]
    quoted = {i: passages[i] for i in ids if i in passages}
    placed = set(PLACEHOLDER.findall(claim.text))
    written = parse_numbers(PLACEHOLDER.sub(" ", claim.text))
    stated = [
        f for f in cited if f.id in placed or any(match_figure(n, f) == "yes" for n in written)
    ]
    problems = []
    for part, named in clause_periods(claim.text):
        typed = PLACEHOLDER.sub(" ", part)
        for figure in (figures[i] for i in PLACEHOLDER.findall(part) if i in figures):
            if period := figure_mismatch(figure, named, stated):
                problems.append(
                    f"period differs from the evidence: {{{figure.id}}} is said to be {period}, "
                    f"but is for {figure.period}"
                )
        for n in parse_numbers(typed):
            if problem := _typed_number(n, typed, named, cited, quoted, stated):
                problems.append(problem)
    return list(dict.fromkeys(problems))


def _problems(claim: Claim, figures: dict[str, Figure], passages: dict[str, dict]) -> list[str]:
    if not claim.text.strip():
        return ["the claim is empty"]
    ids = cited_ids(claim)
    problems = []
    if not ids:
        problems.append("no evidence is cited")
    if unknown := [i for i in ids if i not in figures and i not in passages]:
        problems.append(f"unknown evidence: {', '.join(unknown)}")
    if wrong := [i for i in PLACEHOLDER.findall(claim.text) if i not in figures]:
        problems.append(f"placeholders must name figures, not: {', '.join(wrong)}")
    else:
        if contradictions := fill(claim.text, figures)[1]:
            problems.append(f"direction words contradict the figure: {', '.join(contradictions)}")
        if doubled := _added_units(claim.text, figures):
            problems.append(f"a unit was typed around a placeholder: {', '.join(doubled)}")

    text = PLACEHOLDER.sub(" ", claim.text)
    if "{" in text or "}" in text:
        problems.append("a placeholder is malformed")
    return [*problems, *_number_problems(claim, figures, passages)]


def check_thesis(
    thesis: Thesis, figures: dict[str, Figure], passages: dict[str, dict]
) -> list[ClaimIssue]:
    """`passages` maps passage IDs to passages: their text, form and report date."""
    return [
        ClaimIssue(section=section, index=index, problems=problems)
        for section, index, claim in claims_of(thesis)
        if (problems := _problems(claim, figures, passages))
    ]
