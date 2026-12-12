"""منوی «ai» داخل گروه: تست‌های سرگرمی، پروفایل، لیدربورد و پرسش از هوش مصنوعی."""
import asyncio
import random
import re
import time
from contextlib import suppress
from datetime import datetime, timedelta

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (CallbackQuery, InaccessibleMessage, InlineKeyboardButton, InlineKeyboardMarkup,
                           LinkPreviewOptions, Message)
from sqlalchemy import func, select, update

from app import ai, apifootball, extras, football, hafez, prayer, prices, shop, weather
from app import fa_football as fa
from app import schedule as sched
from app.coins import Wallet, get_wallet
from app.callbacks import AiMenu
from app.handlers import iran, ttt
from app.extras import Proxy, TagSwap
from app.models import IranMatch
from app.models import Birthday, Chat, ClassSlot, Member
from app.features import AI_GUIDE, fmt_bd, is_sleeping, rules_text
from app.services import get_member, touch_member
from app.utils import LINE, TZ, bar, esc, fmt_left, jfmt, mention, utcnow

router = Router()

# «ai» یا «ای آی» در ابتدای پیام (aim، air و … فعال نمی‌کنند)
AI_RE = re.compile(r"^\s*(?:ai|ای[\s\u200c]*آی)(?![A-Za-z0-9_])[\s:،,\-]*(.*)$", re.I | re.S)
ROLE_NAME = {"teacher": "استاد 🎓", "assistant": "دستیار 🧑‍🏫", "student": "دانشجو 👤"}
DAILY_AI_LIMIT = 25
_cooldown: dict = {}
_ai_daily: dict = {}
_fal_daily: dict = {}   # (user, تاریخ تهران) -> تعداد فال امروز
_lookup: dict = {}   # (chat, user) -> زمان انقضای انتظار برای آیدی «لقب و نقش»
TAG_WAIT = 180       # ثانیه؛ اگر کاربر در این مدت تگ نفرستد، پیام ربات پاک می‌شود
_tagwait: dict = {}  # (chat, user) -> (زمان انقضا، شمارهٔ پیام درخواست ربات)
_cfgwait: dict = {}  # (chat, user) -> (زمان انقضا، شمارهٔ پیام درخواست، مرحله gb|name، حجم) برای خرید کانفیگ
_cfgpend: dict = {}  # (chat, user) -> (حجم، اسم کانفیگ، زمان انقضا)؛ خریدِ منتظر تأیید پرداخت
ID_RE = re.compile(r"^(?:\d{5,15}|@?[A-Za-z0-9_]{4,32})$")


def _cool(key, seconds: int) -> bool:
    """True یعنی هنوز در انتظار است."""
    now = time.monotonic()
    if len(_cooldown) > 5000:  # جلوگیری از رشد بی‌نهایت حافظه
        _cooldown.clear()
    if now - _cooldown.get(key, 0) < seconds:
        return True
    _cooldown[key] = now
    return False


async def _delete_later(bot: Bot, chat_id: int, message_id: int, delay: int) -> None:
    await asyncio.sleep(delay)
    with suppress(TelegramAPIError):
        await bot.delete_message(chat_id, message_id)


MENU_IDLE = 180          # ثانیه؛ اگر منو در این مدت عوض نشود، پیام ربات پاک می‌شود
_menu_gen: dict = {}     # (chat, message) -> شمارندهٔ آخرین تغییر منو
_last_menu: dict = {}    # (chat, user) -> شمارهٔ پیام آخرین منوی «ai» که برای این کاربر فرستاده شده


def _arm(bot: Bot, chat_id: int, message_id: int, delay: int = MENU_IDLE) -> None:
    """تایمر پاک‌شدنِ منو را از نو شروع می‌کند؛ هر تغییر منو تایمر قبلی را بی‌اثر می‌کند."""
    key = (chat_id, message_id)
    if len(_menu_gen) > 5000:
        _menu_gen.clear()
    gen = _menu_gen[key] = _menu_gen.get(key, 0) + 1

    async def _later() -> None:
        await asyncio.sleep(delay)
        if _menu_gen.get(key) == gen:
            _menu_gen.pop(key, None)
            with suppress(TelegramAPIError):
                await bot.delete_message(chat_id, message_id)
    asyncio.create_task(_later())


VIEWS = {"c_fb": "football", "c_t": "tests", "c_g": "games", "c_p": "profile", "c_r": "rules", "c_ttt": "ttt", "c_tb": "tttbot", "c_s": "sched", "c_px": "proxy",
         "c_shop": "shop", "c_cfg": "shopcfg", "c_v2": "shopv2", "c_pr": "prices", "c_w": "weather", "c_ph": "prayer"}
VIEW_TEXT = {
    "home": f"🤖 <b>دستیار هوشمند کلاس</b>\n{LINE}\nیکی از دسته‌ها را انتخاب کن 👇",
    "football": f"⚽ <b>فوتبال امروز</b>\n{LINE}\nکدوم بازی‌ها رو می‌خوای؟ 👇",
    "tests": f"🎮 <b>تست‌ها</b>\n{LINE}\nیکی را انتخاب کن 👇",
    "games": f"🎯 <b>بازی‌ها</b>\n{LINE}\nیکی را انتخاب کن 👇",
    "ttt": f"⭕ <b>بازی دوز</b>\n{LINE}\nبا کی بازی می‌کنی؟ 👇",
    "tttbot": f"🤖 <b>بازی با ربات</b>\n{LINE}\nسطح ربات را انتخاب کن 👇\n\n"
              "😌 راحت: ربات تصادفی بازی می‌کند\n🙂 نرمال: برد و بلاک را بلد است\n"
              "😈 سخت: بی‌نقص؛ نمی‌شود بردش\n🇮🇷 ایران مود: بی‌نقص و گاهی دوتا حرکت می‌زند!",
    "proxy": f"🛡 <b>پروکسی</b>\n{LINE}\nاپراتور خودت را انتخاب کن 👇",
    "sched": f"📅 <b>برنامهٔ کلاسی</b>\n{LINE}\nکدوم رو می‌خوای؟ 👇",
    "shop": f"🛍 <b>فروشگاه ai</b>\n{LINE}\nیکی را انتخاب کن 👇",
    "shopcfg": f"⚙️ <b>خرید کانفیگ</b>\n{LINE}\nنوع کانفیگ را انتخاب کن 👇",
    "shopv2": (f"🔐 <b>کانفیگ v2ray</b>\n{LINE}\n💰 هر ۱ گیگ کانفیگ <b>{shop.fa(shop.PRICE_PER_GB)} سکه</b> می‌باشد.\n\n"
               "حجم مورد نظر را انتخاب کن 👇"),
    "prices": f"💰 <b>قیمت ارز</b>\n{LINE}\nکدوم قیمت رو می‌خوای؟ 👇",
    "weather": f"🌤 <b>هواشناسی و آلودگی هوا</b>\n{LINE}\nشهرت رو انتخاب کن 👇",
    "prayer": f"🕌 <b>اوقات شرعی</b>\n{LINE}\nشهرت رو انتخاب کن 👇",
    "profile": f"👤 <b>پروفایل و لیدربورد</b>\n{LINE}\nیکی را انتخاب کن 👇",
    "rules": f"📜 <b>قوانین و راهنما</b>\n{LINE}\nیکی را انتخاب کن 👇",
}


