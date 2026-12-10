"""yfinance implementation of MarketDataProvider. yfinance is unofficial: keep all of it here."""

import asyncio
import datetime as dt
import logging
import math
from collections.abc import Callable
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf

from app.errors import public_reason
from app.tools.market import (
    Fundamentals,
    KeyStats,
    MarketDataError,
    MarketSnapshot,
    TickerNotFound,
    UnsupportedSecurity,
    Valuation,
    compute_price_stats,
)

log = logging.getLogger(__name__)

SOURCE = "Yahoo Finance (yfinance)"
STALE_AFTER_DAYS = 10


def _num(info: dict[str, Any], key: str, scale: float = 1.0) -> float | None:
    """A finite number or None; Yahoo sometimes sends strings such as 'Infinity'."""
    value = info.get(key)
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value):
        return None
    return float(value) * scale


def _utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class YFinanceProvider:
    def __init__(
        self,
        timeout_s: float = 30.0,
        ticker_factory: Callable[[str], Any] = yf.Ticker,
        now: Callable[[], dt.datetime] = _utc_now,
    ):
        self._timeout_s = timeout_s
        self._ticker_factory = ticker_factory
        self._now = now

    async def get_snapshot(self, ticker: str) -> MarketSnapshot:
        try:
            return await asyncio.wait_for(asyncio.to_thread(self._fetch, ticker), self._timeout_s)
        except MarketDataError:
            raise
        except TimeoutError as e:
            raise MarketDataError(f"Yahoo Finance timed out for {ticker}") from e
        except Exception as e:  # yfinance raises many unrelated types
            reason = public_reason(e, log, f"Yahoo Finance for {ticker}")
            raise MarketDataError(f"Yahoo Finance failed for {ticker} ({reason})") from e

    def _fetch(self, ticker: str) -> MarketSnapshot:
        symbol = ticker.upper().replace(".", "-")  # BRK.B is BRK-B on Yahoo
        handle = self._ticker_factory(symbol)
        info: dict[str, Any] = handle.info or {}
        quote_type = info.get("quoteType")
        if quote_type and quote_type != "EQUITY":
            raise UnsupportedSecurity(
                f"{ticker} has type {quote_type}; only company shares are supported"
            )

        history: pd.DataFrame = handle.history(period="2y", interval="1d", auto_adjust=False)
        if not quote_type:
            raise TickerNotFound(
                f"Yahoo Finance returned no data for {ticker} (unknown symbol or source outage)"
            )
        if history is None or history.empty:
            raise MarketDataError(f"no price history for {ticker}")

        now = self._now()
        tz = ZoneInfo(info.get("exchangeTimezoneName") or "America/New_York")
        exchange_today = now.astimezone(tz).date()
        # Today's bar may still be forming, and we only work with end-of-day data.
        completed = history[[ts.date() < exchange_today for ts in history.index]]
        price = compute_price_stats(completed)

        currency = info.get("currency")
        financial_currency = info.get("financialCurrency")
        warnings = []
        if (exchange_today - price.last_close_date).days > STALE_AFTER_DAYS:
            warnings.append(f"last close is stale ({price.last_close_date.isoformat()})")
        if currency and financial_currency and currency != financial_currency:
            warnings.append(
                f"financials are in {financial_currency} but the share price is in {currency}"
            )

        quarter_end = _num(info, "mostRecentQuarter")
        return MarketSnapshot(
            ticker=ticker.upper(),
            name=info.get("longName") or info.get("shortName"),
            exchange=info.get("fullExchangeName") or info.get("exchange"),
            sector=info.get("sector"),
            industry=info.get("industry"),
            currency=currency,
            financial_currency=financial_currency,
            source=SOURCE,
            source_url=f"https://finance.yahoo.com/quote/{symbol}",
            fetched_at=now,
            price=price,
            key_stats=KeyStats(
                market_cap=_num(info, "marketCap"),
                enterprise_value=_num(info, "enterpriseValue"),
                shares_outstanding=_num(info, "sharesOutstanding"),
                beta=_num(info, "beta"),
                # Yahoo sends these two as percentages, unlike the other rates.
                dividend_yield=_num(info, "dividendYield", 0.01),
                payout_ratio=_num(info, "payoutRatio"),
                trailing_eps=_num(info, "trailingEps"),
                forward_eps=_num(info, "forwardEps"),
            ),
            valuation=Valuation(
                trailing_pe=_num(info, "trailingPE"),
                forward_pe=_num(info, "forwardPE"),
                price_to_book=_num(info, "priceToBook"),
                price_to_sales_ttm=_num(info, "priceToSalesTrailing12Months"),
                ev_to_ebitda=_num(info, "enterpriseToEbitda"),
                ev_to_revenue=_num(info, "enterpriseToRevenue"),
            ),
            fundamentals=Fundamentals(
                most_recent_quarter=(
                    dt.datetime.fromtimestamp(quarter_end, dt.UTC).date() if quarter_end else None
                ),
                total_revenue=_num(info, "totalRevenue"),
                revenue_growth_quarter_yoy=_num(info, "revenueGrowth"),
                earnings_growth_quarter_yoy=_num(info, "earningsGrowth"),
                gross_margin=_num(info, "grossMargins"),
                operating_margin=_num(info, "operatingMargins"),
                profit_margin=_num(info, "profitMargins"),
                ebitda=_num(info, "ebitda"),
                free_cash_flow=_num(info, "freeCashflow"),
                operating_cash_flow=_num(info, "operatingCashflow"),
                total_cash=_num(info, "totalCash"),
                total_debt=_num(info, "totalDebt"),
                debt_to_equity=_num(info, "debtToEquity", 0.01),
                current_ratio=_num(info, "currentRatio"),
                return_on_equity=_num(info, "returnOnEquity"),
                return_on_assets=_num(info, "returnOnAssets"),
            ),
            warnings=warnings,
        )
