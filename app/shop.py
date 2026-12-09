"""فروشگاه ai: خرید کانفیگ v2ray با سکه، سفارش برای ادمین و قفل «تأیید خواندن» روی پنل مدیریت."""
import re
from contextlib import suppress
from datetime import datetime

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, select, update
from sqlalchemy.orm import Mapped, mapped_column

from app.coins import Wallet, get_wallet
from app.models import Base
from app.utils import LINE, esc, jfmt, mention, utcnow

PRICE_PER_GB = 5               # هر ۱ گیگ کانفیگ چند سکه
MIN_GB = 20                    # حداقل حجم (حجم دلخواه)
PACKS = (20, 30, 50)           # حجم‌های آمادهٔ فروشگاه
MAX_DIGITS = 5                 # سقف تعداد رقم در حجم دلخواه (جلوگیری از عدد بی‌معنی)

BLOCK_TEXT = "⛔ اول «تأیید خواندن» سفارش کانفیگ را بزنید؛ تا آن موقع پنل مدیریت کار نمی‌کند."
BLOCK_ALERT = "⛔ اول تأیید خواندن سفارش کانفیگ را بزنید؛ سفارش برایتان دوباره فرستاده شد."


class ConfigOrder(Base):
    """سفارش خرید کانفیگ؛ تا وقتی ادمین «خواندم» را نزند، پنل مدیریت ادمین قفل است."""
    __tablename__ = "config_orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    chat_title: Mapped[str] = mapped_column(String(255), default="")
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    user_name: Mapped[str] = mapped_column(String(255), default="")
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    gb: Mapped[int] = mapped_column(Integer)
    coins: Mapped[int] = mapped_column(Integer)
    user_notified: Mapped[bool] = mapped_column(Boolean, default=False)   # پیام «در حال انجام» به کاربر رسیده؟
    acked: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    acked_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ShopOrd(CallbackData, prefix="so"):
    a: str          # ack (خواندم) | snd (ارسال کانفیگ) | x (لغو ارسال)
    o: int          # شمارهٔ سفارش


# ---------- قیمت و ورودی ----------
_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_TO_LATIN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
_GB_RE = re.compile(r"^(\d{1,%d})\s*(?:گیگ|گیگابایت|gb|g)?$" % MAX_DIGITS, re.I)


def fa(n) -> str:
    """عدد با ارقام فارسی"""
    return str(n).translate(_FA)


def price(gb: int) -> int:
    return gb * PRICE_PER_GB


def valid_gb(gb: int) -> bool:
    return MIN_GB <= gb < 10 ** MAX_DIGITS


def parse_gb(text: str):
    """«45» یا «۴۵ گیگ» -> 45؛ نامعتبر -> None (بررسی حداقل با خود فراخواننده است)"""
    m = _GB_RE.match((text or "").translate(_TO_LATIN).strip())
    return int(m.group(1)) if m else None


def confirm_text(gb: int, balance: int) -> str:
    return (f"🛒 <b>تأیید خرید کانفیگ</b>\n{LINE}\n"
            f"🔐 نوع: <b>کانفیگ v2ray</b>\n"
            f"📦 حجم: <b>{fa(gb)} گیگ</b>\n"
            f"🪙 هزینه: <b>{fa(price(gb))} سکه</b>\n"
            f"💰 موجودی تو: <b>{fa(balance)} سکه</b>\n\n"
            "پرداخت انجام بشه؟ 👇")


def low_coins_text(gb: int, balance: int) -> str:
    return f"🪙 سکه‌ات کافی نیست؛ {fa(gb)} گیگ کانفیگ {fa(price(gb))} سکه لازم داره (موجودی: {fa(balance)})."


# ---------- متن‌ها ----------
def user_text(o: ConfigOrder) -> str:
    head = (f"🛒 <b>خرید کانفیگ v2ray</b>\n{LINE}\n"
            f"📦 حجم: <b>{fa(o.gb)} گیگ</b>\n🪙 پرداخت‌شده: <b>{fa(o.coins)} سکه</b>\n"
            f"🧾 شمارهٔ سفارش: <b>{fa(o.id)}</b>\n\n")
    if o.delivered:
        return head + "✅ کانفیگ این سفارش برای شما ارسال شده است."
    return head + ("⏳ خرید کانفیگ برای شما در حال انجام است و هر موقع ادمین ارسال کرد، "
                   "داخل همین ربات برای شما ارسال می‌شود.")