# رنگ دکمه‌ها (Bot API 9.4+): primary آبی، success سبز، danger قرمز؛ در نسخه‌های قدیمی تلگرام نادیده گرفته می‌شود
STYLE = {"close": "danger",
         "c_t": "primary", "c_g": "primary", "c_p": "primary", "c_r": "primary",
         "c_fb": "success", "fal": "primary", "c_s": "success",
         "fbf": "primary", "fbi": "primary",
         "iq": "primary", "gay": "primary", "fem": "primary",
         "coin": "primary", "c_ttt": "primary", "coins": "primary", "daily": "success",
         "ttt_u": "primary", "c_tb": "primary",
         "tb_e": "primary", "tb_n": "primary", "tb_h": "primary", "tb_i": "primary",
         "c_pr": "primary", "c_w": "primary", "c_ph": "primary", "pr_g": "primary", "pr_d": "primary", "pr_f": "primary",
         "c_px": "primary", "tag": "primary", "c_shop": "primary", "c_cfg": "primary", "c_v2": "primary",
         "cb_c": "primary", "ord": "success", **{f"cb_{g}": "success" for g in shop.PACKS}, "px_h": "primary", "px_i": "primary", "px_s": "primary",
         "s_t": "success", "s_n": "primary", "s_w": "primary",
         "me": "primary", "board": "primary", "roles": "primary",
         "rules": "primary", "help": "primary", "bans": "danger"}


def _day_icon() -> str:
    """عدد روزِ امروز (شمسی، وقت تهران) با ایموجی‌های بزرگ و واضح (مثل 1️⃣8️⃣)؛ جای ایموجی 📅 که عددش ثابت است."""
    import jdatetime
    n = jdatetime.date.fromgregorian(date=datetime.now(TZ).date()).day
    return "\u2066" + "".join(f"{c}\ufe0f\u20e3" for c in str(n)) + "\u2069"   # جداکنندهٔ چپ‌به‌راست: 19 برعکس (91) نمایش داده نشود


def _view_text(view: str) -> str:
    """متن هر صفحهٔ منو؛ در صفحهٔ برنامهٔ کلاسی آیکون 📅 با عدد امروز عوض می‌شود."""
    return VIEW_TEXT[view].replace("📅", _day_icon(), 1) if view == "sched" else VIEW_TEXT[view]


def _btn(text: str, data: str, style: str | None = None) -> InlineKeyboardButton:
    if style:
        try:
            return InlineKeyboardButton(text=text, callback_data=data, style=style)
        except Exception:  # noqa: BLE001  نسخهٔ قدیمی کتابخانه: دکمه بدون رنگ
            pass
    return InlineKeyboardButton(text=text, callback_data=data)


def menu_markup(uid: int, view: str = "home") -> InlineKeyboardMarkup:
    b = lambda t, a: _btn(t, AiMenu(u=uid, a=a).pack(), STYLE.get(a))
    if view == "tests":
        rows = [[b("💅 تست فمبوی بودن", "fem"), b("🌈 تست گی بودن", "gay")], [b("🧠 تست IQ", "iq")]]
    elif view == "games":
        rows = [[b("🪙 شیر یا خط", "coin"), b("⭕ بازی دوز", "c_ttt")],
                [b("🏆 نفرات برتر سکه", "coins"), b("🎁 سکه روزانه", "daily")]]
    elif view == "ttt":
        rows = [[b("👥 بازی با کاربر", "ttt_u"), b("🤖 بازی با ربات", "c_tb")]]
    elif view == "tttbot":
        rows = [[b("😌 راحت", "tb_e"), b("🙂 نرمال", "tb_n")], [b("😈 سخت", "tb_h"), b("🇮🇷 ایران مود", "tb_i")]]
    elif view == "proxy":
        rows = [[b("📱 همراه اول", "px_h"), b("📶 ایرانسل", "px_i"), b("🌐 شاتل", "px_s")]]
    elif view == "shop":
        rows = [[b("🏷 تعویض تگ با سکه", "tag"), b("⚙️ خرید کانفیگ", "c_cfg")],
                [b("📦 سفارش‌های من", "ord")]]
    elif view == "shopcfg":
        rows = [[b("🔐 کانفیگ v2ray", "c_v2")]]
    elif view == "shopv2":
        rows = [[b(f"📦 {shop.fa(g)} گیگ · {shop.fa(shop.price(g))} سکه", f"cb_{g}")] for g in shop.PACKS]
        rows.append([b(f"✏️ حجم دلخواه (حداقل {shop.fa(shop.MIN_GB)} گیگ)", "cb_c")])
    elif view == "prices":
        rows = [[b("🥇 قیمت طلا", "pr_g"), b("💵 قیمت دلار", "pr_d")], [b("🪙 ارزهای خارجی", "pr_f")]]
    elif view == "weather":
        names = [b(f"📍 {c[0]}", f"w_{i}") for i, c in enumerate(weather.CITIES)]
        rows = [names[i:i + 3] for i in range(0, len(names), 3)]
    elif view == "prayer":
        names = [b(f"📍 {c[0]}", f"ph_{i}") for i, c in enumerate(weather.CITIES)]
        rows = [names[i:i + 3] for i in range(0, len(names), 3)]
    elif view == "sched":
        rows = [[b(f"امروز {_day_icon()}", "s_t"), b("🌅 فردا", "s_n")], [b("🗓 کل هفته", "s_w")]]
    elif view == "football":
        rows = [[b("🌍 فوتبال خارجی", "fbf"), b("🇮🇷 فوتبال ایران", "fbi")]]
    elif view == "profile":
        rows = [[b("👤 پروفایل من", "me"), b("🏆 لیدربورد فعالیت", "board")], [b("🏷 لقب و نقش بچه‌ها", "roles")]]
    elif view == "rules":
        rows = [[b("📜 قوانین", "rules"), b("📖 راهنما", "help")], [b("🚫 بن‌شده و سکوت‌شده", "bans")]]
    else:
        return InlineKeyboardMarkup(inline_keyboard=[
            [b(f"{_day_icon()} برنامهٔ کلاسی", "c_s"), b("⚽ فوتبال امروز", "c_fb")],
            [b("🎯 بازی‌ها", "c_g"), b("🎮 تست‌ها", "c_t")],
            [b("💰 قیمت ارز", "c_pr"), b("🛡 پروکسی", "c_px")],
            [b("🔮 فال حافظ", "fal"), b("🛍 فروشگاه AI", "c_shop")],
            [b("🌤 هواشناسی و آلودگی هوا", "c_w")], [b("🕌 اوقات شرعی", "c_ph")],
            [b("👤 پروفایل و لیدربورد", "c_p")], [b("📜 قوانین و راهنما", "c_r")],
            [b("✖️ بستن منو", "close")]])
    back = {"ttt": "c_g", "tttbot": "c_ttt", "shopcfg": "c_shop", "shopv2": "c_cfg"}.get(view, "home")  # بازگشت به یک مرحله قبل
    rows.append([_btn("🔙 بازگشت", AiMenu(u=uid, a=back).pack()), b("✖️ بستن منو", "close")])  # بازگشت: بی‌رنگ
    return InlineKeyboardMarkup(inline_keyboard=rows)


SCHED_KIND = {"s_t": "today", "s_n": "tomorrow", "s_w": "week"}


