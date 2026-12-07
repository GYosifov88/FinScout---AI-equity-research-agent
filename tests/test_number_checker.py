"""Value, unit and period of every number, against the evidence it cites."""

import pytest

from app.evidence.models import Figure, format_value
from app.llm.schemas import Claim, Thesis
from app.verification.claims import check_thesis
from app.verification.numbers import parse_numbers, redact


def figure(figure_id, label, period, value, unit, currency=None, style=None) -> Figure:
    return Figure(
        id=figure_id,
        label=label,
        period=period,
        value=value,
        unit=unit,
        currency=currency,
        display=format_value(value, unit, currency),
        source_url="u",
        style=style,
    )


FY26, FY25 = "fiscal year ended 2026-09-26", "fiscal year ended 2025-09-27"
Q3 = "quarter ended 2026-06-27"
FIGURES = {
    f.id: f
    for f in (
        figure("F1", "Revenue", FY26, 478_834e6, "money", "USD"),
        figure("F2", "Revenue", FY25, 416_161e6, "money", "USD"),
        figure("F3", "Revenue, change", f"{FY26} vs {FY25}", 0.1506, "change"),
        figure("F4", "Revenue", Q3, 109_400e6, "money", "USD"),
        figure("F5", "Gross margin", FY26, 0.4876, "percent"),
        figure("F6", "Gross margin, change", f"{FY26} vs {FY25}", 0.0185, "points"),
        figure("F7", "Trailing price/earnings", "Yahoo Finance on 2026-12-03", 38.42, "multiple"),
        figure("F8", "Net income", FY26, -11_400e6, "money", "USD"),
        figure("F9", "Diluted share count", FY26, 15_000e6, "shares"),
        figure("F10", "Cash and equivalents", "as of 2026-06-27", 36_300e6, "money", "USD"),
    )
}
PASSAGES = {
    "P1": {
        "text": "(In millions, except percentages)\n"
        "2026 2025 Change\n"
        "Services $ 109,158 $ 96,169 14 %\n"
        "Gross margin increased 120 basis points. We employ 164,000 people.",
        "form": "10-K",
        "report_date": "2026-09-26",
    },
    # The same table cut off from the line that gives its scale.
    "P2": {
        "text": "Services $ 109,158 $ 96,169 14 %",
        "form": "10-K",
        "report_date": "2026-09-26",
    },
}


def problems(text: str, *evidence: str) -> str:
    empty = dict.fromkeys(("business", "trend", "bull", "bear", "risks", "valuation"), [])
    thesis = Thesis(headline=Claim(text=text, evidence=list(evidence)), **empty)
    return "; ".join(p for i in check_thesis(thesis, FIGURES, PASSAGES) for p in i.problems)


@pytest.mark.parametrize(
    ("text", "evidence"),
    [
        # rounding and scale
        ("Revenue was $478.8 billion.", ["F1"]),
        ("Revenue was about $479B.", ["F1"]),
        ("Revenue was $478,834 million.", ["F1"]),
        ("Gross margin was 48.8%.", ["F5"]),
        ("Gross margin rose 1.9 percentage points.", ["F6"]),
        ("The shares trade at 38.4 times earnings.", ["F7"]),
        ("The trailing P/E is 38.42.", ["F7"]),
        ("The company booked a loss of $11.4 billion.", ["F8"]),
        ("It had 15 billion shares.", ["F9"]),
        # table cells take the declared scale
        ("Services reached $109.2 billion in 2026, up 14%.", ["P1"]),
        ("Services were $96,169 million in 2025.", ["P1"]),
        ("Gross margin increased 1.2 points.", ["P1"]),
        ("The company employs about 164,000 people.", ["P1"]),
        # periods
        ("Revenue was {F1} in fiscal 2026.", []),
        ("Revenue {F3} in fiscal 2026.", []),
        ("Revenue {F3} from fiscal 2025.", []),
        ("Revenue was {F1} in fiscal 2026, up from {F2} in fiscal 2025.", []),
        ("Revenue was {F4} in the third quarter of fiscal 2026.", []),
        ("Revenue was {F4} in the quarter ended June 27, 2026.", []),
        ("Revenue was {F1} in fiscal 2026, while it was {F4} in the latest quarter.", []),
        ("Revenue {F3} in fiscal 2026 and the shares trade at {F7} earnings.", []),
        ("At the end of the third quarter it held {F10} in cash.", []),
        # each side of "and" has its own period
        ("Revenue rose 15.1% and was {F4} in the quarter ended June 27, 2026.", ["F3"]),
        ("Revenue was {F4} in the latest quarter and {F3} in fiscal 2026.", []),
        ("Fiscal 2025 revenue was $416.2 billion.", ["F2"]),
    ],
)
def test_correct_numbers_pass(text, evidence):
    assert problems(text, *evidence) == ""


