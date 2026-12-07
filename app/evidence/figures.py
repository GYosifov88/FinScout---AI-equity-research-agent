"""Builds the figure table: reported values plus every derived one the analyst may need.

XBRL company facts are authoritative for fundamentals; Yahoo supplies price, valuation and
what XBRL lacks. Nothing is derived across mismatched periods, XBRL tags or non-positive
bases: a figure that cannot be computed safely is left out.
"""

import datetime as dt

from app.evidence.models import Figure, Style, Unit, format_value
from app.tools.filings import CompanyFacts, FactValue
from app.tools.market import MarketSnapshot

YEAR = dt.timedelta(days=365)
TOLERANCE = dt.timedelta(days=20)  # 52/53-week calendars shift period ends

# metric -> (label, unit, report its change)
FLOWS: dict[str, tuple[str, Unit, bool]] = {
    "revenue": ("Revenue", "money", True),
    "gross_profit": ("Gross profit", "money", True),
    "operating_income": ("Operating income", "money", True),
    "net_income": ("Net income", "money", True),
    "research_and_development": ("Research and development expense", "money", True),
    "eps_diluted": ("Diluted earnings per share", "per_share", True),
    "diluted_shares": ("Diluted share count", "shares", True),
    "operating_cash_flow": ("Operating cash flow", "money", True),
    "capital_expenditures": ("Capital expenditures", "money", True),
}
# margin label -> numerator, over revenue of the same period
MARGINS = {
    "Gross margin": "gross_profit",
    "Operating margin": "operating_income",
    "Net margin": "net_income",
    "Research and development as a share of revenue": "research_and_development",
    "Free cash flow margin": "free_cash_flow",
}
BALANCES = {
    "total_assets": "Total assets",
    "total_liabilities": "Total liabilities",
    "stockholders_equity": "Stockholders' equity",
    "cash_and_equivalents": "Cash and equivalents",
    "long_term_debt": "Long-term debt",
}


class _Table:
    def __init__(self):
        self.figures: list[Figure] = []

    def add(
        self,
        label: str,
        period: str,
        value: float | None,
        unit: Unit,
        source_url: str,
        currency: str | None = None,
        inputs: tuple[Figure, ...] = (),
        style: Style | None = None,
    ) -> Figure | None:
        if value is None:
            return None
        for existing in self.figures:  # one ID per fact
            if (existing.label, existing.period, existing.value) == (label, period, value):
                return existing
        figure = Figure(
            id=f"F{len(self.figures) + 1}",
            label=label,
            period=period,
            value=value,
            unit=unit,
            currency=currency,
            display=format_value(value, unit, currency),
            source_url=source_url,
            inputs=[i.id for i in inputs],
            style=style,
        )
        self.figures.append(figure)
        return figure


def build_figures(market: MarketSnapshot | None, facts: CompanyFacts | None) -> list[Figure]:
    table = _Table()
    free_cash_flow = _fundamentals(table, facts) if facts else None
    if market:
        _market(table, market, free_cash_flow, has_facts=bool(facts and facts.metrics))
    return table.figures


# --- XBRL -----------------------------------------------------------------


def _values(facts: CompanyFacts, name: str, kind: str) -> list[FactValue]:
    metric = facts.metrics.get(name)
    return getattr(metric, kind) if metric else []


def _latest_end(facts: CompanyFacts, kind: str, names=("revenue", "net_income")) -> dt.date | None:
    return max((v.end for n in names for v in _values(facts, n, kind)), default=None)


def _ending(values: list[FactValue], end: dt.date | None) -> FactValue | None:
    return next((v for v in values if v.end == end), None)


def _years_before(values: list[FactValue], current: FactValue, years: int) -> FactValue | None:
    """The same kind of period `years` earlier, reported under the same tag."""
    for v in values:
        if abs(current.end - v.end - years * YEAR) > TOLERANCE or v.tag != current.tag:
            continue
        if current.start and abs((current.end - current.start) - (v.end - v.start)) > TOLERANCE:
            continue
        return v
    return None


def _growth(current: Figure, prior: Figure) -> float | None:
    # A change from zero, from a loss or into a loss has no meaningful percentage.
    return current.value / prior.value - 1 if prior.value > 0 and current.value >= 0 else None


def _period_name(kind: str, value: FactValue) -> str:
    if kind == "annual":
        return f"fiscal year ended {value.end}"
    if kind == "quarterly":
        return f"quarter ended {value.end}"
    months = round((value.end - value.start).days / 30.44)
    return f"{months} months ended {value.end}"


