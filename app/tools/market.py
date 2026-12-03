"""Provider-agnostic market data: models, interface, errors and derived price statistics.

Units are part of the contract, because later number checks compare against them:
changes, margins, yields, growth rates, payout and returns are fractions
(0.12 = 12%); multiples and ratios are plain numbers; money is in the stated
currency. A value the source does not provide stays None.
"""

import datetime as dt
from typing import Protocol

import pandas as pd
from pydantic import BaseModel, Field


class MarketDataError(Exception):
    """The provider could not deliver usable data."""


class TickerNotFound(MarketDataError):
    pass


class UnsupportedSecurity(MarketDataError):
    pass


class PriceStats(BaseModel):
    """From completed daily bars only. Closes are split-adjusted, not dividend-adjusted."""

    last_close: float
    last_close_date: dt.date
    change_1m: float | None = None
    change_3m: float | None = None
    change_6m: float | None = None
    change_1y: float | None = None
    high_52w_close: float | None = None
    low_52w_close: float | None = None
    avg_daily_volume_3m: float | None = None
    # "YYYY-MM" -> close; the latest month is to date
    monthly_closes: dict[str, float] = Field(default_factory=dict)


class KeyStats(BaseModel):
    market_cap: float | None = None
    enterprise_value: float | None = None
    shares_outstanding: float | None = None
    beta: float | None = None
    dividend_yield: float | None = None
    payout_ratio: float | None = None
    trailing_eps: float | None = None
    forward_eps: float | None = None


class Valuation(BaseModel):
    trailing_pe: float | None = None
    forward_pe: float | None = None
    price_to_book: float | None = None
    price_to_sales_ttm: float | None = None
    ev_to_ebitda: float | None = None
    ev_to_revenue: float | None = None


class Fundamentals(BaseModel):
    """Trailing twelve months unless the name says otherwise."""

    most_recent_quarter: dt.date | None = None
    total_revenue: float | None = None
    revenue_growth_quarter_yoy: float | None = None
    earnings_growth_quarter_yoy: float | None = None
    gross_margin: float | None = None
    operating_margin: float | None = None
    profit_margin: float | None = None
    ebitda: float | None = None
    free_cash_flow: float | None = None
    operating_cash_flow: float | None = None
    total_cash: float | None = None
    total_debt: float | None = None
    debt_to_equity: float | None = None
    current_ratio: float | None = None
    return_on_equity: float | None = None
    return_on_assets: float | None = None


class MarketSnapshot(BaseModel):
    ticker: str
    name: str | None = None
    exchange: str | None = None
    sector: str | None = None
    industry: str | None = None
    currency: str | None = None
    financial_currency: str | None = None
    source: str
    source_url: str
    fetched_at: dt.datetime  # key stats and valuation are the source's values at this moment
    price: PriceStats
    key_stats: KeyStats
    valuation: Valuation
    fundamentals: Fundamentals
    warnings: list[str] = Field(default_factory=list)


class MarketDataProvider(Protocol):
    async def get_snapshot(self, ticker: str) -> MarketSnapshot: ...


def compute_price_stats(bars: pd.DataFrame) -> PriceStats:
    """`bars` needs a date-like index and `Close` (optionally `Volume`) columns."""
    bars = bars.copy()
    bars.index = pd.DatetimeIndex([pd.Timestamp(i.date()) for i in bars.index])
    bars = bars.sort_index()
    closes = bars["Close"].dropna()
    closes = closes[closes > 0]
    if closes.empty:
        raise MarketDataError("no usable closing prices")

    first, last = closes.index[0], closes.index[-1]

    def change(months: int) -> float | None:
        cutoff = last - pd.DateOffset(months=months)
        earlier = closes[closes.index <= cutoff]
        return None if earlier.empty else float(closes.iloc[-1] / earlier.iloc[-1] - 1)

    year_start = last - pd.DateOffset(years=1)
    # A shorter history (recent listing) must not be labelled as a 52-week range.
    full_year = first <= year_start + pd.Timedelta(days=7)
    year = closes[closes.index > year_start]

    volume = None
    if "Volume" in bars:
        recent = bars["Volume"][bars.index > last - pd.DateOffset(months=3)].dropna()
        volume = float(recent.mean()) if not recent.empty else None

    monthly = closes.groupby(closes.index.strftime("%Y-%m")).last().tail(13)

    return PriceStats(
        last_close=float(closes.iloc[-1]),
        last_close_date=last.date(),
        change_1m=change(1),
        change_3m=change(3),
        change_6m=change(6),
        change_1y=change(12),
        high_52w_close=float(year.max()) if full_year else None,
        low_52w_close=float(year.min()) if full_year else None,
        avg_daily_volume_3m=volume,
        monthly_closes={str(k): float(v) for k, v in monthly.items()},
    )
