"""Amadeus trading bot — Telegram interface."""
import asyncio
import logging
import os
from datetime import datetime, time, timedelta, timezone

from dotenv import load_dotenv
from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import Application, CommandHandler, ContextTypes

from . import engine, news, storage
from .config import RISK_LIMITS

log = logging.getLogger("amadeus")

DISCLAIMER = (
    "⚠️ *تنبيه مهم:* التداول فيه مخاطرة حقيقية بخسارة رأس المال. هذا البوت يعطي صفقات مدروسة "
    "حسب قواعد ثابتة تم اختبارها على التاريخ، لكن *لا يوجد أي بوت يضمن الربح*. "
    "لا تخاطر بأكثر من 1% بالصفقة، وجرّب على حساب تجريبي أولاً."
)

HELP = (
    "🤖 *Amadeus trading bot*\n\n"
    "يراقب: الذهب، ناسداك، بيتكوين، إيثيريوم، يورو/دولار، باوند/دولار، النفط، الفضة، S&P500، داو جونز\n"
    "ويرسل لك فقط الصفقات اللي تحقق كل شروط الاستراتيجية (عددها قليل عن قصد).\n\n"
    "*الأوامر:*\n"
    "/capital 1000 — رأس مالك بالدولار\n"
    "/risk 1 — نسبة المخاطرة بكل صفقة (%)\n"
    "/settings — إعداداتك\n"
    "/signals — فحص السوق الآن\n"
    "/stats — نتائج الدراسة التاريخية (5 سنوات)\n"
    "/news — الأخبار الاقتصادية القوية القادمة\n"
    "/backtest — إعادة الدراسة التاريخية الآن\n"
    "/lot XAUUSD 5 — حساب اللوت لمسافة وقف معينة\n"
    "/stop — إيقاف الإشعارات، /start لتشغيلها"
)


async def send(ctx_bot, chat_id: int, text: str):
    try:
        await ctx_bot.send_message(chat_id, text, parse_mode=ParseMode.MARKDOWN, disable_web_page_preview=True)
    except Exception:
        await ctx_bot.send_message(chat_id, text.replace("*", "").replace("`", ""), disable_web_page_preview=True)


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    storage.update_user(update.effective_chat.id, active=True)
    await send(ctx.bot, update.effective_chat.id, HELP + "\n\n" + DISCLAIMER)


