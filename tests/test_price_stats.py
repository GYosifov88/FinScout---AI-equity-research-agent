import pandas as pd
import pytest

from app.tools.market import MarketDataError, compute_price_stats


def bars(start: str, end: str, closes=None) -> pd.DataFrame:
    idx = pd.bdate_range(start, end, tz="America/New_York")
    closes = closes if closes is not None else [100.0] * len(idx)
    return pd.DataFrame({"Close": closes, "Volume": [1000] * len(idx)}, index=idx)


def test_changes_are_fractions_against_close_on_or_before_cutoff():
    df = bars("2025-01-01", "2026-06-30")
    df.loc[df.index >= "2026-06-01", "Close"] = 110.0
    stats = compute_price_stats(df)
    assert stats.last_close == 110.0
    assert stats.last_close_date.isoformat() == "2026-06-30"
    assert stats.change_1m == pytest.approx(0.10)
    assert stats.change_1y == pytest.approx(0.10)
    assert stats.high_52w_close == 110.0
    assert stats.low_52w_close == 100.0
    assert stats.avg_daily_volume_3m == 1000
    assert len(stats.monthly_closes) == 13
    assert stats.monthly_closes["2026-06"] == 110.0


def test_short_history_leaves_long_periods_empty():
    stats = compute_price_stats(bars("2026-05-01", "2026-06-30"))
    assert stats.change_1m == pytest.approx(0.0)
    assert stats.change_3m is None
    assert stats.change_1y is None
    assert stats.high_52w_close is None
    assert stats.low_52w_close is None


def test_missing_closes_are_ignored():
    df = bars("2026-06-01", "2026-06-05", [10.0, 11.0, 12.0, 13.0, float("nan")])
    assert compute_price_stats(df).last_close == 13.0


def test_no_closes_raises():
    df = bars("2026-06-01", "2026-06-02", [float("nan")] * 2)
    with pytest.raises(MarketDataError):
        compute_price_stats(df)
