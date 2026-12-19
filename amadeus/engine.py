"""Glue: backtest all setups, scan for live signals, format messages."""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from dataclasses import replace

from .research import FAMILIES, FAMILY_AR, study
from .config import ACTIVE, PAUSED, INSTRUMENTS, NEWS_BLACKOUT_MIN, QUALITY_GATE, STYLES
from .data import download, drop_open_candle
from .news import in_blackout
from .risk import lot_size
from .strategy import build_signal, compute_signals, daily_bias

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results" / "backtest_results.json"


def passes_gate(s: dict) -> bool:
    return (s.get("trades", 0) >= QUALITY_GATE["min_trades"]
            and s.get("profit_factor", 0) >= QUALITY_GATE["min_profit_factor"]
            and s.get("expectancy_r", -1) >= QUALITY_GATE["min_expectancy_r"])


def full_backtest(save_trades: bool = True) -> dict:
    out = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="minutes"), "setups": {}}
    for key, inst in ((k, INSTRUMENTS[k]) for k in ACTIVE):
        try:
            _study_instrument(key, inst, out, save_trades)
        except Exception:
            log.exception("study failed for %s", key)
    RESULTS.parent.mkdir(exist_ok=True)
    RESULTS.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    return out


def _study_instrument(key, inst, out, save_trades):
    if True:
        daily = download(inst.ticker, "1d", STYLES["swing"].period)
        bias = daily_bias(daily)
        for style, sp in STYLES.items():
            df = daily if style == "swing" else download(inst.ticker, sp.interval, sp.period)
            for fam in FAMILIES:
                s, _, trades = study(df, inst, sp, bias=bias if style == "scalp" else None, family=fam)
                s["data_from"] = str(trades["entry_time"].iloc[0].date()) if not trades.empty else str(df.index[0].date())
                s["data_to"] = str(df.index[-1].date())
                out["setups"][f"{key}:{style}:{fam}"] = s
                log.info("%s %s %s -> %s", key, style, fam, {k: s.get(k) for k in ("trades", "win_rate", "profit_factor", "expectancy_r", "approved")})
                if save_trades and not trades.empty:
                    (ROOT / "results").mkdir(exist_ok=True)
                    trades.to_csv(ROOT / "results" / f"trades_{key}_{style}_{fam}.csv", index=False)


def params_for(key: str, style: str, results: dict, family: str = "trend"):
    p = results.get("setups", {}).get(f"{key}:{style}:{family}", {}).get("params")
    if not p:
        return STYLES[style]
    p = dict(p)
    p["tp_r"] = tuple(p["tp_r"])
    return replace(STYLES[style], **p)


def tier_of(st: dict) -> str | None:
    """A = proven, B = positive on unseen data but not convincing,
    C = experimental: barely positive / very few unseen trades. Setups that LOST on unseen data are never sent."""
    if st.get("approved"):
        return "A"
    if st.get("tier_b"):
        return "B"
    o = st.get("out_of_sample") or {}
    if (o.get("trades") or 0) >= 3 and (o.get("expectancy_r") or -1) > 0:
        return "C"
    return None


RISK_FACTOR = {"A": 1.0, "B": 0.5, "C": 0.25}


def load_results() -> dict:
    if RESULTS.exists():
        return json.loads(RESULTS.read_text())
    return {"setups": {}}


def scan(results: dict | None = None, ignore_news: bool = False, include_b: bool = False) -> tuple[list, list]:
    """Return (signals, notes). Only setups that passed the backtest gate are scanned."""
    results = results or load_results()
    signals, notes = [], []
    ev = None if ignore_news else in_blackout(NEWS_BLACKOUT_MIN)
    if ev:
        notes.append(f"⛔ لا صفقات جديدة: خبر قوي قريب ({ev['title']})")
        return signals, notes
    for key, inst in ((k, INSTRUMENTS[k]) for k in ACTIVE):
        def ok(st):
            t = tier_of(st)
            return t == "A" or (include_b and t in ("B", "C"))
        combos = [(s, fam) for s in STYLES for fam in FAMILIES
                  if ok(results["setups"].get(f"{key}:{s}:{fam}", {}))
                  and f"{key}:{s}" not in PAUSED and f"{key}:{s}:{fam}" not in PAUSED]
        if not combos:
            continue
        try:
            daily = drop_open_candle(download(inst.ticker, "1d", "2y"), "1d")
            bias = daily_bias(daily)
            hourly = None
            seen = set()
            for style, fam in combos:
                sp = params_for(key, style, results, fam)
                if style == "scalp" and hourly is None:
                    hourly = drop_open_candle(download(inst.ticker, "1h", "60d"), "1h")
                df = daily if style == "swing" else hourly
                d = compute_signals(df, inst, sp, bias=bias if style == "scalp" else None)
                if len(d) and d["signal"].iloc[-1] != 0:
                    sig = build_signal(d, len(d) - 1, inst, sp)
                    sig.family = fam
                    sig.tier = tier_of(results["setups"][f"{key}:{style}:{fam}"])
                    if (style, sig.direction) not in seen:   # one message per setup/direction
                        seen.add((style, sig.direction))
                        signals.append(sig)
        except Exception as exc:
            log.exception("scan failed for %s", key)
            notes.append(f"⚠️ تعذر جلب بيانات {key}: {exc}")
    return signals, notes


def fmt_price(x: float, digits: int) -> str:
    return f"{x:,.{digits}f}"


