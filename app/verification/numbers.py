"""Reads the numbers written in a text, and compares one with a figure or a passage.

A typed number matches when value and unit agree: the evidence may be more precise (rounding to
the written digits is fine) and use another scale ("$109,158 million" is "$109.2 billion"), but a
percentage is not an amount, a percentage point is not a percentage, and a bare table cell only
has a scale when its passage states one.
"""

import re
from dataclasses import dataclass
from typing import Literal

from app.evidence.models import Figure

Kind = Literal["money", "percent", "points", "multiple", "shares", "plain"]
Match = Literal["yes", "other_unit", "no"]

_MONTH = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|"
    r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
DATES = re.compile(
    rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b{_MONTH}\.? \d{{1,2}}\b(?![.,]?\d|%)(?:,? (?:19|20)\d\d\b)?"
    rf"|\b\d{{1,2}} {_MONTH}\b(?:,? (?:19|20)\d\d\b)?"
)
_SCALES = {
    "thousand": 1e3,
    "million": 1e6,
    "billion": 1e9,
    "trillion": 1e12,
    "k": 1e3,
    "m": 1e6,
    "b": 1e9,
    "bn": 1e9,
    "t": 1e12,
}
# Digits that are part of a name (10-K, 52-week, A19, 5G, COVID-19) are not numbers.
_NUMBER = re.compile(
    r"(?<![A-Za-z0-9.,])(?<![A-Za-z]-)"
    r"(?P<digits>\d+(?:,\d{3})*(?:\.\d+)?)"
    r"(?:(?P<suffix>bn|[KMBT])(?![A-Za-z0-9])|[ -](?P<word>thousand|million|billion|trillion)\b)?"
    r"(?P<unit>\s*%|\s+per ?cent\b|[ -](?:percentage[ -])?points?\b|\s+basis points\b|\s*bps\b"
    r"|x(?![A-Za-z0-9])|\s+times\b|\s+shares\b)?"
    r"(?![A-Za-z0-9]|-[A-Za-z]|,\d{3})"
)
_YEAR = re.compile(r"(?:19|20)\d\d")
_CURRENCY = re.compile(r"(?:[$€£¥]|\b(?:USD|EUR|GBP|JPY|CHF|CAD|CNY))\s?\(?$")
# A hyphen in a range ("10%-12%") is not a minus sign.
_MINUS = re.compile(r"(?<![A-Za-z0-9%])[-−][$€£¥]?$")
_TABLE_SCALE = re.compile(
    r"(?:\([^()]{0,40}?|\b(?:dollars|amounts) )\bin (thousands|millions|billions)\b", re.IGNORECASE
)


@dataclass(frozen=True)
class Number:
    written: str  # as in the text, for messages
    value: float  # magnitude, scale and basis points applied
    tolerance: float  # half of the last written digit
    kind: Kind
    scaled: bool  # a scale was written
    symbol: str  # currency sign or code, if any
    minus: bool


def parse_numbers(text: str) -> list[Number]:
    """Every number in `text`, ignoring dates and bare years."""
    text = DATES.sub(" ", text)
    found = []
    for match in _NUMBER.finditer(text):
        digits, unit = match["digits"], (match["unit"] or "").strip(" -").lower()
        before = text[: match.start()]
        currency = _CURRENCY.search(before)
        scale_name = (match["suffix"] or match["word"] or "").lower()
        if _YEAR.fullmatch(digits) and not (currency or unit or scale_name):
            continue
        scale = _SCALES.get(scale_name, 1)
        kind: Kind = "money" if currency else "plain"
        if unit in ("%", "percent", "per cent"):
            kind = "percent"
        elif unit.endswith(("point", "points", "bps")):
            kind = "points"
            if unit in ("basis points", "bps"):
                scale = 0.01
        elif unit in ("x", "times"):
            kind = "multiple"
        elif unit == "shares":
            kind = "shares"
        decimals = len(digits.partition(".")[2])
        found.append(
            Number(
                written=match[0].strip(),
                value=float(digits.replace(",", "")) * scale,
                tolerance=0.5 * 10**-decimals * scale,
                kind=kind,
                scaled=bool(scale_name),
                symbol=currency[0].strip(" (") if currency else "",
                minus=bool(_MINUS.search(before)),
            )
        )
    return found


def redact(text: str) -> str:
    """`text` with its numbers blanked, keeping dates and years."""
    dates = [m.span() for m in DATES.finditer(text)]

    def blank(match: re.Match) -> str:
        bare_year = _YEAR.fullmatch(match[0])
        in_date = any(start <= match.start() < end for start, end in dates)
        return match[0] if bare_year or in_date else "[number]"

    return _NUMBER.sub(blank, text).replace("$[number]", "[number]")


def _close(written: Number, value: float) -> bool:
    return abs(written.value - value) <= written.tolerance + 1e-9 * max(1.0, value)


def match_figure(n: Number, figure: Figure) -> Match:
    """Magnitudes only: the direction is the caller's check."""
    value, units = abs(figure.value), False
    match figure.unit:
        case "money":
            units = n.kind == "money" or (n.kind == "plain" and n.scaled)
        case "per_share":
            units = n.kind in ("money", "plain") and not n.scaled
        case "shares":
            units = n.kind in ("shares", "plain")
        case "percent" | "change":
            value, units = value * 100, n.kind == "percent"
        case "points":
            value, units = value * 100, n.kind == "points"
        case "multiple":
            units = n.kind in ("multiple", "plain") and not n.scaled
        case "number":
            units = n.kind == "plain" and not n.scaled
    if n.symbol and figure.currency:
        units = units and n.symbol in (figure.currency, "$" if figure.currency == "USD" else "")
    if _close(n, value):
        return "yes" if units else "other_unit"
    return "no"


def table_scale(passage: str) -> float | None:
    """The scale a passage declares for its table cells, such as "(In millions)"."""
    found = _TABLE_SCALE.search(passage)
    return _SCALES[found[1].lower().rstrip("s")] if found else None


def match_passage(n: Number, evidence: list[Number], scale: float | None) -> Match:
    result: Match = "no"
    for e in evidence:
        # A cell may be in the table's unit, or not (per-share amounts, counts).
        cell = bool(scale) and not e.scaled and e.kind in ("money", "plain")
        values = [e.value, e.value * scale] if cell else [e.value]
        if n.kind == e.kind:
            units = not (n.symbol and e.symbol and n.symbol != e.symbol)
        elif n.kind == "money":
            units = e.kind == "plain" and (cell or (n.scaled and e.scaled))
        else:
            units = {n.kind, e.kind} in ({"plain", "shares"}, {"plain", "multiple"})
        if any(_close(n, value) for value in values):
            if units:
                return "yes"
            result = "other_unit"
        elif n.scaled != e.scaled and any(
            _close(n, e.value * factor) for factor in (1e3, 1e6, 1e9, 1e12, 1e-3, 1e-6, 1e-9)
        ):
            result = "other_unit"  # the same digits at a scale the passage does not give
    return result
