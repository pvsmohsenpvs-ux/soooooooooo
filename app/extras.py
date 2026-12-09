"""پروکسی‌ها، تعویض تگ تلگرام با سکه و سکهٔ روزانه."""
import re
from contextlib import suppress
from datetime import datetime
from urllib.parse import parse_qs

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.methods.base import TelegramMethod
from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, Text, select
from sqlalchemy.orm import Mapped, mapped_column

from app import db
from app.models import Base
from app.utils import utcnow

PROXY_OPS = {"h": "همراه اول", "i": "ایرانسل", "s": "شاتل"}
PROXY_ICON = {"h": "📱", "i": "📶", "s": "🌐"}
PROXY_SHOWN = 5       # حداکثر تعداد پروکسی که با هر بار زدن دکمه نشان داده می‌شود (تصادفی)

TAG_COST = 5          # هزینهٔ تعویض تگ (سکه)
TAG_DAYS = 7          # مدت ماندن تگ جدید
TAG_MAX_LEN = 16      # سقف طول تگ در تلگرام
DAILY_REWARD = 1      # جایزهٔ سکهٔ روزانه


class Proxy(Base):
    """پروکسی‌هایی که ادمین از پنل بارگذاری می‌کند (برای هر گروه و هر اپراتور)."""
    __tablename__ = "proxies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    operator: Mapped[str] = mapped_column(String(1))      # h = همراه اول | i = ایرانسل | s = شاتل
    link: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TagSwap(Base):
    """تعویض موقت تگ تلگرام با سکه؛ بعد از expires_at تگ قبلی برمی‌گردد."""
    __tablename__ = "tag_swaps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    old_tag: Mapped[str | None] = mapped_column(String(64), nullable=True)
    new_tag: Mapped[str] = mapped_column(String(64), default="")
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# ---------- پروکسی ----------
_PROXY_RE = re.compile(r"(?:tg://proxy|https?://(?:t|telegram)\.me/proxy)\?[^\s<>\"']+", re.I)


def parse_proxies(text: str) -> list:
    """لینک‌های پروکسی تلگرام را از متن بیرون می‌کشد (یکتا و به شکل https://t.me/proxy?...)."""
    out = []
    for raw in _PROXY_RE.findall(text or ""):
        query = raw.split("?", 1)[1]
        q = parse_qs(query.replace("&amp;", "&"))
        if not (q.get("server") and q.get("port")):
            continue
        link = "https://t.me/proxy?" + query.replace("&amp;", "&")
        if link not in out:
            out.append(link)
    return out


def proxy_label(link: str) -> str:
    q = parse_qs(link.split("?", 1)[1]) if "?" in link else {}
    return f"{(q.get('server') or ['?'])[0]}:{(q.get('port') or ['?'])[0]}"[:34]


# ---------- تگ تلگرام (Bot API 9.5: setChatMemberTag) ----------
class SetChatMemberTag(TelegramMethod[bool]):
    __returning__ = bool
    __api_method__ = "setChatMemberTag"

    chat_id: int
    user_id: int
    tag: str | None = None      # خالی یعنی حذف تگ


async def set_tag(bot: Bot, chat_id: int, user_id: int, tag) -> None:
    await bot(SetChatMemberTag(chat_id=chat_id, user_id=user_id, tag=tag or None))


async def current_tag(bot: Bot, chat_id: int, user_id: int):
    cm = await bot.get_chat_member(chat_id, user_id)
    return getattr(cm, "tag", None)


async def restore_tags(bot: Bot) -> None:
    """تگ‌هایی که یک هفته‌شان تمام شده به تگ قبلی برمی‌گردند (کار زمان‌بندی‌شده)."""
    async with db.Session() as s:
        rows = (await s.scalars(select(TagSwap).where(
            TagSwap.done.is_(False), TagSwap.expires_at <= utcnow()))).all()
        for r in rows:
            try:
                await set_tag(bot, r.chat_id, r.user_id, r.old_tag)
            except TelegramBadRequest:   # کاربر از گروه رفته یا دسترسی نیست؛ دیگر تلاش نمی‌شود
                pass
            except TelegramAPIError:     # خطای موقت؛ دفعهٔ بعد دوباره
                continue
            r.done = True
        await s.commit()
