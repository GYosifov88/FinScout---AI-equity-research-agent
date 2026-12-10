import datetime as dt
import time

import pandas as pd
import pytest

from app.tools.market import MarketDataError, TickerNotFound, UnsupportedSecurity
from app.tools.yfinance_provider import YFinanceProvider
from tests.fakes import provider, recorded_history, recorded_info


async def test_recorded_snapshot_maps_fields_and_units():
    s = await provider().get_snapshot("aapl")
    assert s.ticker == "AAPL"
    assert s.name == "Apple Inc."
    assert s.currency == "USD"
    assert s.source_url == "https://finance.yahoo.com/quote/AAPL"
    assert s.price.last_close == pytest.approx(350.95, abs=0.01)
    assert s.price.last_close_date == dt.date(2026, 12, 2)
    assert s.price.change_1y is not None
    assert s.key_stats.dividend_yield == pytest.approx(0.0031)  # Yahoo: 0.31 (percent)
    assert s.fundamentals.debt_to_equity == pytest.approx(0.84286)  # Yahoo: 84.286
    assert s.fundamentals.gross_margin == pytest.approx(0.48786)  # already a fraction
    assert s.fundamentals.most_recent_quarter == dt.date(2026, 9, 26)
    assert s.warnings == []
    assert s.model_dump(mode="json")["price"]["last_close_date"] == "2026-12-02"


async def test_missing_and_non_numeric_values_stay_none():
    info = recorded_info(trailingPE="Infinity", forwardPE=float("nan"), dividendYield=None)
    del info["priceToBook"]
    s = await provider(info=info).get_snapshot("AAPL")
    assert s.valuation.trailing_pe is None
    assert s.valuation.forward_pe is None
    assert s.valuation.price_to_book is None
    assert s.key_stats.dividend_yield is None


async def test_todays_unfinished_bar_is_excluded():
    history = recorded_history()
    today = pd.DataFrame(
        {"Close": [999.0], "Volume": [1]},
        index=pd.DatetimeIndex([pd.Timestamp("2026-12-03", tz="America/New_York")]),
    )
    now = dt.datetime(2026, 12, 3, 16, 0, tzinfo=dt.UTC)  # 11:00 in New York
    s = await provider(history=pd.concat([history, today]), now=now).get_snapshot("AAPL")
    assert s.price.last_close_date == dt.date(2026, 12, 2)


async def test_dotted_share_class_uses_yahoo_symbol():
    symbols: list[str] = []
    s = await provider(symbols=symbols).get_snapshot("BRK.B")
    assert symbols == ["BRK-B"]
    assert s.ticker == "BRK.B"


async def test_stale_prices_and_currency_mismatch_are_warned():
    p = provider(
        info=recorded_info(financialCurrency="EUR"),
        now=dt.datetime(2027, 1, 15, tzinfo=dt.UTC),
    )
    warnings = (await p.get_snapshot("AAPL")).warnings
    assert any("stale" in w for w in warnings)
    assert any("EUR" in w for w in warnings)


async def test_etf_is_unsupported():
    with pytest.raises(UnsupportedSecurity, match="ETF"):
        await provider(info={"quoteType": "ETF"}).get_snapshot("SPY")


async def test_unknown_ticker():
    p = provider(info={"trailingPegRatio": None}, history=pd.DataFrame())
    with pytest.raises(TickerNotFound):
        await p.get_snapshot("ZZZZQ")


async def test_empty_history_for_known_company_is_an_error():
    with pytest.raises(MarketDataError, match="no price history"):
        await provider(history=pd.DataFrame()).get_snapshot("AAPL")


async def test_library_errors_are_wrapped_without_their_details(caplog):
    with pytest.raises(MarketDataError) as raised:
        await provider(error=RuntimeError("rate limited for 10.0.0.7")).get_snapshot("AAPL")

    assert str(raised.value) == "Yahoo Finance failed for AAPL (RuntimeError)"
    assert "rate limited for 10.0.0.7" in caplog.text


async def test_timeout():
    def slow(symbol):
        time.sleep(0.3)

    with pytest.raises(MarketDataError, match="timed out"):
        await YFinanceProvider(timeout_s=0.05, ticker_factory=slow).get_snapshot("AAPL")
