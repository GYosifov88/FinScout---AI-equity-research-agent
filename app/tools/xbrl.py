"""Pure reduction of SEC "company facts" JSON to a compact set of reported fundamentals.

Values are exactly as reported, in the stated unit. Nothing is derived here.
"""

import datetime as dt
from typing import Any

from app.tools.filings import CompanyFacts, FactValue, Metric

# metric -> (unit, us-gaap tags in order of preference). Companies change tags over
# time, so each period takes the first tag that has it, and records which one.
METRICS: dict[str, tuple[str, tuple[str, ...]]] = {
    "revenue": (
        "USD",
        (
            "Revenues",
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
            "RevenuesNetOfInterestExpense",
            "SalesRevenueNet",
        ),
    ),
    "gross_profit": ("USD", ("GrossProfit",)),
    "operating_income": ("USD", ("OperatingIncomeLoss",)),
    "net_income": ("USD", ("NetIncomeLoss", "ProfitLoss")),
    "research_and_development": ("USD", ("ResearchAndDevelopmentExpense",)),
    "eps_diluted": ("USD/shares", ("EarningsPerShareDiluted",)),
    "diluted_shares": ("shares", ("WeightedAverageNumberOfDilutedSharesOutstanding",)),
    "operating_cash_flow": (
        "USD",
        (
            "NetCashProvidedByUsedInOperatingActivities",
            "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
        ),
    ),
    "capital_expenditures": (
        "USD",
        ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"),
    ),
    "total_assets": ("USD", ("Assets",)),
    "total_liabilities": ("USD", ("Liabilities",)),
    "stockholders_equity": (
        "USD",
        (
            "StockholdersEquity",
            "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        ),
    ),
    "cash_and_equivalents": (
        "USD",
        ("CashAndCashEquivalentsAtCarryingValue", "CashAndDueFromBanks"),
    ),
    # The second tag includes the current portion: check `tag` before comparing periods.
    "long_term_debt": ("USD", ("LongTermDebtNoncurrent", "LongTermDebt")),
}

FORMS = {"10-K", "10-K/A", "10-Q", "10-Q/A"}
KEEP = {"annual": 4, "quarterly": 5, "year_to_date": 4, "instant": 5}
MAX_AGE = dt.timedelta(days=5 * 365)


def _period_kind(start: dt.date | None, end: dt.date) -> str | None:
    if start is None:
        return "instant"
    days = (end - start).days
    if 75 <= days <= 105:  # 12-14 week quarters
        return "quarterly"
    if 165 <= days <= 290:
        return "year_to_date"
    if 340 <= days <= 385:  # 52/53 week years
        return "annual"
    return None


def _values(concept: dict[str, Any], unit: str, tag: str) -> dict[tuple, FactValue]:
    """One value per period; a later filing (restatement, split) replaces an earlier one."""
    out: dict[tuple, FactValue] = {}
    for row in concept.get("units", {}).get(unit, []):
        if row.get("form") not in FORMS or row.get("val") is None:
            continue
        value = FactValue(
            value=row["val"],
            start=row.get("start"),
            end=row["end"],
            tag=tag,
            form=row["form"],
            accession=row["accn"],
            filed=row["filed"],
        )
        key = (value.start, value.end)
        if key not in out or value.filed > out[key].filed:
            out[key] = value
    return out


def parse_company_facts(data: dict[str, Any], source_url: str, as_of: dt.date) -> CompanyFacts:
    """Periods that ended more than five years before `as_of` are dropped."""
    gaap = data.get("facts", {}).get("us-gaap", {})
    metrics: dict[str, Metric] = {}
    for name, (unit, tags) in METRICS.items():
        periods: dict[tuple, FactValue] = {}
        for tag in tags:
            for key, value in _values(gaap.get(tag, {}), unit, tag).items():
                periods.setdefault(key, value)

        grouped: dict[str, list[FactValue]] = {kind: [] for kind in KEEP}
        for value in sorted(periods.values(), key=lambda v: v.end):
            kind = _period_kind(value.start, value.end)
            if kind and as_of - value.end <= MAX_AGE:
                grouped[kind].append(value)
        if any(grouped.values()):
            metrics[name] = Metric(
                unit=unit, **{kind: values[-KEEP[kind] :] for kind, values in grouped.items()}
            )
    return CompanyFacts(source_url=source_url, metrics=metrics)