async def post_schedule(bot: Bot, session, chat_id: int, kind: str):
    """برنامهٔ امروز/فردا/هفته را در گروه می‌فرستد. اگر نشد، متن خطا را برمی‌گرداند."""
    if _cool(("sch", chat_id, kind), 15):
        return "⏳ همین الان برنامه رو فرستادم؛ چند ثانیه صبر کن."
    slots = (await session.scalars(select(ClassSlot).where(ClassSlot.chat_id == chat_id))).all()
    now = datetime.now(TZ).replace(tzinfo=None)
    if not slots:
        text = sched.week_text([]) + "\n\n💡 استاد یا ادمین باید برنامه را از پنل مدیریت ثبت کند."
    elif kind == "week":
        text = sched.week_text(slots, sched.weekday_of(now), now=now)
    else:
        text = sched.day_text(slots, now, 0 if kind == "today" else 1)
    sent = await bot.send_message(chat_id, text)
    asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 300))
    return None


async def send_fal(bot: Bot, chat_id: int, u):
    """فال حافظ در گروه. اگر نشد، متن خطا را برمی‌گرداند."""
    if not hafez.available():
        return "📚 دیوان حافظ هنوز روی ربات بارگذاری نشده؛ ادمین باید فایل app/data/hafez.txt را اضافه کند."
    today = datetime.now(TZ).date().isoformat()
    key = (u.id, today)
    if _fal_daily.get(key, 0) >= hafez.DAILY_LIMIT:
        return f"🌙 امروز {hafez.DAILY_LIMIT} تا فال گرفتی؛ حافظ می‌گه «صبر پیشه کن» 😄 فردا دوباره بیا."
    if len(_fal_daily) > 5000:  # پاکسازی روزهای قبل
        for k in [k for k in _fal_daily if k[1] != today]:
            _fal_daily.pop(k, None)
    idx, g = hafez.pick()
    _fal_daily[key] = _fal_daily.get(key, 0) + 1
    markup = None
    if ai.enabled():
        markup = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(
            text="✨ تفسیر فال", callback_data=AiMenu(u=u.id, a=f"ft{idx}").pack())]])
    sent = await bot.send_message(chat_id, hafez.fal_text(mention(u.id, u.full_name), g), reply_markup=markup)
    asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 900))
    return None


async def maybe_trigger(m: Message, bot: Bot, session=None) -> bool:
    """اگر پیام با «ai» شروع شود: منو یا پاسخ هوش مصنوعی. True یعنی مصرف شد."""
    mt = AI_RE.match(m.text or m.caption or "")
    if not mt:
        return False
    question = mt.group(1).strip()
    u = m.from_user
    with suppress(TelegramAPIError):  # پیام خود کاربر پاک می‌شود و فقط ربات جواب می‌دهد
        await m.delete()
    if not question:
        # اگر همین کاربر قبلاً «ai» نوشته بود، پیام قبلیِ ربات (منوی قابلیت‌ها) پاک می‌شود
        mkey = (m.chat.id, u.id)
        prev_id = _last_menu.pop(mkey, None)
        if prev_id:
            with suppress(TelegramAPIError):
                await bot.delete_message(m.chat.id, prev_id)
        sent = await m.answer(
            f"🤖 <b>سلام {mention(u.id, u.full_name)}!</b>\n{LINE}\n"
            "من دستیار هوشمند کلاس هستم. یکی از دسته‌ها را انتخاب کن 👇",
            reply_markup=menu_markup(u.id))
        if len(_last_menu) > 5000:
            _last_menu.clear()
        _last_menu[mkey] = sent.message_id
        # اگر منو تا ۳ دقیقه عوض نشود، پیام منو پاک می‌شود
        _arm(bot, m.chat.id, sent.message_id)
        return True

    kind = sched.intent(question)  # «ai برنامه»، «ai امروز چه کلاسی داریم؟» و ...
    if kind and session is not None:
        err = await post_schedule(bot, session, m.chat.id, kind)
        if err:
            note = await m.answer(err)
            asyncio.create_task(_delete_later(bot, m.chat.id, note.message_id, 15))
        return True
    if hafez.is_fal_request(question):  # «ai فال»
        err = await send_fal(bot, m.chat.id, u)
        if err:
            note = await m.answer(err)
            asyncio.create_task(_delete_later(bot, m.chat.id, note.message_id, 20))
        return True

    if _cool(("ask", m.chat.id, u.id), 15):
        await m.answer("⏳ یک‌کم صبر کن؛ هر ۱۵ ثانیه یک سؤال می‌شود.")
        return True
    day = (u.id, time.strftime("%Y-%m-%d"))
    if len(_ai_daily) > 5000:
        _ai_daily.clear()
    if _ai_daily.get(day, 0) >= DAILY_AI_LIMIT:
        await m.answer(f"📵 سقف امروزت ({DAILY_AI_LIMIT} سؤال) پر شده؛ فردا دوباره بپرس.")
        return True
    _ai_daily[day] = _ai_daily.get(day, 0) + 1

    with suppress(TelegramAPIError):
        await bot.send_chat_action(m.chat.id, "typing")
    ans = await ai.ask(question)
    if ans is None:
        await m.answer("🤖 بخش هوش مصنوعی هنوز فعال نشده است. (ادمین باید کلید API را تنظیم کند.)")
    elif ans == "ERR":
        await m.answer("😵 الان نتوانستم جواب بدهم؛ چند لحظهٔ دیگر دوباره امتحان کن.")
    else:
        await m.answer(f"🤖 <b>پاسخ هوش مصنوعی</b>\n{LINE}\n"
                       f"❓ {mention(u.id, u.full_name)}: {esc(question)[:300]}\n\n{esc(ans)[:3300]}")
    return True


# ---------- نتیجهٔ تست‌های سرگرمی (کاملاً تصادفی) ----------
def _iq_text(who: str, fixed: int | None = None) -> str:
    iq = fixed if fixed is not None else int(min(165, max(70, random.gauss(112, 18))))
    if iq >= 140:
        c = "نابغه‌ای! 🤯 اینشتین هم یه نگاه بهت می‌ندازه."
    elif iq >= 120:
        c = "خیلی باهوشی 😎 استاد باید حواسش بهت باشه."
    elif iq >= 100:
        c = "هوش سالم و پایدار 👌 با کمی تلاش بیشتر می‌درخشی."
    else:
        c = "الان فقط خواب‌آلودی 😴 یه قهوه بخور و دوباره بیا!"
    return (f"🧠 <b>تست IQ</b>\n{LINE}\n👤 {who}\n\nIQ تو: <b>{iq}</b>\n{bar(iq - 60, 110)}\n\n{c}")


