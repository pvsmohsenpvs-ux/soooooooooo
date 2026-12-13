import asyncio
import logging
import os
from contextlib import suppress
from datetime import timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from app import autoclean, db, prices, weather
from app import schedule as sched_mod
from app.extras import restore_tags
from app.handlers.ttt import check_games, monthly_reset, remind_reports
from app.features import WAKE_TEXT, assignment_text, congrats_text, countdown_text, is_birthday_today, jtoday, now_local
from app.models import Assignment, BdPin, Birthday, Chat, ClassSlot, Countdown, Member
from app.utils import LINE, esc, fmt_left, mention, utcnow

log = logging.getLogger(__name__)


async def remind(bot: Bot) -> None:
    """یادآوری تکالیف؛ وضعیت در دیتابیس است و بعد از ری‌استارت تکراری نمی‌شود."""
    async with db.Session() as s:
        now = utcnow()
        rows = (await s.scalars(select(Assignment).where(Assignment.due_at > now))).all()
        for a in rows:
            left = a.due_at - now
            label = None
            if left <= timedelta(hours=1) and not a.reminded_1h:
                label = "⏰ کمتر از ۱ ساعت تا مهلت تحویل"
                a.reminded_1h = a.reminded_24h = True
            elif left <= timedelta(hours=24) and not a.reminded_24h:
                label = "🔔 کمتر از ۲۴ ساعت تا مهلت تحویل"
                a.reminded_24h = True
            if label:
                try:
                    await bot.send_message(a.chat_id, assignment_text(a.title, left, header=label))
                except TelegramAPIError as e:
                    log.warning("reminder failed for chat %s: %s", a.chat_id, e)
        await s.commit()


async def update_countdowns(bot: Bot) -> None:
    """پیام شمارش معکوس‌های ارسال‌شده را به‌روز می‌کند."""
    async with db.Session() as s:
        rows = (await s.scalars(select(Countdown).where(
            Countdown.done.is_(False), Countdown.message_id.is_not(None)))).all()
        for cd in rows:
            text, finished = countdown_text(cd)
            if text != cd.last_text:
                try:
                    await bot.edit_message_text(text, chat_id=cd.chat_id, message_id=cd.message_id)
                    cd.last_text = text
                except TelegramBadRequest as e:
                    if "not modified" in str(e):
                        cd.last_text = text
                    else:
                        log.warning("countdown %s edit failed: %s", cd.id, e)
                        cd.message_id = None  # پیام حذف شده؛ دیگر به‌روز نمی‌شود
                except TelegramAPIError as e:
                    log.warning("countdown %s edit failed: %s", cd.id, e)
            if finished:
                cd.done = True
                if cd.message_id:
                    with suppress(TelegramAPIError):
                        await bot.unpin_chat_message(cd.chat_id, cd.message_id)
        await s.commit()


async def congratulate(bot: Bot) -> None:
    """تبریک تولد از ساعت ۸ صبح (وقت تهران)؛ پیام فقط همان روز سنجاق می‌ماند."""
    today = jtoday()
    today_str = f"{today.year}/{today.month:02d}/{today.day:02d}"
    async with db.Session() as s:
        # سنجاق‌های روزهای قبل را بردار
        for pin in (await s.scalars(select(BdPin).where(BdPin.day != today_str))).all():
            with suppress(TelegramAPIError):
                await bot.unpin_chat_message(pin.chat_id, pin.message_id)
            await s.delete(pin)
        await s.commit()
        if now_local().hour < 8:
            return
        rows = (await s.scalars(select(Birthday).where(Birthday.last_congrats != today_str))).all()
        for b in rows:
            if not is_birthday_today(today, b.month, b.day):
                continue
            members = (await s.scalars(select(Member).where(Member.user_id == b.user_id))).all()
            for m in members:
                try:
                    cm = await bot.get_chat_member(m.chat_id, b.user_id)
                    if cm.status not in ("member", "administrator", "creator", "restricted"):
                        continue
                    sent = await bot.send_message(m.chat_id, congrats_text(mention(b.user_id, m.full_name), b.year, today))
                except TelegramAPIError as e:
                    log.info("birthday skip chat %s: %s", m.chat_id, e)
                    continue
                try:
                    await bot.pin_chat_message(m.chat_id, sent.message_id, disable_notification=True)
                    s.add(BdPin(chat_id=m.chat_id, message_id=sent.message_id, day=today_str))
                except TelegramAPIError as e:
                    log.info("pin failed chat %s: %s", m.chat_id, e)
            b.last_congrats = today_str
        await s.commit()


