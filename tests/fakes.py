"""Offline stand-ins for yfinance, backed by a response recorded from AAPL on 2026-12-03."""

import datetime as dt
import json
from pathlib import Path

import pandas as pd

from app.tools.yfinance_provider import YFinanceProvider

FIXTURES = Path(__file__).parent / "fixtures" / "yfinance"
RECORDED_AT = dt.datetime(2026, 12, 3, 9, 30, tzinfo=dt.UTC)


def recorded_info(**overrides) -> dict:
    info = json.loads((FIXTURES / "AAPL_info.json").read_text(encoding="utf-8"))
    return {**info, **overrides}


def recorded_history() -> pd.DataFrame:
    df = pd.read_csv(FIXTURES / "AAPL_history.csv")
    index = pd.to_datetime(df.pop("Date"), utc=True).dt.tz_convert("America/New_York")
    return df.set_index(pd.DatetimeIndex(index))


class FakeTicker:
    def __init__(self, info: dict, history: pd.DataFrame, error: Exception | None = None):
        self._info, self._history, self._error = info, history, error

    @property
    def info(self) -> dict:
        if self._error:
            raise self._error
        return self._info

    def history(self, **kwargs) -> pd.DataFrame:
        return self._history


def provider(info=None, history=None, error=None, now=RECORDED_AT, symbols=None, **kwargs):
    info = recorded_info() if info is None else info
    history = recorded_history() if history is None else history

    def factory(symbol: str) -> FakeTicker:
        if symbols is not None:
            symbols.append(symbol)
        return FakeTicker(info, history, error)

    return YFinanceProvider(ticker_factory=factory, now=lambda: now, **kwargs)
