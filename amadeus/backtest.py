"""Event-driven backtest with TP1/TP2/TP3 partial exits.

Rules (deliberately conservative):
  * Entry at the NEXT candle's open after the signal candle closes.
  * Costs (spread + commission) are subtracted from every trade.
  * Position is split in 3 equal parts, one closed at each TP.
  * After TP1 the stop moves to break-even.
  * If stop and target are both inside the same candle, we assume the STOP hit first.
  * Only one open trade per instrument/style at a time.
  * Trade is closed at market after `max_bars` candles.
"""
import math

import numpy as np
import pandas as pd

from .config import Instrument, StyleParams


def run_backtest(d: pd.DataFrame, inst: Instrument, sp: StyleParams) -> pd.DataFrame:
    o, h, l, c = (d[k].to_numpy() for k in ("Open", "High", "Low", "Close"))
    sig, dist_arr = d["signal"].to_numpy(), d["sl_dist"].to_numpy()
    trades, i, n = [], 0, len(d)
    while i < n - 1:
        if sig[i] == 0 or not np.isfinite(dist_arr[i]):
            i += 1
            continue
        direc, dist = int(sig[i]), float(dist_arr[i])
        entry = o[i + 1]
        stop = entry - direc * dist
        tps = [entry + direc * r * dist for r in sp.tp_r]
        open_parts, realized, tp_hit = 3, 0.0, 0
        j, exit_reason = i + 1, "time"
        last = min(n - 1, i + sp.max_bars)
        while j <= last and open_parts > 0:
            hit_stop = (l[j] <= stop) if direc == 1 else (h[j] >= stop)
            if hit_stop:
                realized += open_parts * direc * (stop - entry) / dist
                open_parts, exit_reason = 0, ("breakeven" if tp_hit else "stop")
                break
            for k in range(tp_hit, 3):
                reached = (h[j] >= tps[k]) if direc == 1 else (l[j] <= tps[k])
                if not reached:
                    break
                realized += sp.tp_r[k]
                open_parts -= 1
                tp_hit = k + 1
                if tp_hit == 1:
                    stop = entry  # break-even
            if open_parts == 0:
                exit_reason = "tp3"
                break
            j += 1
        if open_parts > 0:
            j = min(j, last)
            realized += open_parts * direc * (c[j] - entry) / dist
        r = realized / 3 - inst.cost / dist
        trades.append({
            "entry_time": d.index[i + 1], "exit_time": d.index[min(j, n - 1)], "direction": direc,
            "entry": entry, "sl_dist": dist, "tp_hit": tp_hit, "exit": exit_reason, "R": r,
        })
        i = max(j, i + 1)  # wait for this trade to finish before the next one
    return pd.DataFrame(trades)


def summarize(trades: pd.DataFrame, risk_pct: float = 1.0) -> dict:
    if trades.empty:
        return {"trades": 0}
    r = trades["R"]
    wins, losses = r[r > 0], r[r <= 0]
    eq = (1 + risk_pct / 100 * r).cumprod()
    cum_r = r.cumsum()
    dd_r = float((cum_r - cum_r.cummax()).min())
    dd_pct = float(((eq - eq.cummax()) / eq.cummax()).min() * 100)
    years = (trades["exit_time"].iloc[-1] - trades["entry_time"].iloc[0]).days / 365.25
    pf = float(wins.sum() / -losses.sum()) if losses.sum() < 0 else math.inf
    per_year = trades.assign(year=pd.to_datetime(trades["entry_time"]).dt.year).groupby("year")["R"].agg(["count", "sum"])
    streak = longest = 0
    for x in r:
        streak = streak + 1 if x <= 0 else 0
        longest = max(longest, streak)
    return {
        "trades": int(len(r)),
        "years": round(years, 2),
        "trades_per_month": round(len(r) / max(years * 12, 1), 2),
        "win_rate": round(100 * len(wins) / len(r), 1),
        "tp1_rate": round(100 * (trades["tp_hit"] >= 1).mean(), 1),
        "tp2_rate": round(100 * (trades["tp_hit"] >= 2).mean(), 1),
        "tp3_rate": round(100 * (trades["tp_hit"] >= 3).mean(), 1),
        "expectancy_r": round(float(r.mean()), 3),
        "t_stat": round(float(r.mean() / (r.std(ddof=1) / math.sqrt(len(r)))), 2) if len(r) > 2 and r.std(ddof=1) > 0 else 0.0,
        "total_r": round(float(r.sum()), 2),
        "profit_factor": round(pf, 2) if math.isfinite(pf) else 99.0,
        "max_dd_r": round(dd_r, 2),
        "max_dd_pct": round(dd_pct, 2),
        "return_pct": round(float((eq.iloc[-1] - 1) * 100), 2),
        "max_losing_streak": int(longest),
        "per_year": {int(y): {"trades": int(v["count"]), "R": round(float(v["sum"]), 2)} for y, v in per_year.iterrows()},
    }