def _flows(table: _Table, facts: CompanyFacts, kind: str, end: dt.date) -> Figure | None:
    """Values, changes and margins for the period ending `end` and the one a year before.

    Returns the current period's free cash flow figure.
    """
    url = facts.source_url
    current: dict[str, Figure] = {}
    prior: dict[str, Figure] = {}
    periods: dict[str, tuple[str, str]] = {}  # metric -> (current, prior) period names
    for name, (label, unit, with_change) in FLOWS.items():
        values = _values(facts, name, kind)
        if not (now := _ending(values, end)):
            continue
        before = _years_before(values, now, 1)
        currency = None if unit == "shares" else "USD"
        period = _period_name(kind, now)
        current[name] = table.add(label, period, now.value, unit, url, currency)
        if not before:
            continue
        earlier = _period_name(kind, before)
        prior[name] = table.add(label, earlier, before.value, unit, url, currency)
        periods[name] = (period, earlier)
        if with_change:
            table.add(
                f"{label}, change from a year earlier",
                f"{period} vs {earlier}",
                _growth(current[name], prior[name]),
                "change",
                url,
                inputs=(current[name], prior[name]),
            )

    for side in (current, prior):
        if "operating_cash_flow" in side and "capital_expenditures" in side:
            ocf, capex = side["operating_cash_flow"], side["capital_expenditures"]
            side["free_cash_flow"] = table.add(
                "Free cash flow (operating cash flow less capital expenditures)",
                ocf.period,
                ocf.value - capex.value,
                "money",
                url,
                "USD",
                inputs=(ocf, capex),
            )
    if "free_cash_flow" in current and "free_cash_flow" in prior:
        now, before = current["free_cash_flow"], prior["free_cash_flow"]
        table.add(
            "Free cash flow, change from a year earlier",
            f"{now.period} vs {before.period}",
            _growth(now, before),
            "change",
            url,
            inputs=(now, before),
        )

    for label, numerator in MARGINS.items():
        margins = []
        for side in (current, prior):
            top, revenue = side.get(numerator), side.get("revenue")
            if top and revenue and revenue.value > 0 and top.period == revenue.period:
                margins.append(
                    table.add(
                        label,
                        top.period,
                        top.value / revenue.value,
                        "percent",
                        url,
                        inputs=(top, revenue),
                    )
                )
        if len(margins) == 2:
            now, before = margins
            table.add(
                f"{label}, change from a year earlier",
                f"{now.period} vs {before.period}",
                now.value - before.value,
                "points",
                url,
                inputs=(now, before),
            )
    return current.get("free_cash_flow")


def _revenue_cagr(table: _Table, facts: CompanyFacts, end: dt.date, years: int = 3) -> None:
    values = _values(facts, "revenue", "annual")
    now = _ending(values, end)
    then = _years_before(values, now, years) if now else None
    if then and then.value > 0 and now.value > 0:
        first, last = (
            table.add(
                "Revenue",
                _period_name("annual", v),
                v.value,
                "money",
                facts.source_url,
                "USD",
            )
            for v in (then, now)
        )
        table.add(
            f"Revenue, compound annual growth over {years} years",
            f"{first.period} to {last.period}",
            (now.value / then.value) ** (1 / years) - 1,
            "change",
            facts.source_url,
            inputs=(first, last),
            style="annual",
        )


def _balance_sheet(table: _Table, facts: CompanyFacts, year_end: dt.date | None) -> None:
    latest = _latest_end(facts, "instant", ("total_assets",))
    if not latest:
        return
    url = facts.source_url
    current: dict[str, Figure] = {}
    for name, label in BALANCES.items():
        values = _values(facts, name, "instant")
        if not (now := _ending(values, latest)):
            continue
        current[name] = table.add(label, f"as of {latest}", now.value, "money", url, "USD")
        # After a quarter, compare with the last year end; at a year end, with a year earlier.
        if year_end and year_end < latest:
            before = _ending(values, year_end)
            before = before if before and before.tag == now.tag else None
        else:
            before = _years_before(values, now, 1)
        if not before:
            continue
        earlier = table.add(label, f"as of {before.end}", before.value, "money", url, "USD")
        table.add(
            f"{label}, change",
            f"{before.end} to {latest}",
            _growth(current[name], earlier),
            "change",
            url,
            inputs=(current[name], earlier),
        )

    for label, top, bottom, unit in (
        ("Long-term debt to equity", "long_term_debt", "stockholders_equity", "multiple"),
        ("Liabilities as a share of assets", "total_liabilities", "total_assets", "percent"),
    ):
        a, b = current.get(top), current.get(bottom)
        if a and b and b.value > 0:
            table.add(label, f"as of {latest}", a.value / b.value, unit, url, inputs=(a, b))


