"""Amadeus strategy: trend-following pullback with multiple confirmations.

A signal needs ALL of these (long side; short is the mirror image):
  1. Trend:    close > EMA200, EMA50 > EMA200 and EMA200 rising.
  2. Strength: ADX above a minimum (no signals in flat/choppy markets).
  3. Pullback: in the last 5 candles price came back to the EMA20/EMA50 zone
               and RSI cooled down below 45 (we buy dips, never chase).
  4. Trigger:  a bullish candle closes above the previous high with RSI back above 50.
  5. Not overextended: close is less than 1 ATR away from EMA20.
  6. Scalp only: the daily trend agrees and the candle is inside the liquid session.
  7. Live only: no high-impact USD news within the blackout window (see news.py).

Price-action / smart-money modes (see smc.py): "sr" (bounce from a support or
resistance level touched several times), "sweep" (liquidity grab / stop hunt
that closes back inside), "ob" (retest of an institutional order block).
Each can be combined with: trend filter, RSI overbought/oversold, confluence
(at S/R or in the discount/premium half of the range) and a volume spike.

Stop loss: below the 5-candle swing low minus 0.3 ATR, kept between min/max ATR.
Targets: TP1/TP2/TP3 at fixed multiples of the risk (R). After TP1 the stop
moves to break-even, so the rest of the trade is risk-free.
"""
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

from .config import Instrument, StyleParams
from .indicators import add_indicators
from .smc import smc_features

LOOKBACK = 5


def _rsi2(close: pd.Series) -> pd.Series:
    from .indicators import rsi
    return rsi(close, 2)


def daily_bias(daily: pd.DataFrame) -> pd.Series:
    """+1 bullish, -1 bearish, 0 neutral per day (uses only closed days)."""
    d = add_indicators(daily)
    bull = (d["Close"] > d["ema200"]) & (d["ema50"] > d["ema200"])
    bear = (d["Close"] < d["ema200"]) & (d["ema50"] < d["ema200"])
    bias = pd.Series(np.select([bull, bear], [1, -1], 0), index=d.index)
    return bias.shift(1)  # yesterday's close decides today's bias: no look-ahead