def _percent_text(who: str, title: str, emoji: str, comments: list, fixed: int | None = None) -> str:
    p = fixed if fixed is not None else random.randint(0, 100)
    c = comments[min(len(comments) - 1, p * len(comments) // 101)]
    return (f"{emoji} <b>{title}</b>\n{LINE}\n👤 {who}\n\nنتیجه: <b>{p}٪</b>\n{bar(p, 100)}\n\n{c}")


COIN_SIDE = {"h": "شیر 🦁", "t": "خط ✍️"}


GAY_C = ["یخ‌ترین آدم گروهی داداش 🧊 اصلاً از این خبرا نیست!",
         "یه ذره‌ست، اونم تقصیر الگوریتم تلگرامه 😂",
         "گاهی یه چشمک میزنی ولی انکار می‌کنی 😏",
         "نصف‌نصفیم داداش، یه پا اینور یه پا اونور ⚖️",
         "پرچم رنگین‌کمون داره از جیبت میزنه بیرون 🌈",
         "رسماً با رنگین‌کمون رفیق شدی، خودتم می‌دونی 😏🌈",
         "ستارهٔ همهٔ مهمونی‌های رنگین‌کمونی! بدون تو مراسم نمیشه 🌈✨",
         "صد صد! رنگین‌کمون خودش میاد ازت اجازه می‌گیره 👑🌈"]
FEM_C = ["عین سنگ محکمی داداش 🗿 هیچ ناز و ادایی در کار نیست",
         "یه کوچولو ملایمی، اونم وقتی گربه می‌بینی 🐱",
         "استایلت بد نیست، جلوی آینه زیاد وقت میذاری 😏",
         "نصف‌نصفی؛ هم عضله داری هم ریمل 💪💅",
         "کلکسیون عطر و لباساتو همه می‌شناسن 💅✨",
         "ناخونات همیشه ستـه رفیق، اعتراف کن 💅",
         "فمبوی تمام‌عیار! همه باید از تو یاد بگیرن 🎀",
         "ملکهٔ فمبوی‌های گروه! تاجتو بذار سرت 👑💖"]


async def _profile_text(session, chat_id: int, u) -> str:
    mem = await touch_member(session, chat_id, u)
    rank = 1 + (await session.scalar(select(func.count()).select_from(Member).where(
        Member.chat_id == chat_id, Member.messages > mem.messages)) or 0)
    total = await session.scalar(select(func.count()).select_from(Member).where(Member.chat_id == chat_id)) or 1
    chat = await session.get(Chat, chat_id)
    b = await session.get(Birthday, u.id)
    mx = chat.max_warns if chat else 3
    coins = (await get_wallet(session, chat_id, u.id)).coins
    return (f"👤 <b>پروفایل {mention(u.id, u.full_name)}</b>\n{LINE}\n"
            f"🎭 نقش: {ROLE_NAME.get(mem.role, mem.role)}\n"
            f"🏷 لقب: {('<b>' + esc(mem.title) + '</b>') if mem.title else 'ندارد'}\n"
            f"💬 پیام‌ها: <b>{mem.messages}</b>\n"
            f"🏅 رتبهٔ فعالیت: <b>{rank}</b> از {total}\n"
            f"🪙 سکه: <b>{coins}</b>\n"
            f"⚠️ اخطار: {mem.warns}/{mx}\n"
            f"🎂 تولد: {fmt_bd(b.year, b.month, b.day) if b else 'ثبت نشده'}\n"
            f"📅 اولین حضور: {jfmt(mem.joined_at)}\n"
            f"🕒 آخرین فعالیت: {jfmt(mem.last_seen)}")


async def _board_alert(session, chat_id: int) -> str:
    top = (await session.scalars(select(Member).where(Member.chat_id == chat_id)
                                 .order_by(Member.messages.desc()).limit(5))).all()
    medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
    lines = [f"{medals[i]} {(m.full_name or '—')[:13]} — {m.messages}" for i, m in enumerate(top)]
    return "🏆 فعال‌ترین‌های گروه\n" + "\n".join(lines)


async def _bans_text(session, chat_id: int) -> str:
    now = utcnow()
    banned = (await session.scalars(select(Member).where(
        Member.chat_id == chat_id, Member.banned.is_(True)).order_by(Member.id.desc()).limit(30))).all()
    muted = (await session.scalars(select(Member).where(
        Member.chat_id == chat_id, Member.banned.is_(False), Member.muted_until.is_not(None),
        Member.muted_until > now).order_by(Member.muted_until).limit(30))).all()
    nm = lambda m: esc((m.full_name or str(m.user_id))[:30])
    b_lines = "\n".join(f"• {nm(m)}" for m in banned) or "— کسی بن نشده است"
    m_lines = "\n".join(f"• {nm(m)} — ⏳ {fmt_left(m.muted_until - now)} مانده" for m in muted) or "— کسی سکوت نشده است"
    return (f"🚫 <b>وضعیت بن و سکوت</b>\n{LINE}\n"
            f"🚫 <b>بن‌شده‌ها</b>\n{b_lines}\n\n"
            f"🔇 <b>سکوت‌شده‌ها</b>\n{m_lines}")


async def maybe_lookup(m: Message, bot: Bot, session, admin_ids) -> bool:
    """بعد از زدن «لقب و نقش بچه‌ها»: پیام بعدیِ همان کاربر (آیدی/یوزرنیم) را می‌خواند. True یعنی مصرف شد."""
    key = (m.chat.id, m.from_user.id)
    exp = _lookup.get(key)
    if exp is None:
        return False
    text = (m.text or "").strip()
    if not text:
        return False
    _lookup.pop(key, None)
    if time.monotonic() > exp or AI_RE.match(text) or not ID_RE.match(text):
        return False
    q = text.lstrip("@")
    if q.isdigit():
        t = await get_member(session, m.chat.id, int(q))
    else:
        t = await session.scalar(select(Member).where(
            Member.chat_id == m.chat.id, func.lower(Member.username) == q.lower()))
    if not t:
        sent = await m.reply("❌ پیدا نشد؛ فقط کسانی که توی گروه فعالیت داشته‌اند ثبت شده‌اند.")
    else:
        role = "teacher" if t.user_id in admin_ids else t.role
        sent = await m.reply(
            f"🏷 <b>لقب و نقش</b>\n{LINE}\n👤 <b>{esc(t.full_name or t.user_id)}</b>\n"
            f"🎭 نقش: {ROLE_NAME.get(role, role)}\n"
            f"🏷 لقب: {('<b>' + esc(t.title) + '</b>') if t.title else 'ندارد'}")
    asyncio.create_task(_delete_later(bot, m.chat.id, sent.message_id, 120))
    return True


async def maybe_tag(m: Message, bot: Bot, session) -> bool:
    """بعد از زدن «تعویض تگ با سکه»: پیام بعدیِ همان کاربر متن تگ جدید است. True یعنی مصرف شد."""
    key = (m.chat.id, m.from_user.id)
    wait = _tagwait.get(key)
    if wait is None:
        return False
    exp, prompt_id = wait
    text = (m.text or "").strip()
    if not text:
        return False
    if time.monotonic() > exp or AI_RE.match(text):
        _tagwait.pop(key, None)
        with suppress(TelegramAPIError):
            await bot.delete_message(m.chat.id, prompt_id)
        return False
    if len(text) > extras.TAG_MAX_LEN:
        note = await m.reply(f"❌ تگ حداکثر {extras.TAG_MAX_LEN} حرف می‌تواند باشد؛ کوتاه‌تر بفرست.")
        asyncio.create_task(_delete_later(bot, m.chat.id, note.message_id, 20))
        return True
    _tagwait.pop(key, None)
    with suppress(TelegramAPIError):   # پیام درخواستِ قبلی ربات پاک می‌شود
        await bot.delete_message(m.chat.id, prompt_id)
    u = m.from_user
    wallet = await get_wallet(session, m.chat.id, u.id)
    if wallet.coins < extras.TAG_COST:
        note = await m.reply(f"🪙 سکه‌ات کافی نیست؛ برای تعویض تگ {extras.TAG_COST} سکه لازمه (موجودی: {wallet.coins}).")
        asyncio.create_task(_delete_later(bot, m.chat.id, note.message_id, 20))
        return True
    old = None
    with suppress(TelegramAPIError):
        old = await extras.current_tag(bot, m.chat.id, u.id)
    try:
        await extras.set_tag(bot, m.chat.id, u.id, text)
    except TelegramAPIError as e:
        note = await m.reply(f"❌ نتونستم تگ رو عوض کنم و سکه‌ای کم نشد.\n({esc(e.message)[:150]})\n"
                             "💡 ربات باید ادمین گروه باشه و دسترسی «مدیریت تگ‌ها» داشته باشه.")
        asyncio.create_task(_delete_later(bot, m.chat.id, note.message_id, 30))
        return True
    wallet.coins -= extras.TAG_COST
    session.add(TagSwap(chat_id=m.chat.id, user_id=u.id, old_tag=old, new_tag=text,
                        expires_at=utcnow() + timedelta(days=extras.TAG_DAYS)))
    with suppress(TelegramAPIError):
        await m.delete()
    note = await m.answer(f"🏷 {mention(u.id, u.full_name)} تگ تلگرامت به «<b>{esc(text)}</b>» تغییر کرد و "
                          f"{extras.TAG_DAYS} روز می‌مونه ✅\n🪙 {extras.TAG_COST} سکه کم شد؛ موجودی: <b>{wallet.coins}</b>")
    asyncio.create_task(_delete_later(bot, m.chat.id, note.message_id, 60))
    return True


def _cfg_confirm_markup(uid: int, gb: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn("✅ تأیید و پرداخت", AiMenu(u=uid, a=f"cby_{gb}").pack(), "success")],
        [_btn("🔙 بازگشت", AiMenu(u=uid, a="c_v2").pack()), _btn("✖️ لغو", AiMenu(u=uid, a="cb_x").pack(), "danger")]])


