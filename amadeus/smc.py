"""Price-action / "smart money" features, computed without look-ahead.

  * Swing points (fractals): a high/low that is the extreme of k candles on each
    side. It is only known k candles later, so it is only used from then on.
  * Support / resistance: price levels where several swing points cluster
    (old resistance can become support and vice versa).
  * Liquidity sweep (stop hunt): price spikes below a recent untouched swing
    low, where retail stop losses sit, then closes back above it. This is the
    classic footprint of large players filling big orders.
  * Order block (OB): the last opposite candle before a strong "displacement"
    candle that breaks structure. Institutions often defend this zone when price
    returns to it. A fair value gap (FVG) next to it makes it stronger.
  * Premium / discount: whether price is in the upper or lower half of the
    recent range (big players buy in discount, sell in premium).
"""
import numpy as np
import pandas as pd

_cache: dict = {}


def smc_features(df: pd.DataFrame, atr: np.ndarray, k: int = 3, window: int = 150,
                 tol_atr: float = 0.5, ob_life: int = 40, disp_atr: float = 1.2) -> pd.DataFrame:
    key = (id(df), len(df), df.index[-1], k)
    if key in _cache:
        return _cache[key]
    o, h, l, c = (df[x].to_numpy(dtype=float) for x in ("Open", "High", "Low", "Close"))
    n = len(df)
    nan = lambda: np.full(n, np.nan)
    sup_lvl, sup_cnt, res_lvl, res_cnt = nan(), np.zeros(n), nan(), np.zeros(n)
    sw_long, sw_long_eq, sw_short, sw_short_eq = nan(), np.zeros(n), nan(), np.zeros(n)
    ob_long_lo, ob_long_hi, ob_short_lo, ob_short_hi = nan(), nan(), nan(), nan()
    ob_long_fvg, ob_short_fvg = np.zeros(n, bool), np.zeros(n, bool)
    last_ph, last_pl = nan(), nan()

    pivots = []           # (pivot_idx, price, +1 high / -1 low)
    obs_long, obs_short = [], []  # dicts: lo, hi, start, fvg
    cur_ph = cur_pl = np.nan
    for i in range(n):
        p = i - k
        if p >= k:
            if h[p] >= h[p - k:i + 1].max():
                pivots.append((p, h[p], 1))
                cur_ph = h[p]
            if l[p] <= l[p - k:i + 1].min():
                pivots.append((p, l[p], -1))
                cur_pl = l[p]
        while pivots and pivots[0][0] < i - window:
            pivots.pop(0)
        last_ph[i], last_pl[i] = cur_ph, cur_pl
        a = atr[i]
        if not np.isfinite(a) or a <= 0 or not pivots:
            continue
        tol = tol_atr * a
        prices = np.fromiter((pv[1] for pv in pivots), float)

        # --- support / resistance touched by this candle
        near = prices[np.abs(prices - l[i]) <= tol]
        if len(near) >= 2 and c[i] > near.mean():
            sup_lvl[i], sup_cnt[i] = near.mean(), len(near)
        near = prices[np.abs(prices - h[i]) <= tol]
        if len(near) >= 2 and c[i] < near.mean():
            res_lvl[i], res_cnt[i] = near.mean(), len(near)

        # --- liquidity sweeps of untouched recent swing points
        lows = [pv for pv in pivots if pv[2] == -1][-4:]
        swept = [pv for pv in lows if l[i] < pv[1] < c[i] and (pv[0] + 1 >= i or l[pv[0] + 1:i].min() > pv[1])]
        if swept:
            lvl = min(pv[1] for pv in swept)
            sw_long[i] = lvl
            sw_long_eq[i] = int(np.sum(np.abs(prices[[pv[2] == -1 for pv in pivots]] - lvl) <= tol))
        highs = [pv for pv in pivots if pv[2] == 1][-4:]
        swept = [pv for pv in highs if h[i] > pv[1] > c[i] and (pv[0] + 1 >= i or h[pv[0] + 1:i].max() < pv[1])]
        if swept:
            lvl = max(pv[1] for pv in swept)
            sw_short[i] = lvl
            sw_short_eq[i] = int(np.sum(np.abs(prices[[pv[2] == 1 for pv in pivots]] - lvl) <= tol))

        # --- order blocks: retest of an active zone
        for ob in list(obs_long):
            if i - ob["start"] > ob_life or c[i] < ob["lo"]:
                obs_long.remove(ob)
            elif i > ob["start"] and l[i] <= ob["hi"] and c[i] > ob["lo"] and c[i] > o[i]:
                ob_long_lo[i], ob_long_hi[i], ob_long_fvg[i] = ob["lo"], ob["hi"], ob["fvg"]
                obs_long.remove(ob)
                break
        for ob in list(obs_short):
            if i - ob["start"] > ob_life or c[i] > ob["hi"]:
                obs_short.remove(ob)
            elif i > ob["start"] and h[i] >= ob["lo"] and c[i] < ob["hi"] and c[i] < o[i]:
                ob_short_lo[i], ob_short_hi[i], ob_short_fvg[i] = ob["lo"], ob["hi"], ob["fvg"]
                obs_short.remove(ob)
                break

        # --- new order blocks: displacement candle j=i-1 confirmed at i (FVG needs candle i)
        j = i - 1
        if j >= 4 and np.isfinite(atr[j]):
            body = c[j] - o[j]
            ref_ph, ref_pl = last_ph[j - 1], last_pl[j - 1]
            if body >= disp_atr * atr[j] and np.isfinite(ref_ph) and c[j] > ref_ph:
                for m in (j - 1, j - 2, j - 3):
                    if c[m] < o[m]:
                        obs_long.append({"lo": l[m], "hi": max(o[m], c[m]), "start": i, "fvg": l[i] > h[j - 1]})
                        break
            if -body >= disp_atr * atr[j] and np.isfinite(ref_pl) and c[j] < ref_pl:
                for m in (j - 1, j - 2, j - 3):
                    if c[m] > o[m]:
                        obs_short.append({"lo": min(o[m], c[m]), "hi": h[m], "start": i, "fvg": h[i] < l[j - 1]})
                        break

    out = pd.DataFrame({
        "sup_lvl": sup_lvl, "sup_cnt": sup_cnt, "res_lvl": res_lvl, "res_cnt": res_cnt,
        "sw_long": sw_long, "sw_long_eq": sw_long_eq, "sw_short": sw_short, "sw_short_eq": sw_short_eq,
        "ob_long_lo": ob_long_lo, "ob_long_hi": ob_long_hi, "ob_long_fvg": ob_long_fvg,
        "ob_short_lo": ob_short_lo, "ob_short_hi": ob_short_hi, "ob_short_fvg": ob_short_fvg,
        "last_ph": last_ph, "last_pl": last_pl,
    }, index=df.index)
    rng_hi = df["High"].rolling(50).max()
    rng_lo = df["Low"].rolling(50).min()
    out["eq"] = (rng_hi + rng_lo) / 2
    if len(_cache) > 64:
        _cache.clear()
    _cache[key] = out
    return out