async def wake_up(bot: Bot) -> None:
    """وقتِ بیدار شدن رسید: پیام صبح‌بخیر در گروه و فعال‌شدن دوبارهٔ ai"""
    async with db.Session() as s:
        rows = (await s.scalars(select(Chat).where(
            Chat.sleep_until.is_not(None), Chat.sleep_until <= utcnow()))).all()
        for c in rows:
            c.sleep_until = None
            with suppress(TelegramAPIError):
                await bot.send_message(c.id, WAKE_TEXT)
        await s.commit()


MORNING_TIME = os.getenv("MORNING_TIME", "07:10")      # ساعت گزارش صبحگاهی (وقت تهران)، مثل 07:10
MORNING_CITY = os.getenv("MORNING_CITY", "تهران")        # شهرِ هوا و آلودگی در گزارش صبحگاهی
_morning_sent: dict = {}                                  # chat_id -> روزِ آخرین گزارش (جلوگیری از ارسال دوباره)


def _quote(title: str, body: str) -> str:
    return f"<b>{title}</b>\n<blockquote>{body}</blockquote>"


async def morning_report(bot: Bot) -> None:
    """هر روز صبحِ روزهای کلاسی: برنامهٔ امروز با ساعت زنگ‌ها + هوا و آلودگی + قیمت طلا و دلار."""
    now = now_local().replace(tzinfo=None)
    day_key = now.date().isoformat()
    async with db.Session() as s:
        chat_ids = (await s.scalars(select(ClassSlot.chat_id).distinct())).all()
        asleep = set((await s.scalars(select(Chat.id).where(
            Chat.sleep_until.is_not(None), Chat.sleep_until > utcnow()))).all())
        slots_by_chat = {cid: (await s.scalars(select(ClassSlot).where(ClassSlot.chat_id == cid))).all()
                         for cid in chat_ids if cid not in asleep and _morning_sent.get(cid) != day_key}
    if not slots_by_chat:
        return
    wx = await weather.brief(weather.city_index(MORNING_CITY))
    money = await prices.morning_block()
    j = sched_mod.jalali_str(now)
    for cid, slots in slots_by_chat.items():
        items = sched_mod.today_items(slots, now)
        if not items:      # روز بدون کلاس (مثلاً پنج‌شنبه و جمعه): گزارشی نمی‌فرستیم
            _morning_sent[cid] = day_key
            continue
        parts = [_quote("📚 برنامهٔ امروز", "\n".join(sched_mod._line(x, times=True) for x in items)
                        + (f"\n\n<i>{sched_mod.TIMES_NOTE}</i>" if sched_mod.PERIOD_TIMES else ""))]
        if wx:
            parts.append(_quote(f"🌤 هوا و آلودگی {MORNING_CITY}", wx))
        if money:
            parts.append(_quote("💰 قیمت طلا و دلار", money))
        text = (f"☀️ <b>صبح بخیر بچه‌ها!</b>\n{LINE}\n🗓 {sched_mod.DAYS[sched_mod.weekday_of(now)]} {j}\n\n"
                + "\n".join(parts) + f"\n{LINE}\n💙 <i>روز پرانرژی و خوبی داشته باشید</i>")
        try:
            await bot.send_message(cid, text)
        except TelegramAPIError as e:
            log.warning("morning report failed for chat %s: %s", cid, e)
        _morning_sent[cid] = day_key


REMIND_BEFORE = int(os.getenv("REMIND_BEFORE", "10"))   # چند دقیقه قبل از شروع هر درس یادآوری شود (۰ = خاموش)
_class_reminded: set = set()                              # (chat_id, روز، شناسهٔ درس) برای جلوگیری از تکرار