def compute_signals(df: pd.DataFrame, inst: Instrument, sp: StyleParams,
                    bias: Optional[pd.Series] = None) -> pd.DataFrame:
    d = add_indicators(df)
    c, h, l, o = d["Close"], d["High"], d["Low"], d["Open"]
    rising = d["ema200"] > d["ema200"].shift(10)
    falling = d["ema200"] < d["ema200"].shift(10)
    strong = d["adx"] > sp.adx_min
    rsi_floor = d["rsi"].rolling(LOOKBACK).min()
    rsi_ceil = d["rsi"].rolling(LOOKBACK).max()
    touch_long = (l.rolling(LOOKBACK).min() <= d["ema20"] + 0.25 * d["atr"])
    touch_short = (h.rolling(LOOKBACK).max() >= d["ema20"] - 0.25 * d["atr"])

    up_trend = (c > d["ema200"]) & (d["ema50"] > d["ema200"])
    dn_trend = (c < d["ema200"]) & (d["ema50"] < d["ema200"])
    struct_long = struct_short = None
    if sp.mode in ("sweep", "ob", "sr"):
        f = smc_features(df, d["atr"].to_numpy())
        d = d.join(f)
        rng = (h - l).replace(0, np.nan)
        if sp.mode == "sweep":
            long_ok = d["sw_long"].notna() & ((np.minimum(o, c) - l) >= 0.4 * rng)
            short_ok = d["sw_short"].notna() & ((h - np.maximum(o, c)) >= 0.4 * rng)
            struct_long, struct_short = l, h
        elif sp.mode == "ob":
            long_ok = d["ob_long_lo"].notna()
            short_ok = d["ob_short_lo"].notna()
            struct_long = np.minimum(l, d["ob_long_lo"].fillna(np.inf))
            struct_short = np.maximum(h, d["ob_short_hi"].fillna(-np.inf))
        else:
            long_ok = (d["sup_cnt"] >= 3) & (c > o) & ((np.minimum(o, c) - l) >= 0.3 * rng)
            short_ok = (d["res_cnt"] >= 3) & (c < o) & ((h - np.maximum(o, c)) >= 0.3 * rng)
            struct_long = np.minimum(l, d["sup_lvl"].fillna(np.inf))
            struct_short = np.maximum(h, d["res_lvl"].fillna(-np.inf))
        if sp.trend == "with":
            long_ok &= up_trend
            short_ok &= dn_trend
        if sp.osob > 0:
            long_ok &= d["rsi"].rolling(3).min() <= sp.osob
            short_ok &= d["rsi"].rolling(3).max() >= 100 - sp.osob
        if sp.confl == "discount":
            long_ok &= c < d["eq"]
            short_ok &= c > d["eq"]
        elif sp.confl == "sr" and sp.mode != "sr":
            long_ok &= (d["sup_lvl"].notna() | (d["sup_lvl"].rolling(3).count() > 0))
            short_ok &= (d["res_lvl"].notna() | (d["res_lvl"].rolling(3).count() > 0))
        if sp.vol_filter and float(df["Volume"].sum()) > 0:
            vspike = df["Volume"] > 1.2 * df["Volume"].rolling(20).mean()
            long_ok &= vspike
            short_ok &= vspike
    elif sp.mode == "breakout":
        hh = h.rolling(sp.breakout_n).max().shift(1)
        ll = l.rolling(sp.breakout_n).min().shift(1)
        long_ok = up_trend & strong & (c > hh) & (c.shift(1) <= hh.shift(1)) & ((c - d["ema20"]) < 2.0 * d["atr"])
        short_ok = dn_trend & strong & (c < ll) & (c.shift(1) >= ll.shift(1)) & ((d["ema20"] - c) < 2.0 * d["atr"])
    elif sp.mode == "meanrev":
        r2 = _rsi2(c)
        long_ok = up_trend & rising & (r2 < 10) & (c > d["ema200"] + 0.5 * d["atr"])
        short_ok = dn_trend & falling & (r2 > 90) & (c < d["ema200"] - 0.5 * d["atr"])
    else:
        long_ok = (up_trend & rising & strong
                   & touch_long & (rsi_floor < sp.rsi_pull)
                   & (c > h.shift(1)) & (c > o) & (d["rsi"] > 50) & (d["rsi"] > d["rsi"].shift(1))
                   & ((c - d["ema20"]) < 1.0 * d["atr"]))
        short_ok = (dn_trend & falling & strong
                    & touch_short & (rsi_ceil > 100 - sp.rsi_pull)
                    & (c < l.shift(1)) & (c < o) & (d["rsi"] < 50) & (d["rsi"] < d["rsi"].shift(1))
                    & ((d["ema20"] - c) < 1.0 * d["atr"]))
    if sp.long_only:
        short_ok = short_ok & False

    if sp.style == "scalp":
        if bias is not None and sp.trend == "with":
            b = bias.dropna()
            bidx = b.index.tz_convert(None) if b.index.tz is not None else b.index
            bdf = (pd.DataFrame({"t": bidx.normalize().astype("datetime64[ns]"), "bias": b.values})
                   .drop_duplicates("t", keep="last").sort_values("t"))
            hidx = d.index.tz_convert(None) if d.index.tz is not None else d.index
            hdf = pd.DataFrame({"t": hidx.astype("datetime64[ns]"), "pos": np.arange(len(d))})
            m = pd.merge_asof(hdf.sort_values("t"), bdf, on="t", direction="backward").sort_values("pos")
            mapped = pd.Series(m["bias"].values, index=d.index)
            long_ok &= mapped == 1
            short_ok &= mapped == -1
        hrs = d.index.tz_convert("UTC").hour if d.index.tz is not None else d.index.hour
        start, end = inst.trade_hours_utc
        in_session = pd.Series((hrs >= start) & (hrs < end), index=d.index)
        long_ok &= in_session
        short_ok &= in_session

    d["signal"] = np.select([long_ok.fillna(False), short_ok.fillna(False)], [1, -1], 0)

    # Stop-loss distance
    if struct_long is not None:   # stop just beyond the swept wick / order block / level
        swing_low = struct_long - 0.2 * d["atr"]
        swing_high = struct_short + 0.2 * d["atr"]
    else:
        swing_low = l.rolling(LOOKBACK).min() - 0.3 * d["atr"]
        swing_high = h.rolling(LOOKBACK).max() + 0.3 * d["atr"]
    raw = np.where(d["signal"] == 1, c - swing_low, np.where(d["signal"] == -1, swing_high - c, np.nan))
    d["sl_dist"] = np.clip(raw, sp.min_sl_atr * d["atr"], sp.max_sl_atr * d["atr"])
    d.iloc[:220, d.columns.get_loc("signal")] = 0  # need EMA200 warm-up
    return d


@dataclass
class TradeSignal:
    instrument: str
    style: str
    direction: int          # 1 buy, -1 sell
    entry: float
    sl: float
    tps: tuple
    sl_dist: float
    bar_time: pd.Timestamp
    atr: float
    adx: float
    rsi: float
    reasons: tuple = ()
    family: str = "trend"
    tier: str = "A"

    @property
    def side_ar(self):
        return "شراء BUY 🟢" if self.direction == 1 else "بيع SELL 🔴"

    @property
    def uid(self):
        return f"{self.instrument}-{self.style}-{self.family}-{self.bar_time.isoformat()}-{self.direction}"


