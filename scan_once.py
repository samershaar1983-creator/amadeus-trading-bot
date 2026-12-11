"""One-shot scan that sends new signals/news alerts to TELEGRAM_CHAT_ID.

Useful for free hosting with a GitHub Actions cron (see .github/workflows/scanner.yml).
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import time

import requests
from dotenv import load_dotenv

from amadeus import engine, news
from amadeus.config import INSTRUMENTS
from amadeus.data import download

load_dotenv()
TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
CAPITAL = float(os.environ.get("DEFAULT_CAPITAL", 1000))
RISK = float(os.environ.get("DEFAULT_RISK_PCT", 1))
SENT = Path("state/sent.json")
SUBS = Path("state/subscribers.json")
OPEN = Path("state/open_signals.json")
API = f"https://api.telegram.org/bot{TOKEN}"


def _req(method, url, **kw):
    """Telegram call with retries: a slow Telegram reply must not crash the whole scan."""
    for attempt in range(3):
        try:
            return getattr(requests, method)(url, timeout=30, **kw)
        except requests.RequestException as exc:
            print(f"telegram retry {attempt + 1}/3:", type(exc).__name__)
            time.sleep(5 * (attempt + 1))
    return None


NEW = []


def subscribers() -> list:
    """Chats that pressed Start on the bot (so a wrong TELEGRAM_CHAT_ID can't block delivery)."""
    subs = json.loads(SUBS.read_text()) if SUBS.exists() else []
    try:
        js = _req("get", f"{API}/getUpdates").json()
        ups = js.get("result", [])
        print("getUpdates:", js.get("ok"), js.get("description", ""), "updates:", len(ups),
              [((u.get("message") or {}).get("chat", {}).get("type"), ((u.get("message") or {}).get("text") or "")[:10]) for u in ups][:5])
        if not js.get("ok") and "webhook" in js.get("description", ""):
            requests.get(f"{API}/deleteWebhook", timeout=20)
            ups = requests.get(f"{API}/getUpdates", timeout=20).json().get("result", [])
        for u in ups:
            m = u.get("message") or {}
            chat = m.get("chat") or {}
            if chat.get("type") == "private":  # any private message subscribes
                if chat["id"] not in subs:
                    subs.append(chat["id"])
                    NEW.append(chat["id"])
                    print("new subscriber")
        if ups:  # acknowledge processed updates
            requests.get(f"{API}/getUpdates", params={"offset": ups[-1]["update_id"] + 1}, timeout=20)
    except Exception as exc:
        print("getUpdates failed:", exc)
    SUBS.parent.mkdir(exist_ok=True)
    SUBS.write_text(json.dumps(subs))
    return subs


_me = _req("get", f"{API}/getMe")
print("bot:", _me.json().get("result", {}).get("username") if _me is not None else "unreachable")
TARGETS = []
for t in [CHAT] + subscribers():
    if t and str(t) not in [str(x) for x in TARGETS]:
        TARGETS.append(t)


def tg(text):
    for chat in TARGETS:
        _send(chat, text)


def _send(CHAT, text):
    r = _req("post", f"{API}/sendMessage", json={"chat_id": CHAT, "text": text, "parse_mode": "Markdown"})
    if r is not None and not r.ok:
        r = _req("post", f"{API}/sendMessage", json={"chat_id": CHAT, "text": text.replace("*", "").replace("`", "")})
    if r is None:
        print("telegram: FAILED (no response after retries)")
        return False
    print("telegram:", r.status_code, r.json().get("description", "ok"))
    return r.ok


if os.environ.get("SEND_TEST") == "true" or NEW:
    res = engine.load_results()
    on = [k for k, v in res.get("setups", {}).items() if v.get("approved")]
    (tg if os.environ.get("SEND_TEST") == "true" else (lambda t: [_send(c, t) for c in NEW]))("✅ *Amadeus trading bot* متصل وشغال.\n\n"
       f"الإعدادات المفعّلة حالياً: {', '.join(on) or 'لا شيء'}\n"
       f"رأس المال: {CAPITAL:,.0f}$ | المخاطرة: {RISK:g}%\n"
       "رح يفحص السوق كل ساعة ويبعتلك بس الصفقات المثبتة وتنبيهات الأخبار القوية.\n\n"
       "⚠️ لا يوجد ضمان للربح. جرّب على حساب تجريبي أولاً.")

sent = json.loads(SENT.read_text()) if SENT.exists() else []
# SIGNAL_TIER=all also sends the lower-confidence "watchlist" setups (half risk). Default: proven only.
opened = json.loads(OPEN.read_text()) if OPEN.exists() else []


def track_outcomes(opened):
    """Log what happened to earlier signals (same rules as the backtest: stop first if both in one
    candle, stop to break-even after TP1). Log only, nothing is sent to Telegram."""
    keep, now = [], datetime.now(timezone.utc)
    for o in opened:
        try:
            df = download(INSTRUMENTS[o["inst"]].ticker, "1h", "60d")
            start = datetime.fromisoformat(o["sent_at"])
            df = df[df.index > start]
            d, stop, tps, hit, res = o["dir"], o["sl"], o["tps"], 0, None
            for _, c in df.iterrows():
                if (c["Low"] <= stop) if d == 1 else (c["High"] >= stop):
                    res = "breakeven_after_tp%d" % hit if hit else "stop_loss"
                    break
                while hit < 3 and ((c["High"] >= tps[hit]) if d == 1 else (c["Low"] <= tps[hit])):
                    hit += 1
                    stop = o["entry"]
                if hit == 3:
                    res = "tp3"
                    break
            age = (now - start).days
            if res is None and age > (5 if o["style"] == "scalp" else 30):
                res = f"expired_tp{hit}_last={float(df['Close'].iloc[-1]) if len(df) else 'na'}"
            print(f"OUTCOME|{o['uid']}|{res or f'open_tp{hit}'}")
            if res is None:
                keep.append(o)
        except Exception as exc:
            print(f"OUTCOME|{o.get('uid')}|check_failed {exc}")
            keep.append(o)
    return keep


opened = track_outcomes(opened)
sigs, notes = engine.scan(include_b=os.environ.get("SIGNAL_TIER", "proven").lower() == "all")
for n in notes:
    print("NOTE:", n)
for s in sigs:
    if s.uid not in sent:
        tg(engine.format_signal(s, CAPITAL, RISK))
        sent.append(s.uid)
        print(f"SIGNAL|{s.uid}|tier={s.tier}|{'BUY' if s.direction == 1 else 'SELL'}|entry={s.entry}|sl={s.sl}|tps={list(s.tps)}")
        opened.append({"uid": s.uid, "inst": s.instrument, "style": s.style, "dir": s.direction,
                       "entry": s.entry, "sl": s.sl, "tps": list(s.tps),
                       "sent_at": datetime.now(timezone.utc).isoformat()})
now = datetime.now(timezone.utc)
for e in news.upcoming(hours=1, impact=("High",)):
    uid = f"{e['title']}-{e['time'].isoformat()}"
    mins = int((e["time"] - now).total_seconds() // 60)
    if 0 <= mins <= 60 and uid not in sent:
        tg(f"🚨 *خبر قوي بعد {mins} دقيقة*: {e['title']} ({e['time']:%H:%M} UTC)\nلا تفتح صفقات جديدة قبل الخبر وبعده بساعة.")
        sent.append(uid)
SENT.parent.mkdir(exist_ok=True)
SENT.write_text(json.dumps(sent[-500:]))
OPEN.write_text(json.dumps(opened))
print(f"signals={len(sigs)}")
