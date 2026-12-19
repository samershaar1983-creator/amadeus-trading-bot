"""Instrument and strategy settings for Amadeus trading bot."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Instrument:
    key: str            # internal name shown to the user
    name_ar: str
    ticker: str         # Yahoo Finance ticker used for data
    contract_size: float  # units of the asset per 1.0 lot (broker dependent!)
    min_lot: float
    lot_step: float
    cost: float         # round-trip spread + commission, in price units, used in the backtest
    trade_hours_utc: tuple = (0, 24)  # session filter for scalp signals
    digits: int = 2


# NOTE: contract sizes follow the most common CFD specs. Check your broker's
# contract specification and edit these if they differ.
INSTRUMENTS = {
    "XAUUSD": Instrument("XAUUSD", "الذهب", "GC=F", contract_size=100, min_lot=0.01,
                         lot_step=0.01, cost=0.40, trade_hours_utc=(7, 20), digits=2),
    "NAS100": Instrument("NAS100", "ناسداك 100", "^NDX", contract_size=1, min_lot=0.01,
                         lot_step=0.01, cost=2.0, trade_hours_utc=(13, 20), digits=1),
    "BTCUSD": Instrument("BTCUSD", "بيتكوين", "BTC-USD", contract_size=1, min_lot=0.01,
                         lot_step=0.01, cost=30.0, trade_hours_utc=(0, 24), digits=0),
    "ETHUSD": Instrument("ETHUSD", "إيثيريوم", "ETH-USD", contract_size=1, min_lot=0.01,
                         lot_step=0.01, cost=3.0, trade_hours_utc=(0, 24), digits=2),
    "EURUSD": Instrument("EURUSD", "يورو/دولار", "EURUSD=X", contract_size=100000, min_lot=0.01,
                         lot_step=0.01, cost=0.00012, trade_hours_utc=(7, 17), digits=5),
    "GBPUSD": Instrument("GBPUSD", "باوند/دولار", "GBPUSD=X", contract_size=100000, min_lot=0.01,
                         lot_step=0.01, cost=0.00018, trade_hours_utc=(7, 17), digits=5),
    "USOIL": Instrument("USOIL", "النفط الأمريكي", "CL=F", contract_size=1000, min_lot=0.01,
                        lot_step=0.01, cost=0.05, trade_hours_utc=(13, 20), digits=2),
    "XAGUSD": Instrument("XAGUSD", "الفضة", "SI=F", contract_size=5000, min_lot=0.01,
                         lot_step=0.01, cost=0.03, trade_hours_utc=(7, 20), digits=3),
    "US500": Instrument("US500", "S&P 500", "^GSPC", contract_size=1, min_lot=0.01,
                        lot_step=0.01, cost=0.8, trade_hours_utc=(13, 20), digits=1),
    "US30": Instrument("US30", "داو جونز", "^DJI", contract_size=1, min_lot=0.01,
                       lot_step=0.01, cost=3.0, trade_hours_utc=(13, 20), digits=0),
}


import os as _os

# Instruments the bot actually scans and studies. Override with env ACTIVE_INSTRUMENTS="XAUUSD,NAS100,..."
ACTIVE = [k.strip() for k in _os.environ.get("ACTIVE_INSTRUMENTS", "XAUUSD,NAS100,BTCUSD").split(",")
          if k.strip() in INSTRUMENTS]
# Setups paused by the user even if the study approves them, e.g. "BTCUSD:scalp" (all families) or
# "BTCUSD:scalp:smc". Override with env PAUSED_SETUPS (empty string = nothing paused).
PAUSED = [k.strip() for k in _os.environ.get("PAUSED_SETUPS", "BTCUSD:scalp").split(",") if k.strip()]


@dataclass(frozen=True)
class StyleParams:
    style: str            # "swing" or "scalp"
    interval: str         # data interval for signals
    period: str           # history to download
    tp_r: tuple           # TP1/TP2/TP3 as multiples of risk (R)
    max_bars: int         # close trade after this many bars if nothing hit
    min_sl_atr: float = 1.0
    max_sl_atr: float = 3.0
    adx_min: float = 20.0
    mode: str = "pullback"   # pullback | breakout | meanrev
    rsi_pull: float = 45.0    # pullback depth (RSI must cool below this)
    breakout_n: int = 20      # breakout lookback
    long_only: bool = False
    # price-action / smart-money options (modes: sweep | ob | sr)
    trend: str = "with"       # "with": only trade with the EMA200 / daily trend, "any": also counter-trend
    osob: float = 0.0         # >0: require RSI oversold (<= osob) for buys / overbought (>= 100-osob) for sells
    confl: str = "none"       # extra confluence: none | sr (at support/resistance) | discount (cheap half of range)
    vol_filter: bool = False  # require above-average volume on the signal candle


STYLES = {
    # Swing: daily candles, ~15 years traded (more history = fewer lucky results)
    "swing": StyleParams("swing", "1d", "16y", tp_r=(1.0, 2.0, 3.0), max_bars=30),
    # Scalp/intraday: 1h candles. Yahoo only serves ~730 days of hourly data,
    # so the scalp backtest covers 2 years (the daily trend filter still uses 5y).
    "scalp": StyleParams("scalp", "1h", "730d", tp_r=(1.0, 1.5, 2.0), max_bars=24,
                         min_sl_atr=1.2, max_sl_atr=3.0, adx_min=22.0),
}

# A setup is only published if its own backtest passed these quality gates.
QUALITY_GATE = {
    "min_trades": 15,
    "min_profit_factor": 1.15,
    "min_expectancy_r": 0.05,
}

RISK_LIMITS = {"min_pct": 0.1, "max_pct": 3.0, "default_pct": 1.0}

# Do not open new signals this many minutes before/after high-impact USD news
NEWS_BLACKOUT_MIN = 60
