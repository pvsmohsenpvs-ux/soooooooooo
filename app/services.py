import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from sqlalchemy import select

from app.models import AuditLog, Chat, Member
from app.utils import utcnow

STAFF_ROLES = ("teacher", "assistant")


async def audit(s, chat_id, actor_id, actor_name, action, target_id=None, details=""):
    s.add(AuditLog(chat_id=chat_id, actor_id=actor_id, actor_name=actor_name or "",
                   action=action, target_id=target_id, details=details or ""))


async def upsert_chat(s, chat_id: int, title: str) -> Chat:
    chat = await s.get(Chat, chat_id)
    if chat is None:
        chat = Chat(id=chat_id, title=title or "")
        s.add(chat)
        await s.flush()
    elif title and chat.title != title:
        chat.title = title
    return chat


async def get_member(s, chat_id: int, user_id: int):
    return await s.scalar(select(Member).where(Member.chat_id == chat_id, Member.user_id == user_id))


async def touch_member(s, chat_id: int, user, inc: int = 0) -> Member:
    m = await get_member(s, chat_id, user.id)
    if m is None:
        m = Member(chat_id=chat_id, user_id=user.id, username=user.username,
                   full_name=user.full_name, messages=inc, warns=0, role="student")
        s.add(m)
        await s.flush()
    else:
        m.username = user.username
        m.full_name = user.full_name
        m.last_seen = utcnow()
        m.messages += inc
    return m


async def staff_chats(s, user_id: int, admin_ids) -> list:
    if user_id in admin_ids:
        return list((await s.scalars(select(Chat).order_by(Chat.title))).all())
    q = (select(Chat).join(Member, Member.chat_id == Chat.id)
         .where(Member.user_id == user_id, Member.role.in_(STAFF_ROLES)).order_by(Chat.title))
    return list((await s.scalars(q)).all())


async def role_of(s, chat_id: int, user_id: int, admin_ids):
    if user_id in admin_ids:
        return "teacher"
    m = await get_member(s, chat_id, user_id)
    return m.role if m else None


async def can_manage(s, chat_id, user_id, admin_ids) -> bool:
    return (await role_of(s, chat_id, user_id, admin_ids)) in STAFF_ROLES


async def can_admin(s, chat_id, user_id, admin_ids) -> bool:
    return (await role_of(s, chat_id, user_id, admin_ids)) == "teacher"


async def sync_admins(bot: Bot, s, chat_id: int) -> None:
    """ادمین‌های تلگرام گروه را به‌عنوان استاد/دستیار ثبت می‌کند (فقط ارتقا)."""
    for a in await bot.get_chat_administrators(chat_id):
        if a.user.is_bot:
            continue
        m = await touch_member(s, chat_id, a.user)
        if m.role == "student":
            m.role = "teacher" if a.status == "creator" else "assistant"


log = logging.getLogger("group_link")
LATEST_MSG = 999999999


async def group_link(bot: Bot, s, chat_id: int):
    """لینک بازگشت به گروه.

    ۱) گروه عمومی: لینک یوزرنیم (هیچ‌وقت منقضی نمی‌شود)
    ۲) سوپرگروه خصوصی: لینک t.me/c/... که برای اعضا گروه را روی آخرین پیام باز می‌کند و
       منقضی/ابطال نمی‌شود (برخلاف لینک دعوت که با ابطال توسط ادمین «link has expired» می‌دهد)
    ۳) فقط در غیر این صورت: لینک دعوت.
    """
    chat = await s.get(Chat, chat_id)
    try:
        info = await bot.get_chat(chat_id)
    except TelegramAPIError:
        info = None
    if info is not None and info.username:
        log.info("back link (public) chat=%s -> https://t.me/%s", chat_id, info.username)
        return f"https://t.me/{info.username}"
    sid = str(chat_id)
    if sid.startswith("-100"):
        # شمارهٔ پیام خیلی بزرگ = پیامی که وجود ندارد؛ تلگرام گروه را روی آخرین پیام باز می‌کند (نه پیام اول)
        link = f"https://t.me/c/{sid[4:]}/{LATEST_MSG}"
        log.info("back link (supergroup) chat=%s -> %s", chat_id, link)
        return link
    if chat and chat.invite_link:
        log.warning("back link (OLD cached invite) chat=%s -> %s", chat_id, chat.invite_link)
        return chat.invite_link
    try:
        link = (info.invite_link if info else None) or (
            await bot.create_chat_invite_link(chat_id, name="ثبت تولد")).invite_link
    except TelegramAPIError:
        return None
    if chat:
        chat.invite_link = link
    return link
