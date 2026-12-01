"""Market data from Yahoo Finance (free, no API key)."""
import logging
from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf

log = logging.getLogger(__name__)


def download(ticker: str, interval: str, period: str) -> pd.DataFrame:
    kw = {"period": period}
    if period.endswith("y") and period not in ("1y", "2y", "5y", "10y"):  # e.g. "16y"
        kw = {"start": (datetime.now(timezone.utc) - timedelta(days=int(period[:-1]) * 366)).strftime("%Y-%m-%d")}
    df = yf.download(ticker, interval=interval, auto_adjust=False, progress=False, threads=False, **kw)
    if df is None or df.empty:
        raise RuntimeError(f"No data for {ticker} {interval}")
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["Open", "High", "Low", "Close"])
    df["Volume"] = df["Volume"].fillna(0.0)
    df = df[(df["High"] >= df["Low"]) & (df["Close"] > 0)]
    if df.index.tz is None:
        df.index = df.index.tz_localize("UTC")
    return df[~df.index.duplicated(keep="last")].sort_index()


def drop_open_candle(df: pd.DataFrame, interval: str, now: datetime | None = None) -> pd.DataFrame:
    """Live signals must only use CLOSED candles."""
    now = now or datetime.now(timezone.utc)
    if df.empty:
        return df
    last = df.index[-1].tz_convert("UTC").to_pydatetime()
    length = timedelta(hours=1) if interval == "1h" else timedelta(days=1)
    if interval == "1d":
        # daily candle of date D is closed once the UTC day D is over
        if last.date() >= now.date():
            return df.iloc[:-1]
        return df
    if last + length > now:
        return df.iloc[:-1]
    return df
