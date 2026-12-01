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


FAMILIES = {"trend": ("pullback", "breakout", "meanrev"), "smc": ("sweep", "ob", "sr")}
FAMILY_AR = {"trend": "اتباع الترند", "smc": "دعم/مقاومة وسيولة ومناطق البنوك"}


def smc_variants(base):
    out = []
    for tp, sl in itertools.product(TP_SETS[base.style], (1.0, 1.5)):
        for mode in ("sweep", "ob", "sr"):
            confls = ("none", "discount") if mode == "sr" else ("none", "discount", "sr")
            for trend, osob, confl, vol in itertools.product(("with", "any"), (0.0, 35.0), confls, (False, True)):
                out.append(replace(base, mode=mode, tp_r=tp, min_sl_atr=sl, trend=trend, osob=osob,
                                   confl=confl, vol_filter=vol))
    return out


def variants(base, family="trend"):
    if family == "smc":
        return smc_variants(base)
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
            if k in ("mode", "tp_r", "min_sl_atr", "adx_min", "rsi_pull", "breakout_n", "long_only",
                     "trend", "osob", "confl", "vol_filter")}


def score(s):
    if s.get("trades", 0) == 0:
        return -math.inf
    return s["expectancy_r"] * math.sqrt(s["trades"])


def _pick(rows, lo, hi):
    """Best variant using only trades that started in [lo, hi)."""
    best, best_score = None, -math.inf
    for sp, t in rows:
        part = t[(t["entry_time"] >= lo) & (t["entry_time"] < hi)]
        st = summarize(part)
        if st.get("trades", 0) >= 8 and st.get("profit_factor", 0) >= 1.2 and score(st) > best_score:
            best, best_score = (sp, t), score(st)
    return best


KEYS = ("trades", "win_rate", "profit_factor", "expectancy_r", "total_r", "t_stat")


def study(df, inst, base, bias=None, family="trend"):
    """Anchored walk-forward with two unseen test windows:
         fold A: choose on [start, 50%)  -> test on [50%, 75%)
         fold B: choose on [start, 75%)  -> test on [75%, 100%)
    The joined test trades form an honest out-of-sample record. Live trading uses
    the fold-B settings (validated on the most recent 25% of history).
    Approval needs that out-of-sample record to be clearly positive, not just lucky."""
    start = min(220, len(df) // 4)  # skip EMA200 warm-up
    span = len(df) - start
    t0 = df.index[start]
    c50, c75 = df.index[start + int(span * 0.50)], df.index[start + int(span * 0.75)]
    end = df.index[-1] + pd.Timedelta(days=1)
    rows = []
    for sp in variants(base, family):
        t = run_backtest(compute_signals(df, inst, sp, bias=bias), inst, sp)
        if not t.empty:
            rows.append((sp, t))
    if not rows:
        return {"trades": 0, "approved": False, "variants_tested": 0, "family": family}, base, pd.DataFrame()

    pa, pb = _pick(rows, t0, c50), _pick(rows, t0, c75)
    tests = []
    if pa:
        tests.append(pa[1][(pa[1]["entry_time"] >= c50) & (pa[1]["entry_time"] < c75)])
    if pb:
        tests.append(pb[1][pb[1]["entry_time"] >= c75])
    wf = pd.concat(tests) if tests else pd.DataFrame(columns=["R"])
    wf_s = summarize(wf) if len(wf) else {"trades": 0}
    fold_ok = all(len(x) and x["R"].mean() > 0 for x in tests) and len(tests) == 2

    chosen = pb or pa or max(rows, key=lambda r: score(summarize(r[1])))
    sp, t = chosen
    full = summarize(t)
    min_oos = 6 if base.style == "swing" else 12
    approved = bool(pb and fold_ok
                    and wf_s.get("trades", 0) >= min_oos
                    and wf_s.get("profit_factor", 0) >= 1.3
                    and wf_s.get("expectancy_r", -1) >= 0.1
                    and wf_s.get("t_stat", 0) >= 1.5
                    and full["trades"] >= QUALITY_GATE["min_trades"]
                    and full["profit_factor"] >= QUALITY_GATE["min_profit_factor"])
    tier_b = bool(not approved and pb and wf_s.get("trades", 0) >= 10
                  and wf_s.get("profit_factor", 0) >= 1.1 and wf_s.get("expectancy_r", -1) >= 0.05)
    res = dict(full)
    res.update({
        "approved": approved,
        "tier_b": tier_b,   # positive on unseen data but NOT statistically convincing
        "params": params_of(sp),
        "split_date": str(c50.date()),
        "out_of_sample": {k: wf_s.get(k) for k in KEYS},
        "variants_tested": len(rows),
        "family": family,
    })
    return res, sp, t