def build_signal(d: pd.DataFrame, i: int, inst: Instrument, sp: StyleParams) -> TradeSignal:
    row = d.iloc[i]
    direction = int(row["signal"])
    entry = float(row["Close"])
    dist = float(row["sl_dist"])
    sl = entry - direction * dist
    tps = tuple(round(entry + direction * r * dist, inst.digits) for r in sp.tp_r)
    return TradeSignal(inst.key, sp.style, direction, round(entry, inst.digits), round(sl, inst.digits),
                       tps, dist, d.index[i], float(row["atr"]), float(row["adx"]), float(row["rsi"]),
                       tuple(explain(d, i, sp, direction, inst.digits)))


def explain(d: pd.DataFrame, i: int, sp: StyleParams, direction: int, digits: int) -> list:
    """Human-readable reasons (Arabic) for why this trade was taken."""
    row = d.iloc[i]
    f = lambda x: f"{x:,.{digits}f}"
    g = lambda k: row[k] if k in row.index and pd.notna(row[k]) else None
    buy = direction == 1
    out = []
    if sp.mode == "sweep":
        lvl = g("sw_long" if buy else "sw_short")
        eq = g("sw_long_eq" if buy else "sw_short_eq") or 0
        where = "تحت قاع" if buy else "فوق قمة"
        extra = f" ({int(eq)} قيعان/قمم متساوية = سيولة كبيرة)" if eq >= 2 else ""
        out.append(f"💧 سحب سيولة {where} {f(lvl)} ثم إغلاق عكسي (ضرب أوامر الوقف ثم ارتداد){extra}")
    elif sp.mode == "ob":
        lo, hi = g("ob_long_lo" if buy else "ob_short_lo"), g("ob_long_hi" if buy else "ob_short_hi")
        out.append(f"🏦 رجوع لمنطقة دخول البنوك (Order Block) {f(lo)} - {f(hi)} بعد كسر هيكل السوق")
        if g("ob_long_fvg" if buy else "ob_short_fvg"):
            out.append("⚡ يوجد فجوة سعرية FVG تدعم المنطقة")
    elif sp.mode == "sr":
        lvl, cnt = (g("sup_lvl"), g("sup_cnt")) if buy else (g("res_lvl"), g("res_cnt"))
        out.append(f"🧱 ارتداد من {'دعم' if buy else 'مقاومة'} قوي {f(lvl)} (لمسه السعر {int(cnt)} مرات)")
    elif sp.mode == "breakout":
        out.append(f"🚀 اختراق أعلى/أدنى سعر لآخر {sp.breakout_n} شمعة مع الترند")
    elif sp.mode == "meanrev":
        out.append("↩️ تصحيح حاد داخل ترند صاعد (RSI-2 متشبع) وارتداد متوقع")
    else:
        out.append("📈 تصحيح لمنطقة المتوسطات داخل ترند واضح ثم شمعة تأكيد")
    if sp.mode in ("sweep", "ob"):
        lvl = g("sup_lvl" if buy else "res_lvl")
        if lvl:
            out.append(f"🧱 عند {'دعم' if buy else 'مقاومة'} {f(lvl)}")
    rsi = float(row["rsi"])
    if (buy and rsi <= 35) or (not buy and rsi >= 65):
        out.append(f"📉 تشبع {'بيعي' if buy else 'شرائي'}: RSI {rsi:.0f}")
    else:
        out.append(f"RSI {rsi:.0f}")
    if sp.confl == "discount":
        out.append("💲 السعر في منطقة " + ("الخصم (النصف الرخيص من المدى)" if buy else "الغلاء (النصف المرتفع من المدى)"))
    if sp.vol_filter:
        out.append("📊 فوليوم أعلى من المعدل (دخول أحجام كبيرة)")
    ema200 = float(row["ema200"])
    trend_ok = (row["Close"] > ema200) if buy else (row["Close"] < ema200)
    out.append("🧭 مع الترند العام (EMA200)" if trend_ok else "🧭 عكس الترند العام: الصفقة أخطر، التزم بالوقف")
    tgt = g("last_ph" if buy else "last_pl")
    if tgt and ((buy and tgt > row["Close"]) or (not buy and tgt < row["Close"])):
        out.append(f"🎯 سيولة مستهدفة عند {'القمة' if buy else 'القاع'} {f(tgt)}")
    return out
