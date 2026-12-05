import asyncio
import time
from collections import deque
from contextlib import suppress

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command
from aiogram.types import CallbackQuery, ChatMemberUpdated, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app import db, moderation
from app.callbacks import Cap
from app.config import Settings
from app.features import FLOOD_LIMIT, FLOOD_WINDOW, deep_link, short_welcome, welcome_markup
from app.handlers import fun
from app.models import Chat
from app.services import STAFF_ROLES, audit, get_member, sync_admins, touch_member, upsert_chat
from app.utils import esc, mention

router = Router()
GROUP = {"group", "supergroup"}
router.message.filter(F.chat.type.in_(GROUP))

CAPTCHA_SECONDS = 120
WELCOME_DELETE_SECONDS = 120  # پیام «به گروه ملحق شد» بعد از این مدت پاک می‌شود

pending: dict = {}
_staff_cache: dict = {}
_flood: dict = {}


def flood_hit(chat_id: int, user_id: int) -> bool:
    now = time.monotonic()
    q = _flood.setdefault((chat_id, user_id), deque())
    q.append(now)
    while q and now - q[0] > FLOOD_WINDOW:
        q.popleft()
    if len(q) > FLOOD_LIMIT:
        q.clear()
        return True
    if len(_flood) > 5000:  # پاکسازی ورودی‌های قدیمی
        for k in [k for k, v in _flood.items() if not v or now - v[-1] > FLOOD_WINDOW]:
            _flood.pop(k, None)
    return False


async def _delete_later(bot: Bot, chat_id: int, message_id: int, delay: int) -> None:
    await asyncio.sleep(delay)
    with suppress(TelegramAPIError):
        await bot.delete_message(chat_id, message_id)


async def is_staff(bot: Bot, s, chat_id: int, user_id: int, admin_ids) -> bool:
    if user_id in admin_ids:
        return True
    key = (chat_id, user_id)
    hit = _staff_cache.get(key)
    if hit and time.time() - hit[0] < 300:
        return hit[1]
    m = await get_member(s, chat_id, user_id)
    ok = bool(m and m.role in STAFF_ROLES)
    if not ok:
        with suppress(TelegramAPIError):
            cm = await bot.get_chat_member(chat_id, user_id)
            ok = cm.status in ("creator", "administrator")
    _staff_cache[key] = (time.time(), ok)
    return ok


def has_link(m: Message) -> bool:
    ents = list(m.entities or []) + list(m.caption_entities or [])
    return any(e.type in ("url", "text_link") for e in ents)


# ---------- ربات به گروه اضافه شد ----------
@router.my_chat_member(F.chat.type.in_(GROUP), F.new_chat_member.status.in_({"member", "administrator"}))
async def bot_added(ev: ChatMemberUpdated, bot: Bot, session):
    await upsert_chat(session, ev.chat.id, ev.chat.title or "")
    with suppress(TelegramAPIError):
        await sync_admins(bot, session, ev.chat.id)
    with suppress(TelegramAPIError):
        await bot.send_message(
            ev.chat.id,
            "👋 سلام! برای کار کامل، من را <b>ادمین</b> کنید (حذف پیام، محدودکردن کاربران، پین‌کردن، "
            "دعوت کاربران). بعد مدیر گروه در چت خصوصی با من /start را بزند.")


@router.message(Command("sync"))
async def sync_cmd(m: Message, bot: Bot, session, settings: Settings):
    if m.from_user and await is_staff(bot, session, m.chat.id, m.from_user.id, settings.admin_ids):
        await upsert_chat(session, m.chat.id, m.chat.title or "")
        await sync_admins(bot, session, m.chat.id)
        _staff_cache.clear()
        await m.reply("✅ فهرست مدیران همگام شد.")


# ---------- عضو جدید + کپچا + خوش‌آمدگویی ----------
async def _captcha_timeout(bot: Bot, chat_id: int, user_id: int, msg_id: int) -> None:
    try:
        await asyncio.sleep(CAPTCHA_SECONDS)
    except asyncio.CancelledError:
        return
    pending.pop((chat_id, user_id), None)
    with suppress(TelegramAPIError):
        await moderation.ban(bot, chat_id, user_id)
        await moderation.unban(bot, chat_id, user_id)
    with suppress(TelegramAPIError):
        await bot.delete_message(chat_id, msg_id)
    async with db.Session() as s:
        await audit(s, chat_id, 0, "ربات", "captcha_kick", user_id)
        await s.commit()


