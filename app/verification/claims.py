"""Structural check of a thesis: every claim cites evidence that exists, and types no number
that its evidence does not contain.

Figures reach the report through `{F3}` placeholders, which Python fills in. A number typed
into the text instead must appear as written in a cited passage or figure, which rules out
the model's own arithmetic. Whether a number is used with the right unit and period is the
critic branch's number checker.
"""

import re

from pydantic import BaseModel

from app.evidence.models import Figure
from app.evidence.wording import PLACEHOLDER, fill
from app.llm.schemas import THESIS_SECTIONS, Claim, Thesis

_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
_DATES = re.compile(
    rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b{_MONTH}\.? \d{{1,2}}\b(?![.,]?\d|%)|\b\d{{1,2}} {_MONTH}\b"
)
# Digits that are part of a name (10-K, 52-week, A19, 5G, COVID-19) are not numbers.
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9.,])(?<![A-Za-z]-)"
    r"(\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:(?:bn|[KMBTx])(?![A-Za-z0-9]))?"
    r"(?![A-Za-z0-9]|-[A-Za-z]|,\d{3})"
)
_YEAR = re.compile(r"(?:19|20)\d\d")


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


def _numbers(text: str) -> list[tuple[str, float]]:
    """(as written, value) for each number, ignoring dates and bare years."""
    text = _DATES.sub(" ", text)
    found = []
    for match in _NUMBER.finditer(text):
        digits = match[1]
        money = text[: match.start()].endswith("$")
        percent = text[match.end() :].startswith(("%", " percent"))
        if _YEAR.fullmatch(digits) and not money and not percent:
            continue
        found.append((match[0], float(digits.replace(",", ""))))
    return found


def _problems(claim: Claim, figures: dict[str, Figure], passages: dict[str, str]) -> list[str]:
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
    elif contradictions := fill(claim.text, figures)[1]:
        problems.append(f"direction words contradict the figure: {', '.join(contradictions)}")

    text = PLACEHOLDER.sub(" ", claim.text)
    if "{" in text or "}" in text:
        problems.append("a placeholder is malformed")

    sources = [passages[i] for i in ids if i in passages]
    for figure in (figures[i] for i in ids if i in figures):
        sources += [figure.display, figure.label, figure.period]
    supported = {value for source in sources for _, value in _numbers(source)}
    if typed := [written for written, value in _numbers(text) if value not in supported]:
        problems.append(f"numbers not found in the cited evidence: {', '.join(typed)}")
    return problems


def check_thesis(
    thesis: Thesis, figures: dict[str, Figure], passages: dict[str, str]
) -> list[ClaimIssue]:
    """`passages` maps passage IDs to their text."""
    return [
        ClaimIssue(section=section, index=index, problems=problems)
        for section, index, claim in claims_of(thesis)
        if (problems := _problems(claim, figures, passages))
    ]
