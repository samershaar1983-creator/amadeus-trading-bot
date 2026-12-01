"""Walk-forward study: try a small, fixed menu of strategy variants per setup,
pick the best on the first 60% of history (in-sample) and only approve it if it
ALSO works on the last 40% that it never saw (out-of-sample).
This is what keeps the bot from publishing curve-fitted, random-looking trades."""
import itertools
import math
from dataclasses import asdict, replace

import pandas as pd

from .backtest import run_backtest, summarize
from .config import QUALITY_GATE
from .strategy import compute_signals

TP_SETS = {
    "swing": [(1.0, 2.0, 3.0), (0.8, 1.6, 2.4), (1.5, 3.0, 4.5)],
    "scalp": [(1.0, 1.5, 2.0), (0.8, 1.5, 2.2), (1.0, 2.0, 3.0)],
}
SPLIT = 0.6


def variants(base):
    out = []
    bo_n = (20, 55) if base.style == "swing" else (24, 48)
    for tp, sl in itertools.product(TP_SETS[base.style], (1.0, 1.5)):
        for rp, adx in itertools.product((40, 45, 50), (15, 20, 25)):
            out.append(replace(base, mode="pullback", tp_r=tp, min_sl_atr=sl, rsi_pull=rp, adx_min=adx))
        for n, adx in itertools.product(bo_n, (15, 20, 25)):
            out.append(replace(base, mode="breakout", tp_r=tp, min_sl_atr=sl, breakout_n=n, adx_min=adx))
        for lo in (True, False):
            out.append(replace(base, mode="meanrev", tp_r=tp, min_sl_atr=sl, long_only=lo))
    return out


def params_of(sp) -> dict:
    p = asdict(sp)
    return {k: (list(v) if isinstance(v, tuple) else v) for k, v in p.items()
            if k in ("mode", "tp_r", "min_sl_atr", "adx_min", "rsi_pull", "breakout_n", "long_only")}


def score(s):
    if s.get("trades", 0) == 0:
        return -math.inf
    return s["expectancy_r"] * math.sqrt(s["trades"])


def study(df, inst, base, bias=None):
    cut = df.index[int(len(df) * SPLIT)]
    rows = []
    for sp in variants(base):
        d = compute_signals(df, inst, sp, bias=bias)
        t = run_backtest(d, inst, sp)
        if t.empty:
            continue
        ins, oos = t[t["entry_time"] < cut], t[t["entry_time"] >= cut]
        rows.append((sp, summarize(ins), summarize(oos), summarize(t), t))
    cands = [r for r in rows if r[1].get("trades", 0) >= 8 and r[1].get("profit_factor", 0) >= 1.2]
    cands.sort(key=lambda r: score(r[1]), reverse=True)
    top5 = cands[:5]
    robust = sum(1 for r in top5 if r[2].get("trades", 0) >= 4 and r[2].get("profit_factor", 0) >= 1.1)
    if not cands:
        best = max(rows, key=lambda r: score(r[3])) if rows else None
        if best is None:
            return {"trades": 0, "approved": False, "variants_tested": 0}, base, pd.DataFrame()
        sp, ins, oos, full, t = best
        approved = False
    else:
        sp, ins, oos, full, t = cands[0]
        approved = (oos.get("trades", 0) >= 4 and oos.get("profit_factor", 0) >= 1.1
                    and full["trades"] >= QUALITY_GATE["min_trades"]
                    and full["profit_factor"] >= QUALITY_GATE["min_profit_factor"]
                    and full["expectancy_r"] >= QUALITY_GATE["min_expectancy_r"])
    res = dict(full)
    res.update({
        "approved": bool(approved),
        "params": params_of(sp),
        "split_date": str(cut.date()),
        "in_sample": {k: ins.get(k) for k in ("trades", "win_rate", "profit_factor", "expectancy_r", "total_r")},
        "out_of_sample": {k: oos.get(k) for k in ("trades", "win_rate", "profit_factor", "expectancy_r", "total_r")},
        "variants_tested": len(rows),
        "top5_passing_oos": robust,
    })
    return res, sp, t
