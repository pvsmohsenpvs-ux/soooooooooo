import random
from datetime import datetime, timedelta, timezone

import jdatetime
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.utils import _DIGITS, TZ, esc, fmt_left, jfmt, utcnow


FLOOD_LIMIT = 3     # بیش از ۳ پیام ...
FLOOD_WINDOW = 10   # ... در ۱۰ ثانیه = اسپم


def now_local() -> datetime:
    return datetime.now(TZ)


WAKE_HOUR = 7   # ساعت بیدار شدن ربات (وقت تهران)
SLEEP_TEXT = ("😴 <b>ربات رفت لالا...</b>\n━━━━━━━━━━━━━━━━\n"
              f"تا فردا صبح ساعت {WAKE_HOUR} بیدار نمی‌شم و دستور <code>ai</code> کار نمی‌کنه.\n"
              "شب همگی بخیر 🌙")
WAKE_TEXT = ("☀️ <b>صبح بخیر!</b>\n━━━━━━━━━━━━━━━━\n"
             "ربات بیدار شد و دستور <code>ai</code> دوباره فعاله 🤖✨\nروز خوبی داشته باشید!")


def next_wake():
    """نزدیک‌ترین ساعت ۷ صبح (وقت تهران) به‌صورت UTC بدون tzinfo"""
    now = now_local()
    t = now.replace(hour=WAKE_HOUR, minute=0, second=0, microsecond=0)
    if t <= now:
        t += timedelta(days=1)
    return t.astimezone(timezone.utc).replace(tzinfo=None)


def is_sleeping(chat) -> bool:
    return bool(chat and chat.sleep_until and chat.sleep_until > utcnow())


def jtoday() -> jdatetime.date:
    return jdatetime.date.fromgregorian(date=now_local().date())


def parse_birthday(text: str):
    """'1380/05/20' یا '05/20' -> (سال|None, ماه, روز) یا None"""
    t = (text or "").translate(_DIGITS).strip().replace("-", "/")
    try:
        nums = [int(p) for p in t.split("/")]
    except ValueError:
        return None
    if len(nums) == 3:
        y, m, d = nums
    elif len(nums) == 2:
        y, (m, d) = None, nums
    else:
        return None
    if not 1 <= m <= 12 or d < 1 or d > (31 if m <= 6 else 30):
        return None
    if y is not None and not 1300 <= y <= jtoday().year:
        return None
    return y, m, d


def fmt_bd(y, m, d) -> str:
    return f"{y}/{m:02d}/{d:02d}" if y else f"{m:02d}/{d:02d}"


def _safe_date(y, m, d):
    for dd in (d, d - 1):
        try:
            return jdatetime.date(y, m, dd)
        except ValueError:
            continue
    return None


def days_until_birthday(today, m, d):
    for y in (today.year, today.year + 1):
        c = _safe_date(y, m, d)
        if c and c >= today:
            return (c.togregorian() - today.togregorian()).days
    return None


def is_birthday_today(today, m, d) -> bool:
    if (m, d) == (today.month, today.day):
        return True
    return today.month == 12 and today.day == 29 and not today.isleap() and (m, d) == (12, 30)


CONGRATS = [
    ("🎂✨ <b>تولدت مبارک {who}!</b> ✨🎂\n\n"
     "امروز روز توئه؛ امیدواریم سالی پر از موفقیت، خنده و نمره‌های عالی پیش رو داشته باشی.\n"
     "همهٔ کلاس برات آرزوی بهترین‌ها رو داره 🎈🥳"),
    ("🎉🎁 <b>امروز تولد {who} است!</b> 🎁🎉\n\n"
     "یه دنیا شادی، سلامتی و موفقیت برات آرزو می‌کنیم.\n"
     "بچه‌ها، تبریک یادتون نره! 🥳🎂"),
    ("🥳🎈 <b>{who} عزیز، تولدت مبارک!</b> 🎈🥳\n\n"
     "سال جدید زندگی‌ت پر از اتفاق‌های خوب باشه.\n"
     "از طرف همهٔ اعضای گروه، یه تبریک بزرگ 💐🎂"),
]


def congrats_text(who: str, year, today) -> str:
    text = random.choice(CONGRATS).format(who=who)
    if year and today.year - year > 0:
        text += f"\n\n🎈 امروز <b>{today.year - year}</b> ساله شدی!"
    return text


BIG_LINE = "━━━━━━━━━━━━━━━━━━"


def announce_text(body: str) -> str:
    """پیام اطلاعیه در گروه: عنوان درشت و متن اطلاعیه زیرش."""
    return f"📢📢 <b>اطلاعیه</b> 📢📢\n{BIG_LINE}\n\n{body}"


def assignment_text(title: str, left, header: str = "📝 تکلیف جدید") -> str:
    """پیام تکلیف در گروه (ارسال دستی و یادآوری خودکار)."""
    return (f"🚨 <b>{header}</b> 🚨\n{BIG_LINE}\n\n"
            f"📚 <b>{esc(title)}</b>\n\n"
            f"⏳ زمان باقی‌مانده: <b>{fmt_left(left)}</b>\n{BIG_LINE}")