async def _delete_after(bot: Bot, chat_id: int, message_id: int, delay: int) -> None:
    await asyncio.sleep(delay)
    with suppress(TelegramAPIError):
        await bot.delete_message(chat_id, message_id)


async def class_reminder(bot: Bot) -> None:
    """چند دقیقه قبل از شروع هر درس، یک یادآوری کوتاه در گروه (فقط وقتی ساعت زنگ‌ها تعریف شده باشد)."""
    if REMIND_BEFORE <= 0 or not sched_mod.PERIOD_TIMES:
        return
    now = now_local().replace(tzinfo=None)
    day_key = now.date().isoformat()
    for k in [k for k in _class_reminded if k[1] != day_key]:   # کلیدهای روزهای قبل را پاک کن
        _class_reminded.discard(k)
    async with db.Session() as s:
        asleep = set((await s.scalars(select(Chat.id).where(
            Chat.sleep_until.is_not(None), Chat.sleep_until > utcnow()))).all())
        slots = (await s.scalars(select(ClassSlot))).all()
    by_chat: dict = {}
    for x in slots:
        if x.chat_id not in asleep:
            by_chat.setdefault(x.chat_id, []).append(x)
    for cid, chat_slots in by_chat.items():
        for x in sched_mod.today_items(chat_slots, now):
            start_t = sched_mod.PERIOD_TIMES.get(x.start_min)
            key = (cid, day_key, x.id)
            if not start_t or key in _class_reminded:
                continue
            h, m = map(int, start_t[0].split(":"))
            begin = now.replace(hour=h, minute=m, second=0, microsecond=0)
            if not begin - timedelta(minutes=REMIND_BEFORE) <= now < begin:
                continue
            _class_reminded.add(key)
            left = max(1, round((begin - now).total_seconds() / 60))
            bits = [f"👨‍🏫 {esc(x.teacher)}"] if x.teacher else []
            if x.place:
                bits.append(f"📍 {esc(x.place)}")
            text = (f"⏰ <b>{sched_mod._FA_NUM(left)} دقیقه دیگه کلاس شروع می‌شه!</b>\n{LINE}\n"
                    f"📖 <b>{esc(x.title)}</b>\n🔹 {sched_mod.period_label(x)} · ⏰ {sched_mod.period_time(x)}"
                    + (("\n" + " · ".join(bits)) if bits else "") + "\n\n💻 <i>لینک کلاس رو آماده کن و سر وقت وصل شو</i>")
            try:
                sent = await bot.send_message(cid, text)
                asyncio.create_task(_delete_after(bot, cid, sent.message_id, (REMIND_BEFORE + 5) * 60))
            except TelegramAPIError as e:
                log.warning("class reminder failed for chat %s: %s", cid, e)


def start(bot: Bot) -> AsyncIOScheduler:
    sched = AsyncIOScheduler(timezone="UTC")
    sched.add_job(remind, "interval", minutes=1, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(wake_up, "interval", minutes=1, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(update_countdowns, "interval", minutes=5, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(congratulate, "interval", minutes=10, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(check_games, "interval", minutes=1, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(monthly_reset, "interval", minutes=10, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(remind_reports, "interval", minutes=30, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(restore_tags, "interval", minutes=10, args=[bot], max_instances=1, coalesce=True)
    try:
        mh, mm = (int(x) for x in MORNING_TIME.split(":"))
    except ValueError:
        mh, mm = 7, 10
    sched.add_job(morning_report, CronTrigger(hour=mh, minute=mm, timezone="Asia/Tehran"),
                  args=[bot], max_instances=1, coalesce=True)
    sched.add_job(class_reminder, "interval", minutes=1, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(autoclean.idle_cancel, "interval", seconds=15, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(autoclean.purge_all, CronTrigger(hour="0,12", minute=0, timezone="Asia/Tehran"),
                  args=[bot], max_instances=1, coalesce=True)
    sched.start()
    return sched
