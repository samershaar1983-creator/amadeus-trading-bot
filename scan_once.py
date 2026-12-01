"""One-shot scan that sends new signals/news alerts to TELEGRAM_CHAT_ID.

Useful for free hosting with a GitHub Actions cron (see .github/workflows/scanner.yml).
"""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import requests
from dotenv import load_dotenv

from amadeus import engine, news

load_dotenv()
TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
CAPITAL = float(os.environ.get("DEFAULT_CAPITAL", 1000))
RISK = float(os.environ.get("DEFAULT_RISK_PCT", 1))
SENT = Path("state/sent.json")
SUBS = Path("state/subscribers.json")
API = f"https://api.telegram.org/bot{TOKEN}"


NEW = []


def subscribers() -> list:
    """Chats that pressed Start on the bot (so a wrong TELEGRAM_CHAT_ID can't block delivery)."""
    subs = json.loads(SUBS.read_text()) if SUBS.exists() else []
    try:
        js = requests.get(f"{API}/getUpdates", timeout=20).json()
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


print("bot:", requests.get(f"{API}/getMe", timeout=20).json().get("result", {}).get("username"))
TARGETS = []
for t in [CHAT] + subscribers():
    if t and str(t) not in [str(x) for x in TARGETS]:
        TARGETS.append(t)


def tg(text):
    for chat in TARGETS:
        _send(chat, text)


def _send(CHAT, text):
    r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                      json={"chat_id": CHAT, "text": text, "parse_mode": "Markdown"}, timeout=20)
    if not r.ok:
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                          json={"chat_id": CHAT, "text": text.replace("*", "").replace("`", "")}, timeout=20)
    print("telegram:", r.status_code, r.json().get("description", "ok"))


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
sigs, _ = engine.scan(include_b=os.environ.get("SIGNAL_TIER", "proven").lower() == "all")
for s in sigs:
    if s.uid not in sent:
        tg(engine.format_signal(s, CAPITAL, RISK))
        sent.append(s.uid)
now = datetime.now(timezone.utc)
for e in news.upcoming(hours=1, impact=("High",)):
    uid = f"{e['title']}-{e['time'].isoformat()}"
    mins = int((e["time"] - now).total_seconds() // 60)
    if 0 <= mins <= 60 and uid not in sent:
        tg(f"🚨 *خبر قوي بعد {mins} دقيقة*: {e['title']} ({e['time']:%H:%M} UTC)\nلا تفتح صفقات جديدة قبل الخبر وبعده بساعة.")
        sent.append(uid)
SENT.parent.mkdir(exist_ok=True)
SENT.write_text(json.dumps(sent[-500:]))
print(f"signals={len(sigs)}")