def _cfg_cancel_markup(uid: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[_btn("❌ لغو", AiMenu(u=uid, a="cb_x").pack(), "danger")]])


async def maybe_cfg(m: Message, bot: Bot, session) -> bool:
    """مراحل نوشتنیِ خرید کانفیگ در گروه: (حجم دلخواه) و بعد اسم کانفیگ. True یعنی پیام مصرف شد."""
    key = (m.chat.id, m.from_user.id)
    wait = _cfgwait.get(key)
    if wait is None:
        return False
    exp, prompt_id, stage, gb = wait
    text = (m.text or "").strip()
    if not text:
        return False
    if time.monotonic() > exp or AI_RE.match(text):
        _cfgwait.pop(key, None)
        with suppress(TelegramAPIError):
            await bot.delete_message(m.chat.id, prompt_id)
        return False
    u = m.from_user

    async def _warn(msg: str) -> bool:
        note = await m.reply(msg)
        asyncio.create_task(_delete_later(bot, m.chat.id, note.message_id, 20))
        return True

    if stage == "gb":  # حجم دلخواه
        gb = shop.parse_gb(text)
        if gb is None or gb < shop.MIN_GB:
            return await _warn(f"❌ فقط یک عدد بفرست؛ حداقل {shop.fa(shop.MIN_GB)} گیگ.")
        balance = (await get_wallet(session, m.chat.id, u.id)).coins
        if balance < shop.price(gb):
            _cfgwait.pop(key, None)
            with suppress(TelegramAPIError):
                await bot.delete_message(m.chat.id, prompt_id)
            return await _warn(shop.low_coins_text(gb, balance))
        with suppress(TelegramAPIError):   # پیام درخواستِ قبلی و عددِ کاربر پاک می‌شود
            await bot.delete_message(m.chat.id, prompt_id)
            await m.delete()
        sent = await m.answer(f"{mention(u.id, u.full_name)}\n" + shop.name_prompt(gb), reply_markup=_cfg_cancel_markup(u.id))
        _cfgwait[key] = (time.monotonic() + TAG_WAIT, sent.message_id, "name", gb)
        asyncio.create_task(_delete_later(bot, m.chat.id, sent.message_id, TAG_WAIT))
        return True

    name = shop.clean_name(text)  # اسم کانفیگ
    if name is None:
        return await _warn(f"❌ اسم حداکثر {shop.fa(shop.NAME_MAX)} حرف می‌تواند باشد؛ کوتاه‌تر بفرست.")
    _cfgwait.pop(key, None)
    with suppress(TelegramAPIError):
        await bot.delete_message(m.chat.id, prompt_id)
    balance = (await get_wallet(session, m.chat.id, u.id)).coins
    if balance < shop.price(gb):
        return await _warn(shop.low_coins_text(gb, balance))
    with suppress(TelegramAPIError):
        await m.delete()
    _cfgpend[key] = (gb, name, time.monotonic() + 300)
    sent = await m.answer(shop.confirm_text(gb, balance, name), reply_markup=_cfg_confirm_markup(u.id, gb))
    asyncio.create_task(_delete_later(bot, m.chat.id, sent.message_id, 300))
    return True


async def _drop_menu(cb: CallbackQuery) -> None:
    """بعد از انتخاب یکی از قابلیت‌ها، پیام منو پاک می‌شود."""
    with suppress(TelegramAPIError):
        await cb.message.delete()


