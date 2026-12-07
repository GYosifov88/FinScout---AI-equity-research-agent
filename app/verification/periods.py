"""Whether the period a sentence names is the period of the evidence behind its number.

Only what a clause states is checked: years, dates and the kind of period ("quarter", "fiscal
2026"). "and" also ends a clause when there is a number on each side; the second then takes the
first's period unless it names its own. A clause that names no period passes, and so does one
that names several of which any fits, so two periods swapped inside one clause go unnoticed.
"""

import datetime as dt
import re
from dataclasses import dataclass

from app.evidence.models import Figure
from app.evidence.wording import PLACEHOLDER
from app.verification.numbers import DATES, parse_numbers

_CLAUSE_BREAK = re.compile(
    r";|(?<=[.!?])(?<!vs\.)(?<!U\.S\.)\s+(?=[A-Z{])|,?\s+\b(?:while|whereas|but|although|though)\b"
)
_YEAR = re.compile(
    r"(?<![\w$.,])(?:(?:fiscal(?: year)?|calendar) )?((?:19|20)\d\d)(?![\w%]|[.,]\d)"
    r"|\b(?:FY|fiscal )'?(\d\d)\b",
    re.IGNORECASE,
)
# "up from fiscal 2025" names the base of a comparison, not the period described.
_BASE = re.compile(
    r"\b(?:from|than|over|versus|vs\.?|since|against|compared (?:with|to))\s+"
    r"(?:(?:the|its) )?(?:(?:fiscal(?: year)?|FY) ?)?$",
    re.IGNORECASE,
)
# In "the third quarter of fiscal 2026" the fiscal year does not make the period annual.
_PART_OF_YEAR = re.compile(
    r"\b(quarter|half|months|date|end|start|beginning) (?:of|in) (?:the )?(?:fiscal(?: year)?|FY)"
    r"(?: ?'?\d{2,4})?"
    r"|\b(?:fiscal|FY) ?\d{2,4}(?='?s? (?:(?:first|second|third|fourth) )?(?:quarter|half))",
    re.IGNORECASE,
)
_KINDS = {
    "quarter": r"\bquarter(?:ly)?\b(?! of (?:its|the|all|total|revenue|sales))"
    r"|\bthree months ended\b|\bQ[1-4]\b",
    "ytd": r"\byear[- ]to[- ]date\b|\b(?:six|nine|6|9) months\b|\bfirst half\b",
    "annual": r"\bfull[- ]year\b|\bfiscal year\b(?![- ]end)|\bannual\b(?! (?:report|meeting))"
    r"|\bfiscal (?:19|20)\d\d\b|\bFY ?'?\d\d",
    "ttm": r"\btrailing[- ](?:twelve|12)[- ]months?\b|\bTTM\b",
}
_PERIOD_KINDS = {
    "fiscal year ended": "annual",
    "quarter ended": "quarter",
    "months ended": "ytd",
    "trailing twelve months": "ttm",
}


@dataclass(frozen=True)
class Mention:
    year: int | None  # None when a full date was written
    date: dt.date | None
    base: bool
    written: str


@dataclass(frozen=True)
class Named:
    """The periods one clause states."""

    mentions: list[Mention]
    kinds: set[str]


def clauses(text: str) -> list[str]:
    return [c for c in _CLAUSE_BREAK.split(text) if c.strip()]


def _has_number(text: str) -> bool:
    return bool(PLACEHOLDER.search(text) or parse_numbers(text))


def _split_at_and(clause: str) -> list[str]:
    parts, start = [], 0
    for match in re.finditer(r",?\s+and\s+", clause):
        if _has_number(clause[start : match.start()]) and _has_number(clause[match.end() :]):
            parts.append(clause[start : match.start()])
            start = match.end()
    return [*parts, clause[start:]]


def clause_periods(text: str) -> list[tuple[str, Named]]:
    """Each part of the text that holds numbers, with the periods stated for it."""
    out = []
    for clause in clauses(text):
        before = Named([], set())
        for part in _split_at_and(clause):
            named = named_periods(PLACEHOLDER.sub(" ", part))
            if named.mentions or named.kinds:
                before = named
            out.append((part, before))
    return out


def _date(written: str) -> dt.date | None:
    plain = written.replace(",", "").replace(".", "")
    for layout in ("%Y-%m-%d", "%B %d %Y", "%b %d %Y", "%d %B %Y", "%d %b %Y"):
        try:
            return dt.datetime.strptime(plain, layout).date()
        except ValueError:
            continue
    return None  # a day without a year


