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
CHAT = os.environ["TELEGRAM_CHAT_ID"]
CAPITAL = float(os.environ.get("DEFAULT_CAPITAL", 1000))
RISK = float(os.environ.get("DEFAULT_RISK_PCT", 1))
SENT = Path("state/sent.json")


def tg(text):
    r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                      json={"chat_id": CHAT, "text": text, "parse_mode": "Markdown"}, timeout=20)
    if not r.ok:
        r = requests.post(f"https://api.telegram.org/bot{TOKEN}/sendMessage",
                          json={"chat_id": CHAT, "text": text.replace("*", "").replace("`", "")}, timeout=20)
    print("telegram:", r.status_code, r.json().get("description", "ok"))


if os.environ.get("SEND_TEST") == "true":
    res = engine.load_results()
    on = [k for k, v in res.get("setups", {}).items() if v.get("approved")]
    tg("✅ *Amadeus trading bot* متصل وشغال.\n\n"
       f"الإعدادات المفعّلة حالياً: {', '.join(on) or 'لا شيء'}\n"
       f"رأس المال: {CAPITAL:,.0f}$ | المخاطرة: {RISK:g}%\n"
       "رح يفحص السوق كل ساعة ويبعتلك بس الصفقات المثبتة وتنبيهات الأخبار القوية.\n\n"
       "⚠️ لا يوجد ضمان للربح. جرّب على حساب تجريبي أولاً.")

sent = json.loads(SENT.read_text()) if SENT.exists() else []
sigs, _ = engine.scan()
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