@pytest.mark.parametrize(
    ("text", "evidence", "expected"),
    [
        # value
        ("Revenue was $487.8 billion.", ["F1"], "not found"),
        ("Services reached $119.2 billion.", ["P1"], "not found"),
        ("Gross margin was 48.5%.", ["F5"], "not found"),
        # unit
        ("Revenue was 478.8%.", ["F1"], "not found"),
        ("Gross margin rose 1.9%.", ["F6"], "unit or scale differs"),
        ("Revenue was $478.8 million.", ["F1"], "not found"),
        ("Services were $109.2 million.", ["P1"], "unit or scale differs"),
        ("Services were $109.2 billion.", ["P2"], "unit or scale differs"),  # no scale given
        ("The company employs $164,000.", ["P2"], "not found"),
        ("Services grew 14 points.", ["P1"], "unit or scale differs"),
        ("Revenue was €478.8 billion.", ["F1"], "unit or scale differs"),
        ("Gross margin was {F5} points.", [], "unit was typed around"),
        ("Revenue was ${F1}.", [], "unit was typed around"),
        ("Revenue was {F1} billion.", [], "unit was typed around"),
        ("The shares trade at {F7} times earnings.", [], "unit was typed around"),
        # sign
        ("Net income was $11.4 billion.", ["F8"], "F8 is negative"),
        ("Revenue fell 15.1%.", ["F3"], '"fell" for F3'),
        ("Revenue changed -15.1%.", ["F3"], "F3 is positive"),
        # period
        ("Revenue was {F2} in fiscal 2026.", [], "period differs"),
        ("In fiscal 2025, revenue was {F2} and gross margin {F5}.", [], "{F5} is said to be"),
        ("Revenue was {F1} in the latest quarter.", [], "period differs"),
        ("Revenue was {F4} in fiscal 2026.", [], "period differs"),
        ("Revenue was {F1} in the third quarter of fiscal 2026.", [], "period differs"),
        ("Revenue {F3} in fiscal 2025.", [], "period differs"),
        ("Revenue was $416.2 billion in fiscal 2026.", ["F2"], "period differs"),
        ("Revenue was $478.8 billion as of September 27, 2025.", ["F1"], "period differs"),
        ("Services were $109.2 billion in 2019.", ["P1"], "period differs"),
        ("Services were $109.2 billion in the quarter.", ["P1"], "period differs"),
        ("The trailing P/E was 38.4 in fiscal 2023.", ["F7"], "period differs"),
    ],
)
def test_wrong_numbers_are_caught(text, evidence, expected):
    assert expected in problems(text, *evidence)


def test_a_range_is_not_a_negative_number():
    assert [n.minus for n in parse_numbers("between 10%-12%, or -3%")] == [False, False, True]


def test_redaction_blanks_amounts_but_keeps_dates_and_years():
    text = "Cash was $21.8B, up 12%, by September 26, 2026 (fiscal 2026)."
    assert redact(text) == "Cash was [number], up [number], by September 26, 2026 (fiscal 2026)."


# A year-to-date change beside a three-year growth rate, as an Intel draft wrote them.
YTD = "9 months ended 2026-09-26 vs 9 months ended 2025-09-27"
SPAN = "fiscal year ended 2022-12-31 to fiscal year ended 2025-12-27"
TWO_PERIODS = {
    "F1": figure("F1", "Revenue, change", YTD, 0.18, "change"),
    "F2": figure("F2", "Revenue, 3-year growth", SPAN, -0.057, "change", style="annual"),
}


def two_period_problems(text: str) -> list[str]:
    empty = dict.fromkeys(("business", "trend", "bull", "bear", "risks", "valuation"), [])
    thesis = Thesis(headline=Claim(text=text, evidence=["F1", "F2"]), **empty)
    return [p for i in check_thesis(thesis, TWO_PERIODS, {}) for p in i.problems]


@pytest.mark.parametrize(
    "text",
    [
        "Revenue grew 18.0% in the first nine months of 2026 and declined 5.7% a year over "
        "three years.",
        "Revenue {F1} in the first nine months of 2026 and {F2} over three years.",
        "Revenue {F1} in the first nine months of 2026 and {F2}.",
        "Revenue growth of {F1} in the first nine months of 2026 contrasts with a three-year "
        "decline of 5.7% a year.",
        "Revenue growth of {F1} for the first nine months of 2026 follows a 5.7% annual decline "
        "over three years.",
    ],
)
def test_a_multi_year_rate_beside_another_period_passes(text):
    assert two_period_problems(text) == []


@pytest.mark.parametrize("period", ["in 2026", "in the latest quarter"])
def test_a_multi_year_rate_given_one_period_of_its_own_fails(period):
    [problem] = two_period_problems(f"Revenue {{F2}} {period}.")
    assert "period differs" in problem