def named_periods(clause: str) -> Named:
    mentions = []

    def take_date(match: re.Match) -> str:
        if day := _date(match[0]):
            base = bool(_BASE.search(match.string[: match.start()]))
            mentions.append(Mention(None, day, base, match[0]))
        return " "

    rest = DATES.sub(take_date, clause)
    for match in _YEAR.finditer(rest):
        year = int(match[1]) if match[1] else 2000 + int(match[2])
        base = bool(_BASE.search(rest[: match.start()]))
        mentions.append(Mention(year, None, base, match[0]))
    stripped = _PART_OF_YEAR.sub(lambda m: m[1] or " ", clause)
    kinds = {kind for kind, p in _KINDS.items() if re.search(p, stripped, re.IGNORECASE)}
    return Named(mentions, kinds)


def _years(day: dt.date, kind: str | None) -> set[int]:
    """The years a period ending on `day` can be called by."""
    if kind == "annual":  # years ending in January or February are often named for the one before
        return {day.year, day.year - 1} if day.month <= 2 else {day.year}
    if kind in ("quarter", "ytd", "instant"):  # an interim date may belong to the next fiscal year
        return {day.year, day.year + 1}
    return {day.year}


def _fits(mention: Mention, days: list[dt.date], kind: str | None) -> bool:
    if mention.date:
        return mention.date in days
    return any(mention.year in _years(day, kind) for day in days)


def _dates_in(text: str) -> list[dt.date]:
    return [dt.date.fromisoformat(d) for d in re.findall(r"\d{4}-\d{2}-\d{2}", text)]


def _figure_kind(period: str) -> str | None:
    first = period.split(" vs ")[0].split(";")[0]
    for marker, kind in _PERIOD_KINDS.items():
        if marker in first:
            return kind
    return "instant" if re.search(r"\d to \d|^as of ", first) else None


def is_current_value(figure: Figure) -> bool:
    """A price or market value of today, which a sentence about a past year may sit beside."""
    return "Yahoo Finance on" in figure.period or (
        figure.currency is not None and figure.unit == "per_share" and "as of" in figure.period
    )


def figure_mismatch(figure: Figure, named: Named, stated: list[Figure]) -> str | None:
    """What the clause states that the figure's period contradicts. `stated` are the figures
    whose values the claim writes.

    A multi-year growth rate ("a year") and a current market value say their own period, so a
    year or kind that another stated figure accounts for is not held against them.
    """
    kind = _figure_kind(figure.period)
    others = [o for o in stated if o.id != figure.id]
    multi_year = figure.style == "annual"
    kinds = named.kinds
    if multi_year:
        kinds = kinds - {_figure_kind(o.period) for o in others}
    if kind in ("annual", "quarter", "ytd", "ttm") and kinds and kind not in kinds:
        return " and ".join(sorted(kinds))

    mentions = named.mentions
    if multi_year or is_current_value(figure):
        mentions = [m for m in mentions if not any(_covers(o, m) for o in others)]
    if not mentions:
        return None
    current, _, base = figure.period.partition(" vs ")
    if base:
        subjects = [m for m in mentions if not m.base]
        fits = (
            any(_fits(m, _dates_in(current), kind) for m in subjects)
            if subjects
            else any(_covers(figure, m) for m in mentions)
        )
    else:
        fits = any(_covers(figure, m) for m in mentions)
    return None if fits else ", ".join(m.written for m in mentions)


def _covers(figure: Figure, mention: Mention) -> bool:
    """Any date of the figure's period, including a comparison base and the years of a span."""
    days = _dates_in(figure.period)
    if not days:
        return False
    if " to " in figure.period and mention.year and days[0].year <= mention.year <= days[-1].year:
        return True
    return _fits(mention, days, _figure_kind(figure.period))


def passage_mismatch(named: Named, text: str, form: str, report_date: str) -> str | None:
    day = dt.date.fromisoformat(report_date)
    kind = "annual" if form.startswith("10-K") else "quarter"
    if "quarter" in named.kinds and kind == "annual":
        if not re.search(r"quarter|three months", text, re.IGNORECASE):
            return "quarter"
    if "annual" in named.kinds and kind == "quarter":
        if not re.search(r"year|annual|fiscal \d{4}", text, re.IGNORECASE):
            return "annual"

    def fits(mention: Mention) -> bool:
        if _fits(mention, [day], kind):
            return True
        if mention.date:
            return mention.date in [_date(m) for m in DATES.findall(text)]
        return bool(re.search(rf"(?<![\d.,]){mention.year}(?![\d,])", text))

    if named.mentions and not any(fits(m) for m in named.mentions):
        return ", ".join(m.written for m in named.mentions)
    return None