async def stop(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    storage.update_user(update.effective_chat.id, active=False)
    await update.message.reply_text("تم إيقاف الإشعارات. أرسل /start لتشغيلها من جديد.")


async def capital(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    try:
        v = float(ctx.args[0].replace(",", ""))
        assert v > 0
    except Exception:
        return await update.message.reply_text("اكتب مثلاً: /capital 1000")
    storage.update_user(update.effective_chat.id, capital=v)
    await update.message.reply_text(f"✅ رأس المال: {v:,.0f}$")


async def risk(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    try:
        v = float(ctx.args[0].replace("%", ""))
    except Exception:
        return await update.message.reply_text("اكتب مثلاً: /risk 1  (يعني 1% من رأس المال بكل صفقة)")
    v = max(RISK_LIMITS["min_pct"], min(RISK_LIMITS["max_pct"], v))
    storage.update_user(update.effective_chat.id, risk_pct=v)
    msg = f"✅ المخاطرة: {v:g}% بكل صفقة"
    if v > 1:
        msg += "\n⚠️ ننصح بـ 1% أو أقل لتبقى المخاطرة منخفضة."
    await update.message.reply_text(msg)


async def settings(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    u = storage.get_user(update.effective_chat.id)
    await update.message.reply_text(
        f"رأس المال: {u['capital']:,.0f}$\nالمخاطرة: {u['risk_pct']:g}%\n"
        f"المخاطرة بالدولار لكل صفقة: {u['capital'] * u['risk_pct'] / 100:,.2f}$\n"
        f"الإشعارات: {'مفعلة' if u.get('active', True) else 'متوقفة'}")


async def lot_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    from .config import INSTRUMENTS
    from .risk import lot_size
    try:
        inst = INSTRUMENTS[ctx.args[0].upper()]
        dist = float(ctx.args[1])
    except Exception:
        return await update.message.reply_text("اكتب: /lot XAUUSD 5  (الرمز ثم مسافة وقف الخسارة بالسعر)\nالرموز: " + ", ".join(INSTRUMENTS))
    u = storage.get_user(update.effective_chat.id)
    s = lot_size(u["capital"], u["risk_pct"], dist, inst)
    extra = "\n⚠️ رأس المال صغير لهذه المسافة." if s["too_small"] else ""
    await update.message.reply_text(
        f"{inst.key}: حجم اللوت = {s['lots']:g}\nالخسارة عند الوقف ≈ {s['actual_risk_usd']}$ ({s['actual_risk_pct']}%){extra}")


async def signals_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    chat = update.effective_chat.id
    await update.message.reply_text("🔎 جاري فحص السوق...")
    sigs, notes = await asyncio.to_thread(engine.scan)
    u = storage.get_user(chat)
    for n in notes:
        await update.message.reply_text(n)
    if not sigs:
        return await update.message.reply_text(
            "لا توجد صفقة مطابقة لكل الشروط الآن. هذا طبيعي: البوت ينتظر الفرص القوية فقط وسيرسل لك إشعاراً عند ظهورها.")
    for s in sigs:
        await send(ctx.bot, chat, engine.format_signal(s, u["capital"], u["risk_pct"]))


async def stats_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await send(ctx.bot, update.effective_chat.id, engine.format_stats())


async def backtest_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("⏳ جاري دراسة 5 سنوات من التاريخ... (قد تأخذ دقيقة)")
    try:
        res = await asyncio.to_thread(engine.full_backtest)
    except Exception as exc:
        return await update.message.reply_text(f"فشل: {exc}")
    await send(ctx.bot, update.effective_chat.id, engine.format_stats(res))


def fmt_event(e: dict) -> str:
    local = e["time"].strftime("%a %d/%m %H:%M UTC")
    icon = "🔴" if e["impact"] == "High" else "🟠"
    return f"{icon} {local} — {e['title']} (توقع {e['forecast']} / سابق {e['previous']})"


async def news_cmd(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    evs = await asyncio.to_thread(lambda: news.upcoming(hours=24 * 7, impact=("High", "Medium")))
    if not evs:
        return await update.message.reply_text("لا توجد أخبار أمريكية مهمة قادمة هذا الأسبوع (أو تعذر جلب التقويم).")
    text = "📰 *أخبار الدولار القادمة (تؤثر على الذهب وناسداك وبيتكوين):*\n\n" + "\n".join(fmt_event(e) for e in evs[:25])
    await send(ctx.bot, update.effective_chat.id, text)


# ---------- background jobs ----------
async def job_scan(ctx: ContextTypes.DEFAULT_TYPE):
    sigs, _ = await asyncio.to_thread(engine.scan)
    users = storage.active_users()
    for s in sigs:
        if not storage.mark_sent("signal", s.uid):
            continue
        for chat, u in users.items():
            await send(ctx.bot, chat, engine.format_signal(s, u["capital"], u["risk_pct"]))


async def job_news(ctx: ContextTypes.DEFAULT_TYPE):
    evs = await asyncio.to_thread(lambda: news.upcoming(hours=1, impact=("High",)))
    now = datetime.now(timezone.utc)
    users = storage.active_users()
    for e in evs:
        mins = int((e["time"] - now).total_seconds() // 60)
        if not 0 <= mins <= 35:
            continue
        if not storage.mark_sent("news", f"{e['title']}-{e['time'].isoformat()}"):
            continue
        text = (f"🚨 *خبر قوي بعد {mins} دقيقة*\n{fmt_event(e)}\n\n"
                "توقع حركة عنيفة على الذهب وناسداك وبيتكوين. لا تفتح صفقات جديدة قبل الخبر بساعة وبعده بساعة، "
                "وتأكد من وجود وقف خسارة لصفقاتك المفتوحة.")
        for chat in users:
            await send(ctx.bot, chat, text)


async def job_daily_brief(ctx: ContextTypes.DEFAULT_TYPE):
    evs = await asyncio.to_thread(lambda: news.upcoming(hours=24, impact=("High",)))
    if not evs:
        return
    text = "☀️ *أخبار اليوم القوية:*\n" + "\n".join(fmt_event(e) for e in evs)
    for chat in storage.active_users():
        await send(ctx.bot, chat, text)


async def job_backtest(ctx: ContextTypes.DEFAULT_TYPE):
    await asyncio.to_thread(engine.full_backtest)


async def post_init(app: Application):
    if not engine.RESULTS.exists():
        log.info("No backtest results yet: running the 5-year study (first start only)...")
        await asyncio.to_thread(engine.full_backtest)


def main():
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("ضع TELEGRAM_BOT_TOKEN في ملف .env (من BotFather)")
    app = Application.builder().token(token).post_init(post_init).build()
    for name, fn in [("start", start), ("help", start), ("stop", stop), ("capital", capital), ("risk", risk),
                     ("settings", settings), ("signals", signals_cmd), ("stats", stats_cmd), ("news", news_cmd),
                     ("backtest", backtest_cmd), ("lot", lot_cmd)]:
        app.add_handler(CommandHandler(name, fn))
    jq = app.job_queue
    # scan 3 minutes after every hourly candle closes (covers scalp; swing triggers once per day)
    now = datetime.now(timezone.utc)
    first = (now.replace(minute=3, second=0, microsecond=0) + timedelta(hours=1 if now.minute >= 3 else 0))
    jq.run_repeating(job_scan, interval=3600, first=first)
    jq.run_repeating(job_news, interval=300, first=10)
    jq.run_daily(job_daily_brief, time=time(6, 0, tzinfo=timezone.utc))
    jq.run_daily(job_backtest, time=time(2, 0, tzinfo=timezone.utc), days=(6,))  # weekly refresh, Saturday
    log.info("Amadeus trading bot is running")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
