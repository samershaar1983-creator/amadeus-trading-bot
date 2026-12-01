"""Glue: backtest all setups, scan for live signals, format messages."""
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from dataclasses import replace

from .research import study
from .config import INSTRUMENTS, NEWS_BLACKOUT_MIN, QUALITY_GATE, STYLES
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
    for key, inst in INSTRUMENTS.items():
        daily = download(inst.ticker, "1d", "5y")
        bias = daily_bias(daily)
        for style, sp in STYLES.items():
            df = daily if style == "swing" else download(inst.ticker, sp.interval, sp.period)
            s, _, trades = study(df, inst, sp, bias=bias if style == "scalp" else None)
            s["data_from"] = str(df.index[0].date())
            s["data_to"] = str(df.index[-1].date())
            out["setups"][f"{key}:{style}"] = s
            log.info("%s %s -> %s", key, style, {k: s.get(k) for k in ("trades", "win_rate", "profit_factor", "expectancy_r", "approved")})
            if save_trades and not trades.empty:
                (ROOT / "results").mkdir(exist_ok=True)
                trades.to_csv(ROOT / "results" / f"trades_{key}_{style}.csv", index=False)
    RESULTS.parent.mkdir(exist_ok=True)
    RESULTS.write_text(json.dumps(out, indent=2, ensure_ascii=False))
    return out


def params_for(key: str, style: str, results: dict):
    p = results.get("setups", {}).get(f"{key}:{style}", {}).get("params")
    if not p:
        return STYLES[style]
    p = dict(p)
    p["tp_r"] = tuple(p["tp_r"])
    return replace(STYLES[style], **p)


def load_results() -> dict:
    if RESULTS.exists():
        return json.loads(RESULTS.read_text())
    return {"setups": {}}


def scan(results: dict | None = None, ignore_news: bool = False) -> tuple[list, list]:
    """Return (signals, notes). Only setups that passed the backtest gate are scanned."""
    results = results or load_results()
    signals, notes = [], []
    ev = None if ignore_news else in_blackout(NEWS_BLACKOUT_MIN)
    if ev:
        notes.append(f"⛔ لا صفقات جديدة: خبر قوي قريب ({ev['title']})")
        return signals, notes
    for key, inst in INSTRUMENTS.items():
        styles = [s for s in STYLES if results["setups"].get(f"{key}:{s}", {}).get("approved")]
        if not styles:
            continue
        try:
            daily = drop_open_candle(download(inst.ticker, "1d", "2y"), "1d")
            bias = daily_bias(daily)
            for style in styles:
                sp = params_for(key, style, results)
                df = daily if style == "swing" else drop_open_candle(download(inst.ticker, "1h", "60d"), "1h")
                d = compute_signals(df, inst, sp, bias=bias if style == "scalp" else None)
                if len(d) and d["signal"].iloc[-1] != 0:
                    signals.append(build_signal(d, len(d) - 1, inst, sp))
        except Exception as exc:
            log.exception("scan failed for %s", key)
            notes.append(f"⚠️ تعذر جلب بيانات {key}: {exc}")
    return signals, notes


def fmt_price(x: float, digits: int) -> str:
    return f"{x:,.{digits}f}"


def format_signal(sig, capital: float, risk_pct: float, results: dict | None = None) -> str:
    inst = INSTRUMENTS[sig.instrument]
    results = results or load_results()
    sp = params_for(sig.instrument, sig.style, results)
    st = results["setups"].get(f"{sig.instrument}:{sig.style}", {})
    size = lot_size(capital, risk_pct, sig.sl_dist, inst)
    p = lambda x: fmt_price(x, inst.digits)
    style_ar = "سوينغ Swing (أيام)" if sig.style == "swing" else "سكالب Scalp (ساعات)"
    lines = [
        f"🎯 *Amadeus — صفقة {inst.name_ar} {inst.key}*",
        f"النوع: {style_ar}",
        f"الاتجاه: {sig.side_ar}",
        "",
        f"💵 الدخول: `{p(sig.entry)}`",
        f"🛑 وقف الخسارة: `{p(sig.sl)}`  (مسافة {p(sig.sl_dist)})",
    ]
    for n, (tp, r) in enumerate(zip(sig.tps, sp.tp_r), 1):
        lines.append(f"✅ TP{n}: `{p(tp)}`  ({r:g}R)")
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
        inst, style = k.split(":")
        badge = "✅ مُفعّل" if s.get("approved") else "❌ متوقف (لم يجتز الاختبار)"
        if not s.get("trades"):
            lines.append(f"*{inst} {style}*: لا صفقات — {badge}")
            continue
        lines += [
            f"*{inst} {style}* — {badge}",
            f"  الفترة {s['data_from']} → {s['data_to']} | {s['trades']} صفقة (~{s['trades_per_month']}/شهر)",
            f"  نجاح {s['win_rate']}% | TP1 {s['tp1_rate']}% | TP2 {s['tp2_rate']}% | TP3 {s['tp3_rate']}%",
            f"  PF {s['profit_factor']} | متوسط {s['expectancy_r']}R | مجموع {s['total_r']}R",
            f"  أقصى تراجع {s['max_dd_r']}R ({s['max_dd_pct']}% بمخاطرة 1%) | أطول خسائر متتالية {s['max_losing_streak']}",
            *( [f"  اختبار على فترة لم يرها النظام (بعد {s['split_date']}): {s['out_of_sample'].get('trades') or 0} صفقة، PF {s['out_of_sample'].get('profit_factor', '-')}"] if s.get('out_of_sample') else [] ),
            "",
        ]
    lines.append("النتائج الماضية لا تضمن المستقبل.")
    return "\n".join(lines)