def countdown_text(cd, now=None):
    """-> (متن، تمام‌شده؟)"""
    now = now or utcnow()
    left = cd.due_at - now
    if left.total_seconds() <= 0:
        return (f"🎉✅ <b>شمارش معکوس تمام شد</b> ✅🎉\n{BIG_LINE}\n\n"
                f"🎯 <b>{esc(cd.title)}</b>\n\nزمانش رسید! 🎊\n{BIG_LINE}"), True
    due_d = cd.due_at.replace(tzinfo=timezone.utc).astimezone(TZ).date()
    today_d = now.replace(tzinfo=timezone.utc).astimezone(TZ).date()
    days = (due_d - today_d).days
    if days >= 1:
        body = f"🔥🔥 <b>{days} روز</b> مانده 🔥🔥"
    else:
        h = int(left.total_seconds() // 3600)
        body = "🚨 <b>امروز است!</b> 🚨\n" + (f"⏰ حدود <b>{h} ساعت</b> مانده" if h >= 1 else "⏰ <b>کمتر از ۱ ساعت</b> مانده")
    return (f"⏳✨ <b>شمارش معکوس</b> ✨⏳\n{BIG_LINE}\n\n"
            f"🎯 <b>{esc(cd.title)}</b>\n\n"
            f"🗓 {jfmt(cd.due_at)}\n\n{body}\n{BIG_LINE}"), False


DEFAULT_RULES = (
    "1️⃣ احترام متقابل را رعایت کنید؛ توهین و تمسخر ممنوع است.\n"
    "2️⃣ از ارسال لینک، تبلیغات و پیام‌های بی‌ربط خودداری کنید.\n"
    "3️⃣ پیام‌های پشت‌سرهم و تکراری (اسپم) نفرستید.\n"
    "4️⃣ سؤال‌های درسی را واضح و کامل بپرسید و اطلاعیه‌ها را دنبال کنید.\n"
    "5️⃣ تصمیم نهایی دربارهٔ موارد اختلافی با ادمین است."
)


AI_GUIDE = (
    "🤖 <b>دستیار هوشمند کلاس</b>\n"
    "برای استفاده از قابلیت‌های ربات کافیه توی گروه فقط بنویسی:\n"
    "<code>ai</code>\n\n"
    "بعدش یه منو میاد و هر کسی می‌تونه دکمه‌هاش رو بزنه 👇\n\n"
    "🧠 تست IQ\n"
    "🌈 تست گی بودن\n"
    "💅 تست فمبوی بودن\n"
    "👤 پروفایل من\n"
    "🏆 لیدربورد فعالیت\n"
    "📜 قوانین گروه\n"
    "🚫 وضعیت بن‌شده‌ها و سکوت‌شده‌ها\n"
    "🏷 دیدن لقب و نقش بچه‌ها\n"
    "🔮 فال حافظ (یا بنویس: <code>ai فال</code>)\n"
    "📅 برنامهٔ کلاسی (یا بنویس: <code>ai برنامه</code> / <code>ai امروز چه کلاسی داریم</code>)\n\n"
    "⭕ <b>بازی دوز</b>\n"
    "منوی ai ← بازی‌ها ← «بازی دوز» را بزن تا چالش ساخته شود؛ هر کس «قبول چالش» را بزند حریف توست.\n"
    "🪙 همه از ابتدا ۱۰ سکه دارند. با شروع بازی از هر نفر ۱ سکه کم می‌شود و برنده ۲ سکه می‌گیرد "
    "(اگر مساوی شود سکه‌ها برمی‌گردد).\n"
    "🎮 بازی داخل ربات (چت خصوصی) انجام می‌شود؛ دکمهٔ «ورود به بازی» را بزن. بعد از بازی با دکمهٔ «بازگشت به گروه» برمی‌گردی.\n"
    "⏱ هر حرکت ۳ دقیقه وقت دارد؛ اگر حرکت نکنی حریف برنده می‌شود.\n"
    "🏆 نفرات برتر سکه را از منوی بازی‌ها ببین. آخر هر ماه سکهٔ همه دوباره ۱۰ می‌شود.\n"
    "🎁 آخر هر ماه به کسی که در لیدربورد سکه اول باشد ۱۰ گیگ کانفیگ هدیه داده می‌شود!"
)


def rules_text(chat, guide: bool = True) -> str:
    """قوانین گروه؛ با guide=True راهنمای ai هم زیرش می‌آید."""
    text = f"📜 <b>قوانین گروه</b>\n━━━━━━━━━━━━━━━━\n{chat.rules or DEFAULT_RULES}"
    if guide:
        text += f"\n\n━━━━━━━━━━━━━━━━\n{AI_GUIDE}"
    return text


def short_welcome(who: str) -> str:
    """پیام کوتاه (۳ خط) برای همهٔ گروه"""
    return (f"🎉 {who} به گروه ملحق شد!\n"
            f"👋 خوش اومدی؛ قوانین گروه را از دکمهٔ زیر ببین.\n"
            f"🎂 تاریخ تولدت رو ثبت کن تا روزش تبریک بگیم!")


async def deep_link(bot: Bot, payload: str) -> str:
    me = await bot.me()
    return f"https://t.me/{me.username}?start={payload}"


async def bd_markup(bot: Bot, chat_id=None) -> InlineKeyboardMarkup:
    payload = f"bd_{chat_id}" if chat_id else "bd"
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🎂 ثبت تاریخ تولد", url=await deep_link(bot, payload))]])


async def welcome_markup(bot: Bot, chat_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📜 قوانین", url=await deep_link(bot, f"w_{chat_id}"))],
        [InlineKeyboardButton(text="🎂 ثبت تاریخ تولد", url=await deep_link(bot, f"bd_{chat_id}"))],
        [InlineKeyboardButton(text="📖 راهنما", url=await deep_link(bot, "help"))],
    ])