def _fundamentals(table: _Table, facts: CompanyFacts) -> Figure | None:
    """Returns the latest fiscal year's free cash flow, for the valuation figures."""
    year_end = _latest_end(facts, "annual")
    free_cash_flow = None
    if year_end:
        free_cash_flow = _flows(table, facts, "annual", year_end)
        _revenue_cagr(table, facts, year_end)
    for kind in ("quarterly", "year_to_date"):
        end = _latest_end(facts, kind)
        if end and (not year_end or end > year_end):  # older ones add nothing to the year
            _flows(table, facts, kind, end)
    _balance_sheet(table, facts, year_end)
    return free_cash_flow


# --- Market ---------------------------------------------------------------


def _market(
    table: _Table, market: MarketSnapshot, free_cash_flow: Figure | None, has_facts: bool
) -> None:
    url, currency = market.source_url, market.currency
    price, stats = market.price, market.key_stats
    value, funds = market.valuation, market.fundamentals
    on_date = f"as of {price.last_close_date}"
    fetched = f"Yahoo Finance on {market.fetched_at.date()}"

    close = table.add("Last closing price", on_date, price.last_close, "per_share", url, currency)
    for label, change in (
        ("1 month", price.change_1m),
        ("3 months", price.change_3m),
        ("6 months", price.change_6m),
        ("1 year", price.change_1y),
    ):
        table.add(f"Share price change over {label}", on_date, change, "change", url, style="move")
    for label, level in (
        ("52-week high closing price", price.high_52w_close),
        ("52-week low closing price", price.low_52w_close),
    ):
        mark = table.add(label, on_date, level, "per_share", url, currency)
        if mark and mark.value > 0:
            table.add(
                f"Last close relative to the {label}",
                on_date,
                close.value / mark.value - 1,
                "change",
                url,
                inputs=(close, mark),
                style="position",
            )

    cap = table.add("Market capitalisation", fetched, stats.market_cap, "money", url, currency)
    table.add("Enterprise value", fetched, stats.enterprise_value, "money", url, currency)
    table.add("Trailing price/earnings", fetched, value.trailing_pe, "multiple", url)
    table.add(
        "Forward price/earnings (analyst estimates)", fetched, value.forward_pe, "multiple", url
    )
    table.add("Price/book", fetched, value.price_to_book, "multiple", url)
    table.add(
        "Price/sales, trailing twelve months", fetched, value.price_to_sales_ttm, "multiple", url
    )
    table.add("Enterprise value/EBITDA", fetched, value.ev_to_ebitda, "multiple", url)
    table.add("Enterprise value/revenue", fetched, value.ev_to_revenue, "multiple", url)
    # Company facts are in USD, so a yield needs a USD market value.
    if free_cash_flow and cap and currency == "USD" and cap.value > 0:
        table.add(
            "Free cash flow yield (latest fiscal year over current market capitalisation)",
            f"{free_cash_flow.period}; market value from {fetched}",
            free_cash_flow.value / cap.value,
            "percent",
            url,
            inputs=(free_cash_flow, cap),
        )
    table.add("Dividend yield", fetched, stats.dividend_yield, "percent", url)
    table.add("Dividend payout ratio", fetched, stats.payout_ratio, "percent", url)
    table.add("Beta", fetched, stats.beta, "number", url)

    ttm = f"trailing twelve months, {fetched}"
    reporting = market.financial_currency or currency
    table.add("EBITDA", ttm, funds.ebitda, "money", url, reporting)
    table.add("Total cash", fetched, funds.total_cash, "money", url, reporting)
    table.add("Total debt", fetched, funds.total_debt, "money", url, reporting)
    table.add("Debt to equity", fetched, funds.debt_to_equity, "multiple", url)
    table.add("Current ratio", fetched, funds.current_ratio, "multiple", url)
    table.add("Return on equity", ttm, funds.return_on_equity, "percent", url)
    table.add("Return on assets", ttm, funds.return_on_assets, "percent", url)
    if has_facts:
        return  # SEC's reported values replace Yahoo's versions of the rest
    table.add("Revenue", ttm, funds.total_revenue, "money", url, reporting)
    table.add("Operating cash flow", ttm, funds.operating_cash_flow, "money", url, reporting)
    table.add("Free cash flow", ttm, funds.free_cash_flow, "money", url, reporting)
    table.add("Gross margin", ttm, funds.gross_margin, "percent", url)
    table.add("Operating margin", ttm, funds.operating_margin, "percent", url)
    table.add("Net margin", ttm, funds.profit_margin, "percent", url)
    quarter = f"quarter ended {funds.most_recent_quarter}, {fetched}"
    table.add(
        "Revenue, change from a year earlier",
        quarter,
        funds.revenue_growth_quarter_yoy,
        "change",
        url,
    )
    table.add(
        "Earnings, change from a year earlier",
        quarter,
        funds.earnings_growth_quarter_yoy,
        "change",
        url,
    )
