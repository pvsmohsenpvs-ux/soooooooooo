import logging
from contextlib import suppress
from datetime import timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select

from app import autoclean, db
from app.extras import restore_tags
from app.handlers.ttt import check_games, monthly_reset, remind_reports
from app.features import WAKE_TEXT, assignment_text, congrats_text, countdown_text, is_birthday_today, jtoday, now_local
from app.models import Assignment, BdPin, Birthday, Chat, Countdown, Member
from app.utils import esc, fmt_left, mention, utcnow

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
    sched.add_job(autoclean.idle_cancel, "interval", seconds=15, args=[bot], max_instances=1, coalesce=True)
    sched.add_job(autoclean.purge_all, CronTrigger(hour="0,12", minute=0, timezone="Asia/Tehran"),
                  args=[bot], max_instances=1, coalesce=True)
    sched.start()
    return sched