def format_signal(sig, capital: float, risk_pct: float, results: dict | None = None) -> str:
    inst = INSTRUMENTS[sig.instrument]
    results = results or load_results()
    fam = getattr(sig, "family", "trend")
    sp = params_for(sig.instrument, sig.style, results, fam)
    st = results["setups"].get(f"{sig.instrument}:{sig.style}:{fam}", {})
    tier = getattr(sig, "tier", "A")
    tier_b = tier != "A"
    risk_pct = risk_pct * RISK_FACTOR.get(tier, 1.0)   # unproven setups risk less
    size = lot_size(capital, risk_pct, sig.sl_dist, inst)
    p = lambda x: fmt_price(x, inst.digits)
    style_ar = "سوينغ Swing (أيام)" if sig.style == "swing" else "سكالب Scalp (ساعات)"
    head = (f"🧪 *Amadeus — صفقة تجريبية {inst.name_ar} {inst.key}*\n⚠️ إعداد ضعيف الإثبات: المخاطرة ربع المعتاد، والأفضل على حساب تجريبي"
            if tier == "C" else
            f"👀 *Amadeus — فرصة للمراقبة {inst.name_ar} {inst.key}*\n⚠️ إعداد غير مثبت إحصائياً: المخاطرة نصّ المعتاد، أو جربها على حساب تجريبي"
            if tier_b else f"🎯 *Amadeus — صفقة {inst.name_ar} {inst.key}* (مثبتة ✅)")
    lines = [
        head,
        f"النوع: {style_ar}",
        f"الاتجاه: {sig.side_ar}",
        f"الاستراتيجية: {FAMILY_AR.get(fam, fam)}",
        "",
        f"💵 الدخول: `{p(sig.entry)}`",
        f"🛑 وقف الخسارة: `{p(sig.sl)}`  (مسافة {p(sig.sl_dist)})",
    ]
    for n, (tp, r) in enumerate(zip(sig.tps, sp.tp_r), 1):
        lines.append(f"✅ TP{n}: `{p(tp)}`  ({r:g}R)")
    if sig.reasons:
        lines += ["", "🔍 *ليش هالصفقة:*"] + [f"• {r}" for r in sig.reasons]
    lines += [
        "",
        f"📦 حجم اللوت: *{size['lots']:g} lot*  (رأس مال {capital:,.0f}$، مخاطرة {risk_pct:g}%)",
        f"   الخسارة إذا ضرب الوقف ≈ {size['actual_risk_usd']:,.2f}$ ({size['actual_risk_pct']}%)",
    ]
    if size["too_small"]:
        lines.append("   ⚠️ رأس المال صغير لهذه الصفقة: أقل لوت ممكن يخاطر بأكثر من النسبة المطلوبة. الأفضل تجاهلها.")
    lines += [
        "",
        "📋 الإدارة: أغلق ثلث الحجم عند كل هدف، وبعد TP1 انقل الوقف لسعر الدخول.",
    ]
    if st.get("trades"):
        lines += [
            "",
            f"📊 نتيجة هذا الإعداد تاريخياً ({st.get('data_from')} → {st.get('data_to')}):",
            f"   صفقات {st['trades']} | نجاح {st['win_rate']}% | وصول TP1 {st['tp1_rate']}% | Profit Factor {st['profit_factor']}",
        ]
    lines += [
        "",
        f"🕒 الشمعة: {sig.bar_time.tz_convert('UTC').strftime('%Y-%m-%d %H:%M')} UTC",
        "ℹ️ الأسعار من مصدر بيانات عام وقد تختلف قليلاً عن وسيطك: طبّق نفس *المسافات* على سعر منصتك.",
        "⚠️ ليست نصيحة مالية. لا يوجد ضمان للربح.",
    ]
    return "\n".join(lines)


def format_stats(results: dict | None = None) -> str:
    results = results or load_results()
    if not results.get("setups"):
        return "لا توجد نتائج دراسة بعد. شغّل /backtest"
    lines = [f"📊 *دراسة تاريخية* (تحديث {results.get('generated_at', '?')})", ""]
    for k, s in results["setups"].items():
        parts = k.split(":")
        inst, style = parts[0], parts[1]
        if len(parts) > 2:
            style = f"{style} — {FAMILY_AR.get(parts[2], parts[2])}"
        badge = {"A": "✅ مُفعّل", "B": "👀 مراقبة (إيجابي بس غير مثبت)",
                 "C": "🧪 تجريبي (ربع المخاطرة)"}.get(tier_of(s), "❌ متوقف (خسر بالفترات اللي ما شافها)")
        if not s.get("trades"):
            lines.append(f"*{inst} {style}*: لا صفقات — {badge}")
            continue
        lines += [
            f"*{inst} {style}* — {badge}",
            f"  الفترة {s['data_from']} → {s['data_to']} | {s['trades']} صفقة (~{s['trades_per_month']}/شهر)",
            f"  نجاح {s['win_rate']}% | TP1 {s['tp1_rate']}% | TP2 {s['tp2_rate']}% | TP3 {s['tp3_rate']}%",
            f"  PF {s['profit_factor']} | متوسط {s['expectancy_r']}R | مجموع {s['total_r']}R",
            f"  أقصى تراجع {s['max_dd_r']}R ({s['max_dd_pct']}% بمخاطرة 1%) | أطول خسائر متتالية {s['max_losing_streak']}",
            *( [f"  اختبار على فترات لم يرها النظام (بعد {s['split_date']}): {s['out_of_sample'].get('trades') or 0} صفقة، PF {s['out_of_sample'].get('profit_factor', '-')}، متوسط {s['out_of_sample'].get('expectancy_r', '-')}R"] if s.get('out_of_sample') else [] ),
            "",
        ]
    lines.append("النتائج الماضية لا تضمن المستقبل.")
    return "\n".join(lines)
