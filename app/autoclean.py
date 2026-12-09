"""مدیریت پیام‌های چت خصوصی کاربران عادی (ادمین‌ها مستثنی‌اند).

۱) هر ۱۲ ساعت (۰۰:۰۰ و ۱۲:۰۰ به وقت تهران) همهٔ پیام‌های ثبت‌شدهٔ چت خصوصی یک‌جا پاک می‌شود.
۲) با زدن یکی از دکمه‌های اصلی، پیام‌های قابلیت قبلی ربات پاک می‌شود.
۳) اگر ربات منتظر ورودی کاربر باشد (مثلاً اسم کانفیگ) و کاربر ۱ دقیقه کاری نکند،
   عملیات لغو (مثل /cancel) و پیام‌های همان قابلیت پاک می‌شود.
پیام‌های قبل از فعال‌شدن این قابلیت ثبت نشده‌اند.
"""
import logging
import time
from contextlib import suppress

from aiogram import BaseMiddleware, Bot
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.types import CallbackQuery, Message
from sqlalchemy import delete, select

from app import db
from app.models import PrivateMsg

log = logging.getLogger(__name__)

IDLE_SECONDS = 60
_SENDERS = ("Send", "Copy", "Forward")
_KEEP = 30  # حداکثر پیام‌های قابلیت که برای هر کاربر نگه داشته می‌شود

_storage = None
_bot_id = 0
_features: dict[int, list[int]] = {}   # کاربر -> پیام‌های قابلیت فعلی ربات
_last_seen: dict[int, float] = {}      # کاربر -> آخرین فعالیت (monotonic)


def configure(storage, bot_id: int) -> None:
    global _storage, _bot_id
    _storage, _bot_id = storage, bot_id


async def _record(chat_id: int, ids: list) -> None:
    if not ids:
        return
    try:
        async with db.Session() as s:
            s.add_all(PrivateMsg(chat_id=chat_id, message_id=i) for i in ids)
            await s.commit()
    except Exception as e:  # ثبت نشدن نباید ارسال پیام را خراب کند
        log.warning("autoclean record failed: %s", e)


async def _delete(bot: Bot, chat_id: int, ids: list) -> None:
    for i in range(0, len(ids), 100):
        with suppress(TelegramAPIError):
            await bot.delete_messages(chat_id, ids[i:i + 100])


class TrackBotMessages(BaseRequestMiddleware):
    """پیام‌های ارسالیِ ربات به کاربران عادی را ثبت می‌کند."""

    def __init__(self, admin_ids):
        self.admin_ids = admin_ids

    async def __call__(self, make_request, bot, method):
        result = await make_request(bot, method)
        try:
            chat_id = getattr(method, "chat_id", None)
            if (type(method).__name__.startswith(_SENDERS) and isinstance(chat_id, int)
                    and chat_id > 0 and chat_id not in self.admin_ids):
                items = result if isinstance(result, list) else [result]
                ids = [m.message_id for m in items if hasattr(m, "message_id")]
                lst = _features.setdefault(chat_id, [])
                lst.extend(ids)
                del lst[:-_KEEP]
                await _record(chat_id, ids)
        except Exception as e:
            log.warning("autoclean track failed: %s", e)
        return result


class UserActivity(BaseMiddleware):
    """برای dp.message و dp.callback_query: ثبت فعالیت، ثبت پیام کاربر و پاک‌کردن قابلیت قبلی با دکمهٔ جدید."""

    def __init__(self, admin_ids, buttons):
        self.admin_ids = admin_ids
        self.buttons = frozenset(buttons)

    async def __call__(self, handler, event, data):
        u = event.from_user
        msg = event if isinstance(event, Message) else event.message
        if u and msg and msg.chat.type == "private" and u.id not in self.admin_ids:
            _last_seen[u.id] = time.monotonic()
            if isinstance(event, Message):
                if event.text in self.buttons:   # دکمهٔ جدید: پیام‌های قابلیت قبلی پاک می‌شود
                    old, _features[u.id] = _features.get(u.id, []), []
                    await _delete(data["bot"], u.id, old)
                await _record(u.id, [event.message_id])
        return await handler(event, data)


async def idle_cancel(bot: Bot) -> None:
    """کاربری که ربات منتظر ورودی او بوده و ۱ دقیقه کاری نکرده: لغو + پاک‌کردن پیام‌های آن قابلیت."""
    if _storage is None:
        return
    now = time.monotonic()
    for uid in [u for u, t in _last_seen.items() if now - t >= IDLE_SECONDS]:
        _last_seen.pop(uid, None)
        try:
            ctx = FSMContext(_storage, StorageKey(bot_id=_bot_id, chat_id=uid, user_id=uid))
            if await ctx.get_state() is None:
                continue
            await ctx.clear()
            old, _features[uid] = _features.get(uid, []), []
            await _delete(bot, uid, old)
        except Exception as e:
            log.warning("idle cancel failed for %s: %s", uid, e)


async def purge_all(bot: Bot) -> None:
    """هر ۱۲ ساعت: همهٔ پیام‌های ثبت‌شدهٔ چت خصوصی کاربران عادی یک‌جا پاک می‌شود."""
    async with db.Session() as s:
        rows = (await s.execute(select(PrivateMsg.id, PrivateMsg.chat_id, PrivateMsg.message_id))).all()
        by_chat: dict[int, list] = {}
        for _, chat_id, mid in rows:
            by_chat.setdefault(chat_id, []).append(mid)
        for chat_id, ids in by_chat.items():
            await _delete(bot, chat_id, ids)
        if rows:
            await s.execute(delete(PrivateMsg).where(PrivateMsg.id.in_([r[0] for r in rows])))
            await s.commit()
    _features.clear()