def admin_text(o: ConfigOrder) -> str:
    uname = f"@{esc(o.username)}" if o.username else "—"
    body = (f"🛒 <b>سفارش جدید کانفیگ v2ray</b> · #{o.id}\n{LINE}\n"
            f"👤 خریدار: {mention(o.user_id, o.user_name or str(o.user_id))}\n"
            f"🆔 <code>{o.user_id}</code>\n🔗 یوزرنیم: {uname}\n"
            f"💬 گروه: {esc(o.chat_title) or o.chat_id}\n"
            f"📦 حجم: <b>{o.gb} گیگ</b>\n🪙 پرداخت‌شده: <b>{o.coins} سکه</b>\n"
            f"🕒 زمان: {jfmt(o.created_at)}\n\n")
    if not o.acked:
        return body + ("👇 بعد از خواندن، دکمهٔ تأیید را بزن.\n"
                       "⚠️ تا تأیید نکنی پنل مدیریت کار نمی‌کند.")
    body += f"✅ <b>خواندن تأیید شد</b> — {jfmt(o.acked_at)}\n"
    if o.delivered:
        return body + f"📦 کانفیگ برای کاربر ارسال شد — {jfmt(o.delivered_at)}"
    return body + "📤 وقتی کانفیگ آماده شد، دکمهٔ «ارسال کانفیگ» را بزن."


def admin_markup(o: ConfigOrder):
    if o.delivered:
        return None
    if not o.acked:
        row = [InlineKeyboardButton(text="✅ خواندم و تأیید می‌کنم", style="success",
                                    callback_data=ShopOrd(a="ack", o=o.id).pack())]
    else:
        row = [InlineKeyboardButton(text="📤 ارسال کانفیگ به کاربر", style="primary",
                                    callback_data=ShopOrd(a="snd", o=o.id).pack())]
    return InlineKeyboardMarkup(inline_keyboard=[row])


# ---------- خرید ----------
async def purchase(bot: Bot, session, chat_id: int, chat_title: str, user, gb: int, admin_ids):
    """سکه را اتمیک کم می‌کند، سفارش می‌سازد، به کاربر و ادمین‌ها خبر می‌دهد.
    -> (order, None) یا (None, متن خطا)"""
    cost = price(gb)
    await get_wallet(session, chat_id, user.id)
    res = await session.execute(update(Wallet).where(
        Wallet.chat_id == chat_id, Wallet.user_id == user.id, Wallet.coins >= cost
    ).values(coins=Wallet.coins - cost))
    if not res.rowcount:
        coins = await session.scalar(select(Wallet.coins).where(Wallet.chat_id == chat_id, Wallet.user_id == user.id))
        return None, low_coins_text(gb, coins or 0)
    order = ConfigOrder(chat_id=chat_id, chat_title=(chat_title or "")[:255], user_id=user.id,
                        user_name=(user.full_name or "")[:255], username=user.username, gb=gb, coins=cost)
    session.add(order)
    await session.commit()   # اول ثبت می‌شود تا اگر ارسال پیام خطا داد، سفارش و سکه از دست نرود
    try:
        await bot.send_message(user.id, user_text(order))
        order.user_notified = True
    except TelegramAPIError:   # کاربر هنوز ربات را استارت نکرده؛ با لینک داخل گروه وارد می‌شود
        pass
    for admin_id in sorted(admin_ids):
        with suppress(TelegramAPIError):
            await bot.send_message(admin_id, admin_text(order), reply_markup=admin_markup(order))
    await session.commit()
    return order, None


# ---------- قفل پنل مدیریت ----------
async def has_unacked(session) -> bool:
    return await session.scalar(select(ConfigOrder.id).where(ConfigOrder.acked.is_(False)).limit(1)) is not None


async def blocked(session, user_id: int, admin_ids) -> bool:
    """True یعنی این ادمین هنوز سفارشی را «تأیید خواندن» نکرده و پنل باید بسته بماند."""
    return user_id in admin_ids and await has_unacked(session)


async def resend_pending(bot: Bot, session, admin_id: int, limit: int = 3) -> None:
    """سفارش‌های تأییدنشده را دوباره (با دکمهٔ تأیید) برای ادمین می‌فرستد."""
    rows = (await session.scalars(select(ConfigOrder).where(ConfigOrder.acked.is_(False))
                                  .order_by(ConfigOrder.id).limit(limit))).all()
    for o in rows:
        with suppress(TelegramAPIError):
            await bot.send_message(admin_id, admin_text(o), reply_markup=admin_markup(o))


async def on_user_start(m, session, args: str) -> None:
    """لینک «رفتن به ربات» بعد از خرید (/start order_<شماره>): وضعیت سفارش برای خود خریدار."""
    tail = args[len("order_"):]
    o = await session.get(ConfigOrder, int(tail)) if tail.isdigit() else None
    if o is None or o.user_id != m.from_user.id:
        return await m.answer("❌ این سفارش پیدا نشد.")
    o.user_notified = True
    await m.answer(user_text(o))