@router.callback_query(AiMenu.filter())
async def on_menu(cb: CallbackQuery, callback_data: AiMenu, bot: Bot, session, settings):
    d, u = callback_data, cb.from_user
    if cb.message is None or isinstance(cb.message, InaccessibleMessage):  # پیام خیلی قدیمی/غیرقابل‌دسترس
        return await cb.answer("⌛ این منو منقضی شده؛ دوباره ai بنویس.", show_alert=True)
    chat_id = cb.message.chat.id

    if d.a == "nop":  # عنوان بخش‌ها در لیست بازی‌ها؛ فقط برای نمایش است
        return await cb.answer()
    if d.a.startswith("fx") and d.a[2:].isdigit():  # بازی ایرانی از API-Football
        g = await apifootball.get(int(d.a[2:]))
        return await cb.answer(apifootball.popup_text(g) if g else "⚠️ الان نتیجه رو نتونستم بگیرم؛ کمی بعد دوباره بزن.",
                               show_alert=True)
    if d.a.startswith("fi"):  # بازی ایرانیِ دستی
        g = await session.get(IranMatch, int(d.a[2:])) if d.a[2:].isdigit() else None
        return await cb.answer(iran.popup(g) if g else "این بازی دیگه وجود نداره.", show_alert=True)
    if d.a.startswith("fm"):  # نتیجهٔ بازی فوتبال: برای همهٔ اعضا آزاد است
        if not d.a[2:].isdigit():
            return await cb.answer()
        m = await (apifootball.foreign_match if apifootball.enabled() else football.match)(int(d.a[2:]))
        return await cb.answer(football.popup_text(m) if m else "⚠️ الان نتیجه رو نتونستم بگیرم؛ کمی بعد دوباره بزن.",
                               show_alert=True)
    if d.a not in ("close", "coin_h", "coin_t") and u.id != d.u:  # منو فقط برای کسی که صدا زده
        return await cb.answer("🙅‍♂️ این منو مال یکی دیگه‌ست! برای استفاده از ai خودت بنویس ai تا منوی خودت بیاد 😉🤖",
                               show_alert=True)
    if d.a == "close":  # بستن منو فقط برای کسی که آن را باز کرده
        if u.id != d.u:
            return await cb.answer("🔒 فقط کسی که منو را باز کرده می‌تواند آن را ببندد.", show_alert=True)
        with suppress(TelegramAPIError):
            await cb.message.delete()
        return await cb.answer()
    if d.a == "tag_x":  # لغو تعویض تگ (فقط برای صاحب درخواست؛ سکه‌ای کم نشده)
        _tagwait.pop((chat_id, u.id), None)
        with suppress(TelegramAPIError):
            await cb.message.delete()
        return await cb.answer("❌ تعویض تگ لغو شد.")
    if d.a == "cb_x":  # لغو خرید کانفیگ (قبل از پرداخت؛ سکه‌ای کم نشده)
        _cfgwait.pop((chat_id, u.id), None)
        _cfgpend.pop((chat_id, u.id), None)
        with suppress(TelegramAPIError):
            await cb.message.delete()
        return await cb.answer("❌ خرید کانفیگ لغو شد.")
    if is_sleeping(await session.get(Chat, chat_id)):  # ربات خوابیده
        return await cb.answer("😴 ربات خوابیده؛ فردا صبح بیدار می‌شه.", show_alert=True)
    if d.a == "home" or d.a in VIEWS:  # جابه‌جایی بین دسته‌ها (همان پیام ویرایش می‌شود)
        view = "home" if d.a == "home" else VIEWS[d.a]
        with suppress(TelegramAPIError):
            await cb.message.edit_text(_view_text(view), reply_markup=menu_markup(d.u, view))
        _arm(bot, chat_id, cb.message.message_id)
        return await cb.answer()
    if d.a == "ord":  # سفارش‌های من (خلاصه به‌صورت پاپ‌آپ؛ جزئیات کامل در چت خصوصی ربات)
        _arm(bot, chat_id, cb.message.message_id)
        return await cb.answer(await shop.orders_brief(session, u.id), show_alert=True)
    if d.a == "cb_c":  # حجم دلخواه کانفیگ: عدد گیگ را در پیام بعدی می‌خواهد
        sent = await bot.send_message(
            chat_id, f"⚙️ {mention(u.id, u.full_name)} حجم دلخواه کانفیگ را به گیگ بفرست (فقط عدد، حداقل {shop.fa(shop.MIN_GB)}) 👇\n"
                     f"💰 هر ۱ گیگ {shop.fa(shop.PRICE_PER_GB)} سکه",
            reply_markup=_cfg_cancel_markup(u.id))
        _cfgwait[(chat_id, u.id)] = (time.monotonic() + TAG_WAIT, sent.message_id, "gb", 0)
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, TAG_WAIT))
        await cb.answer()
        return await _drop_menu(cb)
    if d.a.startswith("cb_") and d.a[3:].isdigit():  # انتخاب حجم آماده -> گرفتن اسم کانفیگ
        gb = int(d.a[3:])
        if not shop.valid_gb(gb):
            return await cb.answer()
        balance = (await get_wallet(session, chat_id, u.id)).coins
        if balance < shop.price(gb):
            return await cb.answer(shop.low_coins_text(gb, balance), show_alert=True)
        sent = await bot.send_message(chat_id, f"{mention(u.id, u.full_name)}\n" + shop.name_prompt(gb),
                                      reply_markup=_cfg_cancel_markup(u.id))
        _cfgwait[(chat_id, u.id)] = (time.monotonic() + TAG_WAIT, sent.message_id, "name", gb)
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, TAG_WAIT))
        await cb.answer()
        return await _drop_menu(cb)
    if d.a.startswith("cby_") and d.a[4:].isdigit():  # تأیید پرداخت: سکه کم می‌شود و سفارش برای ادمین می‌رود
        gb = int(d.a[4:])
        pend = _cfgpend.get((chat_id, u.id))
        if not shop.valid_gb(gb) or not pend or pend[0] != gb or time.monotonic() > pend[2]:
            _cfgpend.pop((chat_id, u.id), None)
            with suppress(TelegramAPIError):
                await cb.message.delete()
            return await cb.answer("⌛ مهلت این خرید تمام شد؛ دوباره از منوی ai شروع کن.", show_alert=True)
        if _cool(("buy", chat_id, u.id), 10):  # جلوگیری از دوبار پرداخت با دوبار زدن
            return await cb.answer("⏳ چند ثانیه صبر کن!", show_alert=True)
        chat = await session.get(Chat, chat_id)
        order, err = await shop.purchase(bot, session, chat_id, chat.title if chat else "", u, gb,
                                         settings.admin_ids, name=pend[1])
        if err:
            return await cb.answer(err, show_alert=True)
        _cfgpend.pop((chat_id, u.id), None)
        me = await bot.me()
        balance = await session.scalar(select(Wallet.coins).where(Wallet.chat_id == chat_id, Wallet.user_id == u.id)) or 0
        text = (f"✅ {mention(u.id, u.full_name)} پرداخت انجام شد!\n{LINE}\n"
                + shop.card(f"🏷 اسم کانفیگ: <b>{esc(order.name)}</b>", f"📦 {shop.fa(gb)} گیگ v2ray",
                            f"🪙 {shop.fa(order.coins)} سکه کم شد · موجودی: <b>{shop.fa(balance)}</b>",
                            f"📍 وضعیت: <b>{shop.status_label(order)}</b>")
                + ("\n📩 پیام سفارش داخل ربات برات ارسال شد." if order.user_notified
                   else "\n📩 برای ادامه وارد ربات شو و استارت بزن؛ پیام سفارشت همان‌جا میاد 👇"))
        with suppress(TelegramAPIError):
            await cb.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="📩 رفتن به ربات", url=f"https://t.me/{me.username}?start=order_{order.id}")]]))
        asyncio.create_task(_delete_later(bot, chat_id, cb.message.message_id, 180))
        return await cb.answer("✅ پرداخت انجام شد.")
    if d.a in ("coin_h", "coin_t"):  # جواب حدس شیر یا خط؛ فقط برای کسی که سکه را انداخته
        if u.id != d.u:
            return await cb.answer("🪙 این سکه برای کسی است که انداخته؛ خودت از منوی بازی‌ها بنداز 😉", show_alert=True)
        guess, flip = d.a[-1], random.choice("ht")
        win = guess == flip
        text = (f"🪙 <b>سکه</b>\n{LINE}\n👤 {mention(u.id, u.full_name)}\n\n"
                f"حدس تو: <b>{COIN_SIDE[guess]}</b>\nنتیجه: <b>{COIN_SIDE[flip]}</b>\n\n"
                + ("✅ آفرین، درست حدس زدی! 🎉" if win else "❌ این بار نشد؛ دوباره امتحان کن 😅"))
        with suppress(TelegramAPIError):
            await cb.message.edit_text(text)
        return await cb.answer("✅ درست بود!" if win else "❌ اشتباه بود!")
    if d.a in ("fbf", "fbi"):  # لیست بازی‌های امروز: خارجی (football-data) یا ایرانی (API-Football + دستی)
        mk = lambda t, a: [InlineKeyboardButton(text=t, callback_data=AiMenu(u=0, a=a).pack())]
        if d.a == "fbi":
            irn = await iran.today_iran(session)
            if not (apifootball.enabled() or irn):
                return await cb.answer("🇮🇷 کلید سرویس بازی‌های ایران تنظیم نشده و بازی دستی هم ثبت نشده.", show_alert=True)
            apf = await apifootball.today() if apifootball.enabled() else []
            if not (irn or apf):
                return await cb.answer("⚠️ الان به سرویس فوتبال ایران وصل نشدم؛ کمی بعد دوباره امتحان کن." if apf is None
                                       else "🇮🇷 امروز بازی ایرانی نداریم.", show_alert=True)
            items = [(iran._kind(g), iran.label(g), f"fi{g.id}") for g in irn]
            items += [(apifootball._kind(g["status"]), apifootball.button_label(g), f"fx{g['id']}") for g in (apf or [])[:20]]
            rows = []   # همان ترتیب فوتبال خارجی: زنده‌ها، تمام‌شده‌ها، بازی‌های امروز
            for head, ok in ((fa.RLM + "🔴 ━━ زنده‌ها ━━ 🔴", lambda k: k in ("live", "ht")),
                             (fa.RLM + "✅ ━━ بازی‌های تموم‌شدهٔ امروز ━━ ✅", lambda k: k == "ft"),
                             (fa.RLM + "📅 ━━ بازی‌های امروز ━━ 📅", lambda k: k not in ("live", "ht", "ft"))):
                part = [mk(t, a) for k, t, a in items if ok(k)]
                if part:
                    rows += [mk(head, "nop")] + part
            head = "🇮🇷 <b>فوتبال ایران · بازی‌های امروز</b>"
        else:
            use_apf = apifootball.enabled()   # اگر کلید API-Football هست از همان (سریع‌تر)؛ وگرنه football-data
            if not (use_apf or football.enabled()):
                return await cb.answer("🌍 کلید سرویس فوتبال خارجی تنظیم نشده.", show_alert=True)
            games = await (apifootball.foreign_today if use_apf else football.today_matches)()
            tom = await (apifootball.foreign_tomorrow if use_apf else football.tomorrow_matches)()
            if not (games or tom):
                return await cb.answer("⚠️ الان به سرویس فوتبال وصل نشدم؛ کمی بعد دوباره امتحان کن." if games is None
                                       else "🌍 امروز و فردا بازی‌ای توی لیگ‌های پشتیبانی‌شده نیست.", show_alert=True)
            rows = []
            for head, items in football.sections(games or [], tom or []):
                rows.append(mk(head, "nop"))
                rows += [[_btn(football.button_label(g, pop), AiMenu(u=0, a=f"fm{g['id']}").pack(),
                               "success" if pop else None)] for g, pop in items]   # بازی محبوب: دکمهٔ سبز
            head = "🌍 <b>فوتبال خارجی</b>"
        rows.append([_btn("🔙 بازگشت", AiMenu(u=d.u, a="c_fb").pack()),
                     _btn("✖️ بستن منو", AiMenu(u=d.u, a="close").pack(), "danger")])
        with suppress(TelegramAPIError):
            await cb.message.edit_text(f"{head}\n{LINE}\nروی هر بازی بزن تا نتیجهٔ همان لحظه رو ببینی 👇",
                                       reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        _arm(bot, chat_id, cb.message.message_id)
        return await cb.answer()
    if d.a == "board":  # لیدربورد به‌صورت پاپ‌آپ؛ منو بعد از انتخاب پاک می‌شود
        _arm(bot, chat_id, cb.message.message_id)
        return await cb.answer(await _board_alert(session, chat_id), show_alert=True)
    if d.a == "coins":  # نفرات برتر سکه (پاپ‌آپ)
        _arm(bot, chat_id, cb.message.message_id)
        return await cb.answer(await ttt.coins_alert(session, chat_id, u), show_alert=True)
    if d.a == "daily":  # سکهٔ روزانه: هر کاربر روزی یک بار (روز به وقت تهران)
        _arm(bot, chat_id, cb.message.message_id)
        await get_wallet(session, chat_id, u.id)
        today = datetime.now(TZ).date().isoformat()
        res = await session.execute(update(Wallet).where(
            Wallet.chat_id == chat_id, Wallet.user_id == u.id,
            (Wallet.last_daily.is_(None)) | (Wallet.last_daily != today)
        ).values(last_daily=today, coins=Wallet.coins + extras.DAILY_REWARD))
        if not res.rowcount:
            return await cb.answer("🎁 سکهٔ امروزت رو قبلاً گرفتی؛ فردا دوباره بیا!", show_alert=True)
        coins = await session.scalar(select(Wallet.coins).where(Wallet.chat_id == chat_id, Wallet.user_id == u.id))
        return await cb.answer(f"🎁 {extras.DAILY_REWARD} سکه جایزهٔ روزانه گرفتی!\n🪙 موجودی: {coins}", show_alert=True)

    if d.a in ("rules", "bans", "help"):  # نمایش برای همهٔ گروه؛ محدودیت زمانی برای جلوگیری از شلوغی
        if _cool((d.a, chat_id), 20):
            return await cb.answer("⏳ چند ثانیه صبر کن!", show_alert=True)
        if d.a == "help":
            text = AI_GUIDE
        elif d.a == "rules":
            chat = await session.get(Chat, chat_id)
            text = rules_text(chat) if chat else "📜 قوانینی ثبت نشده است."
        else:
            text = await _bans_text(session, chat_id)
        sent = await bot.send_message(chat_id, text)
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 120))
        await cb.answer()
        return await _drop_menu(cb)

    if _cool(("menu", chat_id, u.id), 8):
        return await cb.answer("⏳ چند ثانیه صبر کن!", show_alert=True)
    if d.a in SCHED_KIND:  # برنامهٔ کلاسی
        err = await post_schedule(bot, session, chat_id, SCHED_KIND[d.a])
        if err:
            return await cb.answer(err, show_alert=True)
        await cb.answer()
        return await _drop_menu(cb)
    if d.a == "fal":  # فال حافظ
        err = await send_fal(bot, chat_id, u)
        if err:
            return await cb.answer(err, show_alert=True)
        await cb.answer()
        return await _drop_menu(cb)
    if d.a.startswith("ft") and d.a[2:].isdigit():  # تفسیر فال با هوش مصنوعی (فقط برای صاحب فال)
        g = hafez.get(int(d.a[2:]))
        if g is None:
            return await cb.answer("غزل پیدا نشد.", show_alert=True)
        if _cool(("faltaf", chat_id, cb.message.message_id), 60):
            return await cb.answer("⏳ تفسیر در حال آماده شدن است.", show_alert=True)
        day = (u.id, time.strftime("%Y-%m-%d"))
        if _ai_daily.get(day, 0) >= DAILY_AI_LIMIT:
            return await cb.answer(f"📵 سقف امروزت ({DAILY_AI_LIMIT} سؤال) پر شده؛ فردا دوباره بیا.", show_alert=True)
        _ai_daily[day] = _ai_daily.get(day, 0) + 1
        await cb.answer("✨ دارم تفسیر می‌کنم...")
        ans = await ai.ask(hafez.verses_plain(g), system=hafez.FAL_SYSTEM, max_tokens=450)
        if not ans or ans == "ERR":
            note = await bot.send_message(chat_id, "😵 الان نتوانستم تفسیر کنم؛ چند لحظهٔ دیگر دوباره بزن.")
            asyncio.create_task(_delete_later(bot, chat_id, note.message_id, 20))
            return
        with suppress(TelegramAPIError):
            await cb.message.edit_text(f"{cb.message.html_text}\n\n🧿 <b>تفسیر</b>\n{esc(ans)[:1500]}", reply_markup=None)
        return
    if d.a == "roles":  # آیدی کاربر را می‌خواهد و بعد لقب و نقشش را می‌گوید
        _lookup[(chat_id, u.id)] = time.monotonic() + 120
        sent = await bot.send_message(
            chat_id, f"🔎 {mention(u.id, u.full_name)} آیدی عددی یا @یوزرنیم کسی که می‌خوای لقب و نقشش رو ببینی بفرست 👇")
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 120))
        await cb.answer()
        return await _drop_menu(cb)
    if d.a in ("px_h", "px_i", "px_s"):  # پروکسی اپراتور انتخابی؛ پروکسی‌ها از پنل ادمین بارگذاری می‌شوند
        op = d.a[3:]
        rows = (await session.scalars(select(Proxy).where(Proxy.chat_id == chat_id, Proxy.operator == op))).all()
        if not rows:
            return await cb.answer(f"🛡 هنوز پروکسی {extras.PROXY_OPS[op]} ثبت نشده؛ به ادمین بگو از پنل اضافه کنه.",
                                   show_alert=True)
        pick = random.sample(list(rows), min(extras.PROXY_SHOWN, len(rows)))
        lines = "\n".join(f'{i}. <a href="{esc(p.link)}">🔗 پروکسی {i} — بزن تا وصل بشه</a>'
                          for i, p in enumerate(pick, 1))
        sent = await bot.send_message(
            chat_id, f"{extras.PROXY_ICON[op]} <b>پروکسی {extras.PROXY_OPS[op]}</b>\n{LINE}\n"
                     f"👤 {mention(u.id, u.full_name)}\n\n{lines}\n\n"
                     "اگه یکی وصل نشد، بعدی رو امتحان کن 😉",
            link_preview_options=LinkPreviewOptions(is_disabled=True))
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 180))
        await cb.answer()
        return await _drop_menu(cb)
    if d.a == "tag":  # تعویض تگ تلگرام با سکه
        wallet = await get_wallet(session, chat_id, u.id)
        active = await session.scalar(select(TagSwap).where(
            TagSwap.chat_id == chat_id, TagSwap.user_id == u.id, TagSwap.done.is_(False)))
        if active:
            return await cb.answer(f"🏷 تگ قبلیت هنوز فعاله؛ {fmt_left(active.expires_at - utcnow())} دیگه برمی‌گرده.",
                                   show_alert=True)
        if wallet.coins < extras.TAG_COST:
            return await cb.answer(f"🪙 سکه‌ات کافی نیست؛ تعویض تگ {extras.TAG_COST} سکه لازم داره (موجودی: {wallet.coins}).",
                                   show_alert=True)
        sent = await bot.send_message(
            chat_id, f"🏷 {mention(u.id, u.full_name)} متن تگ جدیدت رو بفرست (حداکثر {extras.TAG_MAX_LEN} حرف) 👇\n"
                     f"🪙 {extras.TAG_COST} سکه کم می‌شه و تگ {extras.TAG_DAYS} روز می‌مونه؛ بعدش تگ قبلیت برمی‌گرده.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                _btn("❌ لغو", AiMenu(u=u.id, a="tag_x").pack(), "danger")]]))
        _tagwait[(chat_id, u.id)] = (time.monotonic() + TAG_WAIT, sent.message_id)
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, TAG_WAIT))
        await cb.answer()
        return await _drop_menu(cb)
    if d.a == "ttt_u":  # چالش بازی دوز با کاربر؛ خود بازی داخل چت خصوصی ربات انجام می‌شود
        if await ttt.challenge(bot, session, cb):
            await _drop_menu(cb)
        return
    if d.a.startswith("tb_"):  # بازی دوز با ربات در سطح انتخابی
        level = {"e": "easy", "n": "normal", "h": "hard", "i": "iran"}.get(d.a[3:])
        if level and await ttt.challenge_bot(bot, session, cb, level):
            await _drop_menu(cb)
        return
    if d.a.startswith("w_") and d.a[2:].isdigit():  # هواشناسی و آلودگی هوای یک شهر
        await cb.answer("⏳ در حال گرفتن هواشناسی...")
        text = await weather.city_text(int(d.a[2:]))
        sent = await bot.send_message(chat_id, f"👤 {mention(u.id, u.full_name)}\n\n{text}",
                                      link_preview_options=LinkPreviewOptions(is_disabled=True))
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 180))   # مثل قیمت‌ها بعد از ۳ دقیقه پاک می‌شود
        return await _drop_menu(cb)
    if d.a.startswith("ph_") and d.a[3:].isdigit():  # اوقات شرعی یک شهر
        await cb.answer("⏳ در حال گرفتن اوقات شرعی...")
        text = await prayer.city_text(int(d.a[3:]))
        sent = await bot.send_message(chat_id, f"👤 {mention(u.id, u.full_name)}\n\n{text}",
                                      link_preview_options=LinkPreviewOptions(is_disabled=True))
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 180))   # بعد از ۳ دقیقه پاک می‌شود
        return await _drop_menu(cb)
    if d.a in ("pr_g", "pr_d", "pr_f"):  # قیمت لحظه‌ای طلا / دلار / ارزهای دیجیتال
        await cb.answer("⏳ در حال گرفتن قیمت...")
        text = await {"pr_g": prices.gold_text, "pr_d": prices.dollar_text, "pr_f": prices.crypto_text}[d.a]()
        sent = await bot.send_message(chat_id, f"👤 {mention(u.id, u.full_name)}\n\n{text}",
                                      link_preview_options=LinkPreviewOptions(is_disabled=True))
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 180))   # پیام قیمت بعد از ۳ دقیقه پاک می‌شود
        return await _drop_menu(cb)
    who = mention(u.id, u.full_name)
    if d.a == "coin":  # از کاربر می‌پرسد شیر یا خط
        sent = await bot.send_message(
            chat_id, f"🪙 {who} سکه انداخته شد! حدس بزن شیر میاد یا خط؟ 👇",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=COIN_SIDE["h"], callback_data=AiMenu(u=u.id, a="coin_h").pack()),
                InlineKeyboardButton(text=COIN_SIDE["t"], callback_data=AiMenu(u=u.id, a="coin_t").pack())]]))
        asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 300))
        await cb.answer()
        return await _drop_menu(cb)
    owner = u.id in settings.fixed_ids  # نتیجهٔ ثابت فقط برای آیدی‌های FIXED_IDS
    if d.a == "iq":
        text = _iq_text(who, 0 if owner else None)
    elif d.a == "gay":
        text = _percent_text(who, "تست گی بودن", "🌈", GAY_C, 101 if owner else None)
    elif d.a == "fem":
        text = _percent_text(who, "تست فمبوی بودن", "💅", FEM_C, 101 if owner else None)
    elif d.a == "me":
        text = await _profile_text(session, chat_id, u)
    else:
        return await cb.answer()
    sent = await bot.send_message(chat_id, text)
    # پروفایل بعد از ۲ دقیقه و تست‌ها بعد از ۵ دقیقه پاک می‌شوند
    asyncio.create_task(_delete_later(bot, chat_id, sent.message_id, 120 if d.a == "me" else 300))
    await cb.answer()
    await _drop_menu(cb)
