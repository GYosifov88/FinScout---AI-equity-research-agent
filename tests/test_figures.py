import datetime as dt

import pytest

from app.evidence.figures import build_figures
from app.evidence.models import format_value
from app.tools.filings import CompanyFacts, FactValue, Metric
from tests.fakes import provider

URL = "https://data.sec.gov/facts.json"


def fact(value, end, start=None, tag="T"):
    return FactValue(
        value=value, start=start, end=end, tag=tag, form="10-K", accession="a", filed=end
    )


def year(value, y, **kwargs):
    return fact(value, dt.date(y, 12, 31), dt.date(y, 1, 1), **kwargs)


def facts(**metrics) -> CompanyFacts:
    return CompanyFacts(
        source_url=URL, metrics={name: Metric(unit="USD", **m) for name, m in metrics.items()}
    )


def table(figures) -> dict:
    return {(f.label, f.period): f for f in figures}


FY25, FY24 = "fiscal year ended 2025-12-31", "fiscal year ended 2024-12-31"
VS = f"{FY25} vs {FY24}"


def test_growth_margins_and_free_cash_flow_are_computed():
    built = table(
        build_figures(
            None,
            facts(
                revenue={"annual": [year(100e9, 2022), year(160e9, 2024), year(200e9, 2025)]},
                gross_profit={"annual": [year(64e9, 2024), year(90e9, 2025)]},
                operating_cash_flow={"annual": [year(30e9, 2024), year(50e9, 2025)]},
                capital_expenditures={"annual": [year(10e9, 2024), year(10e9, 2025)]},
            ),
        )
    )
    assert built["Revenue", FY25].display == "$200.0B"
    assert built["Revenue, change from a year earlier", VS].display == "+25.0%"
    assert built["Gross margin", FY25].display == "45.0%"
    assert built["Gross margin", FY24].display == "40.0%"
    points = built["Gross margin, change from a year earlier", VS]
    assert points.display == "+5.0 percentage points"
    fcf = built["Free cash flow (operating cash flow less capital expenditures)", FY25]
    assert fcf.value == 40e9
    assert built["Free cash flow, change from a year earlier", VS].display == "+100.0%"
    assert built["Free cash flow margin", FY25].display == "20.0%"
    cagr = built[
        "Revenue, compound annual growth over 3 years",
        "fiscal year ended 2022-12-31 to fiscal year ended 2025-12-31",
    ]
    assert cagr.value == pytest.approx(2 ** (1 / 3) - 1)


def test_derived_figures_name_their_inputs():
    figures = build_figures(
        None,
        facts(revenue={"annual": [year(80, 2024), year(100, 2025)]}),
    )
    by_id = {f.id: f for f in figures}
    [growth] = [f for f in figures if f.unit == "change"]
    assert [by_id[i].value for i in growth.inputs] == [100, 80]
    assert len(by_id) == len(figures) == 3


def test_no_growth_from_or_into_a_loss_or_across_tags():
    figures = build_figures(
        None,
        facts(
            revenue={"annual": [year(80, 2024, tag="Old"), year(100, 2025, tag="New")]},
            net_income={"annual": [year(-5, 2024), year(10, 2025)]},
            operating_income={"annual": [year(5, 2024), year(-100, 2025)]},
        ),
    )
    assert not [
        f for f in figures if f.label.endswith("change from a year earlier") and f.unit == "change"
    ]


def test_a_metric_that_stopped_being_reported_is_not_mixed_into_the_latest_year():
    built = table(
        build_figures(
            None,
            facts(
                revenue={"annual": [year(100, 2025)]},
                gross_profit={"annual": [year(40, 2021)]},
            ),
        )
    )
    assert list(built) == [("Revenue", FY25)]


def test_year_to_date_is_compared_with_the_same_length_a_year_earlier():
    def ytd(value, y):
        return fact(value, dt.date(y, 9, 30), dt.date(y, 1, 1))

    built = table(
        build_figures(
            None,
            facts(
                revenue={
                    "annual": [year(100, 2025)],
                    "year_to_date": [ytd(60, 2025), ytd(90, 2026)],
                }
            ),
        )
    )
    key = (
        "Revenue, change from a year earlier",
        "9 months ended 2026-09-30 vs 9 months ended 2025-09-30",
    )
    assert built[key].display == "+50.0%"


def test_balance_sheet_ratios_and_change_since_year_end():
    def at(value, y, month=12, day=31):
        return fact(value, dt.date(y, month, day))

    built = table(
        build_figures(
            None,
            facts(
                revenue={"annual": [year(100, 2025)]},
                total_assets={"instant": [at(400, 2025), at(500, 2026, 9, 30)]},
                stockholders_equity={"instant": [at(100, 2026, 9, 30)]},
                long_term_debt={"instant": [at(50, 2025), at(40, 2026, 9, 30)]},
            ),
        )
    )
    assert built["Long-term debt to equity", "as of 2026-09-30"].display == "0.40x"
    assert built["Total assets, change", "2025-12-31 to 2026-09-30"].display == "+25.0%"
    assert built["Long-term debt, change", "2025-12-31 to 2026-09-30"].display == "-20.0%"


async def test_market_figures_use_sec_values_for_fundamentals():
    snapshot = await provider().get_snapshot("AAPL")
    reported = facts(
        revenue={"annual": [year(400e9, 2025)]},
        operating_cash_flow={"annual": [year(120e9, 2025)]},
        capital_expenditures={"annual": [year(10e9, 2025)]},
    )
    with_sec = build_figures(snapshot, reported)
    labels = [f.label for f in with_sec]
    assert labels.count("Revenue") == 1  # Yahoo's version is left out
    assert "Gross margin" not in labels
    [fcf_yield] = [f for f in with_sec if f.label.startswith("Free cash flow yield")]
    assert fcf_yield.value == pytest.approx(110e9 / snapshot.key_stats.market_cap)
    [close] = [f for f in with_sec if f.label == "Last closing price"]
    assert close.display == "$350.95"
    assert close.source_url == snapshot.source_url

    without = {f.label for f in build_figures(snapshot, None)}
    assert {"Revenue", "Gross margin", "Free cash flow"} <= without


@pytest.mark.parametrize(
    ("value", "unit", "currency", "expected"),
    [
        (3_456_000_000_000, "money", "USD", "$3.46T"),
        (-1_250_000_000, "money", "USD", "-$1.2B"),
        (12_300_000, "money", "EUR", "EUR 12.3M"),
        (-0.52, "per_share", "USD", "-$0.52"),
        (15_100_000_000, "shares", None, "15.1B shares"),
        (-0.064, "change", None, "-6.4%"),
        (35.234, "multiple", None, "35.23x"),
    ],
)
def test_format_value(value, unit, currency, expected):
    assert format_value(value, unit, currency) == expected
