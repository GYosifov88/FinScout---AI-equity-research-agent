import datetime as dt

from app.tools.xbrl import parse_company_facts
from tests.edgar_fixtures import ANNUAL, fixture_json

AS_OF = dt.date(2026, 9, 26)


def row(val, start, end, filed, form="10-K", accn="a"):
    out = {"val": val, "end": end, "filed": filed, "form": form, "accn": accn}
    return out | ({"start": start} if start else {})


def parse(**tags):
    gaap = {tag: {"units": {"USD": rows}} for tag, rows in tags.items()}
    return parse_company_facts({"facts": {"us-gaap": gaap}}, "url", AS_OF)


def test_recorded_aapl_values_and_periods():
    facts = parse_company_facts(fixture_json("companyfacts_AAPL.json"), "url", AS_OF)
    revenue = facts.metrics["revenue"]
    latest = revenue.annual[-1]
    assert (latest.value, latest.start, latest.end) == (
        478_834_000_000,
        dt.date(2025, 9, 28),
        AS_OF,
    )
    assert latest.accession == ANNUAL
    assert latest.tag == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert revenue.quarterly[-1].end == dt.date(2026, 6, 27)
    assert revenue.year_to_date[-1].value > revenue.quarterly[-1].value
    assert facts.metrics["total_assets"].instant[-1].value == 404_548_000_000
    assert facts.metrics["eps_diluted"].unit == "USD/shares"
    assert facts.metrics["eps_diluted"].annual[-1].value == 8.98


def test_later_filing_replaces_a_restated_value():
    period = ("2024-01-01", "2024-12-31")
    facts = parse(
        Revenues=[
            row(110, *period, "2026-02-01", accn="restated"),
            row(100, *period, "2025-02-01", accn="original"),
        ]
    )
    [value] = facts.metrics["revenue"].annual
    assert (value.value, value.accession) == (110, "restated")


def test_each_period_takes_the_preferred_tag_that_has_it():
    facts = parse(
        Revenues=[row(100, "2025-01-01", "2025-12-31", "2026-02-01")],
        SalesRevenueNet=[
            row(999, "2025-01-01", "2025-12-31", "2026-02-01"),
            row(90, "2024-01-01", "2024-12-31", "2025-02-01"),
        ],
    )
    assert [(v.value, v.tag) for v in facts.metrics["revenue"].annual] == [
        (90, "SalesRevenueNet"),
        (100, "Revenues"),
    ]


def test_old_periods_other_forms_and_odd_lengths_are_ignored():
    facts = parse(
        Revenues=[
            row(1, "2018-01-01", "2018-12-31", "2019-02-01"),
            row(2, "2025-01-01", "2025-12-31", "2026-02-01", form="8-K"),
            row(3, "2025-01-01", "2025-02-15", "2026-02-01"),
        ]
    )
    assert facts.metrics == {}