@router.message(F.new_chat_members)
async def on_join(m: Message, bot: Bot, session):
    chat = await upsert_chat(session, m.chat.id, m.chat.title or "")
    for u in m.new_chat_members:
        if u.is_bot:
            continue
        await touch_member(session, m.chat.id, u)
        if not chat.captcha:
            sent = await m.answer(short_welcome(mention(u.id, u.full_name)),
                                  reply_markup=await welcome_markup(bot, m.chat.id))
            asyncio.create_task(_delete_later(bot, m.chat.id, sent.message_id, WELCOME_DELETE_SECONDS))
            continue
        try:
            await bot.restrict_chat_member(m.chat.id, u.id, permissions=moderation.ChatPermissions(can_send_messages=False))
        except TelegramAPIError:
            continue  # ربات دسترسی ندارد
        markup = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ من ربات نیستم", callback_data=Cap(u=u.id).pack())]])
        sent = await m.answer(
            f"🛡 <b>تأیید هویت</b>\n━━━━━━━━━━━━━━━━\n"
            f"سلام {mention(u.id, u.full_name)} 👋\n"
            f"برای فعال‌شدن عضویتت و دیدن قوانین، دکمهٔ زیر را بزن.\n"
            f"⏱ {CAPTCHA_SECONDS // 60} دقیقه فرصت داری؛ در غیر این صورت از گروه خارج می‌شوی.", reply_markup=markup)
        pending[(m.chat.id, u.id)] = asyncio.create_task(
            _captcha_timeout(bot, m.chat.id, u.id, sent.message_id))
    with suppress(TelegramAPIError):
        await m.delete()


@router.callback_query(Cap.filter())
async def on_captcha(cb: CallbackQuery, callback_data: Cap, bot: Bot, session):
    if cb.from_user.id != callback_data.u:
        return await cb.answer("این دکمه برای تو نیست 🙂", show_alert=True)
    chat_id = cb.message.chat.id
    try:
        await moderation.unrestrict(bot, chat_id, cb.from_user.id)
    except TelegramAPIError:
        return await cb.answer("❌ خطا؛ به ادمین خبر بده.", show_alert=True)
    task = pending.pop((chat_id, cb.from_user.id), None)
    if task:
        task.cancel()
    await upsert_chat(session, chat_id, cb.message.chat.title or "")
    with suppress(TelegramAPIError):
        await cb.message.delete()  # پیام کپچا پاک می‌شود
    sent = await bot.send_message(chat_id, short_welcome(mention(cb.from_user.id, cb.from_user.full_name)),
                                  reply_markup=await welcome_markup(bot, chat_id))
    asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, WELCOME_DELETE_SECONDS))
    try:  # قوانین فقط برای خود فرد: ربات در خصوصی باز می‌شود
        await cb.answer(url=await deep_link(bot, f"w_{chat_id}"))
    except TelegramAPIError:
        await cb.answer("✅ تأیید شد؛ خوش آمدی!")


# ---------- ضد اسپم + ثبت فعالیت ----------
@router.message(F.from_user, ~F.left_chat_member)
async def on_message(m: Message, bot: Bot, session, settings: Settings):
    u = m.from_user
    if u.is_bot or m.sender_chat:
        return
    known = await session.get(Chat, m.chat.id)
    chat = await upsert_chat(session, m.chat.id, m.chat.title or "")
    if known is None:  # گروه جدید: مدیران تلگرام را خودکار ثبت کن
        with suppress(TelegramAPIError):
            await sync_admins(bot, session, m.chat.id)
    member = await touch_member(session, m.chat.id, u, inc=1)
    staff = await is_staff(bot, session, m.chat.id, u.id, settings.admin_ids)

    if not staff:
        flooding = flood_hit(m.chat.id, u.id)  # همیشه ثبت می‌شود
        reason = None
        if flooding:
            reason = f"ارسال بیش از {FLOOD_LIMIT} پیام در {FLOOD_WINDOW} ثانیه (اسپم)"
        elif chat.block_links and has_link(m):
            reason = "ارسال لینک"
        elif chat.block_forwards and m.forward_origin is not None:
            reason = "فوروارد پیام"
        if reason:
            with suppress(TelegramAPIError):
                await m.delete()
            result = await moderation.add_warn(bot, session, chat, member, 0, "ضد اسپم", reason, public=True)
            notice = await m.answer(result)
            asyncio.create_task(_delete_later(bot, m.chat.id, notice.message_id, 45))
            return

    if await fun.maybe_lookup(m, bot, session, settings.admin_ids):
        return
    await fun.maybe_trigger(m, bot)
