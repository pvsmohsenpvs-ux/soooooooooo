from datetime import timedelta

from aiogram import BaseMiddleware, Bot, F, Router
from contextlib import suppress

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (BotCommand, BotCommandScopeChat, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message,
                           ReplyKeyboardMarkup)
from sqlalchemy import delete, func, select

from app import moderation, shop
from app import schedule as sched
from app.coins import ENTRY_FEE, PRIZE, START_COINS, Wallet, get_wallet, reset_coins, top_members
from app.callbacks import CapOk, Menu
from app.config import Settings
from app.handlers import group as group_mod
from app.features import (AI_GUIDE, SLEEP_TEXT, WAKE_TEXT, is_sleeping, next_wake, DEFAULT_RULES, announce_text, assignment_text, FLOOD_LIMIT, FLOOD_WINDOW, bd_markup, countdown_text, days_until_birthday,
                          fmt_bd, jtoday, parse_birthday, rules_text)
from app.extras import PROXY_ICON, PROXY_OPS, Proxy, parse_proxies, proxy_label
from app.models import Assignment, AuditLog, Birthday, Chat, ClassSlot, Countdown, Member
from app.services import (STAFF_ROLES, audit, can_admin, can_manage, get_member, group_link, role_of,
                          staff_chats)
from app.utils import LINE, bar, esc, fmt_left, fmt_minutes, jfmt, jparse, mention, utcnow

# ظاهر پنل (فقط در همین فایل؛ جای دیگری تأثیری ندارد)
LINE = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄"   # خط جداکنندهٔ نازک
THIN = ""                # فاصلهٔ خالی بین بخش‌ها
P, G, R = "primary", "success", "danger"   # رنگ دکمه‌ها: آبی / سبز / قرمز

PAGE = 8
ROLE_ICON = {"teacher": "🎓", "assistant": "🧑‍🏫", "student": "👤"}
ROLE_NAME = {"teacher": "استاد", "assistant": "دستیار", "student": "دانشجو"}
PANEL_BTN = "🎛 پنل مدیریت"
MYBD_BTN = "🎂 تولد من"
RULES_BTN = "📜 قوانین"
HELP_BTN = "📖 راهنما"
COINS_BTN = "🪙 سکه‌های من"
ADD_BTN = "➕ افزودن ربات به گروه"
STAFF_COMMANDS = [BotCommand(command="start", description="منوی اصلی و پنل مدیریت")]

router = Router()
router.message.filter(F.chat.type == "private")


class Form(StatesGroup):
    announce = State()
    a_title = State()
    a_due = State()
    c_title = State()
    c_due = State()
    find = State()
    unban_id = State()
    bd_self = State()
    bd_admin = State()
    rules = State()
    title = State()
    reason = State()
    s_add = State()
    px_add = State()


# ---------- ابزارهای UI ----------
def btn(text: str, st=None, **kw) -> InlineKeyboardButton:
    """st: رنگ دکمه (P آبی، G سبز، R قرمز؛ بدون مقدار = پیش‌فرض تلگرام)"""
    return InlineKeyboardButton(text=text, callback_data=Menu(**kw).pack(), style=st)


def head(icon: str, title: str) -> str:
    """تیتر پیام"""
    return f"<b>{icon} {title}</b>"


def card(*lines: str) -> str:
    """کادر نقل‌قول برای گروه‌بندی اطلاعات"""
    return "<blockquote>" + "\n".join(lines) + "</blockquote>"


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


async def show(cb: CallbackQuery, text: str, markup=None) -> None:
    try:
        await cb.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise


async def count(s, model, *conds) -> int:
    return await s.scalar(select(func.count()).select_from(model).where(*conds)) or 0


def pager(a: str, c: int, page: int, pages: int):
    nav = []
    if page > 0:
        nav.append(btn("قبلی", a=a, c=c, p=page - 1))
    nav.append(btn(f"{page + 1} / {pages}", a="noop"))
    if page < pages - 1:
        nav.append(btn("بعدی", a=a, c=c, p=page + 1))
    return nav


# ---------- گارد دسترسی ----------
# کارهای شخصی خود کاربر (تولد و قوانین) جزو پنل مدیریت نیستند و قفل نمی‌شوند
SELF_ACTIONS = {"noop", "rl", "mybd", "bd_edit", "bd_del"}


class PanelGuard(BaseMiddleware):
    async def __call__(self, handler, event: CallbackQuery, data):
        cd = event.data or ""
        if cd.startswith("m:"):
            m = Menu.unpack(cd)
            # تا ادمین سفارش کانفیگ را «تأیید خواندن» نکرده، پنل مدیریت کار نمی‌کند
            if m.a not in SELF_ACTIONS and await shop.blocked(data["session"], event.from_user.id, data["settings"].admin_ids):
                await event.answer(shop.BLOCK_ALERT, show_alert=True)
                return await shop.resend_pending(data["bot"], data["session"], event.from_user.id)
            if m.c and not await can_manage(data["session"], m.c, event.from_user.id, data["settings"].admin_ids):
                return await event.answer("⛔ دسترسی ندارید.", show_alert=True)
        return await handler(event, data)


router.callback_query.middleware(PanelGuard())


class PanelMsgGuard(BaseMiddleware):
    """وسط کار در پنل (مثلاً نوشتن اطلاعیه) هم اگر سفارش تأییدنشده باشد، ادامه ندهد."""
    async def __call__(self, handler, event: Message, data):
        state = data.get("state")
        raw = (await state.get_state() if state else None) or ""
        if (raw.startswith("Form:") and raw != "Form:bd_self" and event.from_user
                and await shop.blocked(data["session"], event.from_user.id, data["settings"].admin_ids)):
            await event.answer(shop.BLOCK_TEXT)
            return await shop.resend_pending(data["bot"], data["session"], event.from_user.id)
        return await handler(event, data)


router.message.middleware(PanelMsgGuard())


# ---------- منوی اصلی ----------
def add_group_button(username: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(
        text="➕ افزودن ربات به گروه", style=G,
        url=f"https://t.me/{username}?startgroup=true&admin=delete_messages+restrict_members+pin_messages+invite_users")


def main_keyboard(is_staff: bool) -> ReplyKeyboardMarkup:
    """دکمه‌های همیشگی زیر کادر نوشتن پیام"""
    rows = ([[KeyboardButton(text=PANEL_BTN, style=P), KeyboardButton(text=ADD_BTN, style=G)]]
            if is_staff else [[KeyboardButton(text=shop.SHOP_BTN, style=P), KeyboardButton(text=shop.ORDERS_BTN, style=G)],
                              [KeyboardButton(text=COINS_BTN), KeyboardButton(text=MYBD_BTN)],
                              [KeyboardButton(text=RULES_BTN), KeyboardButton(text=HELP_BTN)]])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True,
                               input_field_placeholder="از دکمه‌های پایین استفاده کنید")


async def root_view(s, bot: Bot, user_id: int, settings: Settings):
    chats = await staff_chats(s, user_id, settings.admin_ids)
    me = await bot.me()
    rows = [[btn(f"🏫 {c.title or c.id}"[:60], P, a="home", c=c.id)] for c in chats]
    rows.append([add_group_button(me.username)])
    if chats:
        text = (f"{head('🎛', 'مرکز مدیریت کلاس')}\n"
                "گروهی را که می‌خواهید مدیریت کنید انتخاب کنید 👇\n\n"
                + card("هر گروه پنل و تنظیمات مخصوص خودش را دارد."))
    else:
        text = (f"{head('📭', 'هنوز گروهی ثبت نشده')}\n"
                "برای شروع، این سه قدم را انجام دهید:\n\n"
                + card("۱. ربات را با دکمهٔ زیر به گروه اضافه کنید",
                       "۲. ربات را «ادمین» کنید",
                       "۳. یک پیام در گروه بفرستید تا گروه اینجا ظاهر شود"))
    return text, kb(*rows)


async def home_view(s, chat: Chat):
    cid, now = chat.id, utcnow()
    members = await count(s, Member, Member.chat_id == cid)
    open_asg = await count(s, Assignment, Assignment.chat_id == cid, Assignment.due_at > now)
    cds = await count(s, Countdown, Countdown.chat_id == cid, Countdown.done.is_(False), Countdown.due_at > now)
    banned = await count(s, Member, Member.chat_id == cid, Member.banned.is_(True))
    lines = [f"👥 اعضا: <b>{members}</b>",
             f"📝 تکالیف باز: <b>{open_asg}</b>",
             f"⏳ شمارش معکوس فعال: <b>{cds}</b>",
             f"🚫 بن‌شده‌ها: <b>{banned}</b>"]
    if is_sleeping(chat):
        lines.append(f"😴 ربات خوابیده تا: <b>{jfmt(chat.sleep_until)}</b>")
    text = (f"{head('🎛', 'مرکز مدیریت کلاس')}\n💬 {esc(chat.title)}\n\n"
            f"{card(*lines)}\n\nیک بخش را انتخاب کنید 👇")
    sleep_btn = (btn("☀️ بیدار کردن ربات", G, a="wake", c=cid) if is_sleeping(chat)
                 else btn("😴 خواباندن ربات", a="zzz", c=cid))
    return text, kb(
        [btn("📝 تکالیف و اطلاعیه", P, a="grp", c=cid, v="class"), btn("👥 اعضا و گزارش", P, a="grp", c=cid, v="mem")],
        [btn("🪙 سکه‌ها", P, a="coins", c=cid), btn("⚙️ تنظیمات", P, a="grp", c=cid, v="set")],
        [sleep_btn],
    )


def group_view(chat: Chat, key: str):
    """زیرمنوی دسته‌بندی‌شدهٔ پنل."""
    cid = chat.id
    if key == "class":
        title, rows = head("📝", "تکالیف و اطلاعیه"), [
            [btn("📝 تکالیف", P, a="asg", c=cid), btn("📢 اطلاعیه", P, a="ann", c=cid)],
            [btn("⏳ شمارش معکوس", P, a="cd", c=cid), btn("🎂 تولدها", P, a="bds", c=cid)],
            [btn("📅 برنامهٔ هفتگی", P, a="sch", c=cid)]]
    elif key == "set":
        title, rows = head("⚙️", "تنظیمات"), [
            [btn("🛡 تنظیمات گروه", P, a="set", c=cid), btn("📂 گروه‌های من", P, a="chats")],
            [btn("🛡 پروکسی‌ها", P, a="px", c=cid)]]
    else:
        title, rows = head("👥", "اعضا و گزارش"), [
            [btn("👥 اعضا", P, a="members", c=cid), btn("📊 آمار", P, a="stats", c=cid)],
            [btn("🚫 بن‌شده‌ها", R, a="bans", c=cid)]]
    rows.append([btn("🏠 منوی اصلی", a="home", c=cid)])
    return f"{title}\n💬 {esc(chat.title)}\n\nیکی از ابزارهای زیر را انتخاب کنید 👇", kb(*rows)


async def stats_view(s, chat: Chat):
    cid = chat.id
    total = await count(s, Member, Member.chat_id == cid)
    warned = await count(s, Member, Member.chat_id == cid, Member.warns > 0)
    staff = await count(s, Member, Member.chat_id == cid, Member.role.in_(STAFF_ROLES))
    bday = await count(s, Member, Member.chat_id == cid, Member.user_id.in_(select(Birthday.user_id)))
    msgs = await s.scalar(select(func.coalesce(func.sum(Member.messages), 0)).where(Member.chat_id == cid))
    since = utcnow() - timedelta(days=7)
    acts = await count(s, AuditLog, AuditLog.chat_id == cid, AuditLog.created_at >= since)
    warns7 = await count(s, AuditLog, AuditLog.chat_id == cid, AuditLog.created_at >= since, AuditLog.action == "warn")
    top = (await s.scalars(select(Member).where(Member.chat_id == cid)
                           .order_by(Member.messages.desc()).limit(5))).all()
    medals = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
    lines = [f"{medals[i]} {esc(m.full_name)} — <b>{m.messages}</b> پیام" for i, m in enumerate(top)] or ["—"]
    text = (f"{head('📊', 'آمار و گزارش')}\n💬 {esc(chat.title)}\n\n"
            f"<b>اعضا</b>\n"
            + card(f"👥 ثبت‌شده: <b>{total}</b>", f"🎓 مدیران و دستیارها: <b>{staff}</b>",
                   f"🎂 تولد ثبت‌شده: <b>{bday}</b> از {total}", f"⚠️ دارای اخطار: <b>{warned}</b>")
            + f"\n<b>فعالیت</b>\n"
            + card(f"💬 مجموع پیام‌ها: <b>{msgs}</b>")
            + f"\n<b>۷ روز اخیر</b>\n"
            + card(f"🛠 اقدام‌های مدیریتی: <b>{acts}</b>", f"📨 اخطارهای صادرشده: <b>{warns7}</b>")
            + f"\n<b>🏆 فعال‌ترین اعضا</b>\n" + card(*lines))
    return text, kb([btn("🔄 بروزرسانی", P, a="stats", c=cid)], [btn("🏠 منوی اصلی", a="home", c=cid)])


# ---------- اعضا ----------
async def members_view(s, chat: Chat, page: int):
    total = await count(s, Member, Member.chat_id == chat.id)
    pages = max(1, -(-total // PAGE))
    page = max(0, min(page, pages - 1))
    rows_db = (await s.scalars(select(Member).where(Member.chat_id == chat.id)
                               .order_by(Member.messages.desc(), Member.id)
                               .offset(page * PAGE).limit(PAGE))).all()
    rows = [[btn(f"{ROLE_ICON.get(m.role, '👤')} {(m.title or m.full_name or str(m.user_id))[:22]}  ·  💬 {m.messages}"
                 + (f"  ⚠️ {m.warns}" if m.warns else ""),
                 a="mem", c=chat.id, u=m.user_id, p=page)] for m in rows_db]
    rows += [pager("members", chat.id, page, pages),
             [btn("🔍 جستجوی عضو", P, a="find", c=chat.id)], [btn("🏠 منوی اصلی", a="home", c=chat.id)]]
    text = (f"{head('👥', 'اعضا')}\n💬 {esc(chat.title)}\n\n"
            + card(f"ثبت‌شده: <b>{total}</b> نفر", "مرتب‌شده بر اساس فعالیت")
            + "\n👆 روی هر عضو بزنید تا کارت و ابزارهای مدیریتی‌اش باز شود.")
    return text, kb(*rows)


def member_view(chat: Chat, t: Member, viewer_admin: bool, page: int, bd_text: str = "ثبت نشده"):
    uname = f"@{t.username}" if t.username else "—"
    text = (f"<b>{ROLE_ICON.get(t.role, '👤')} {esc(t.title or t.full_name)}</b>{'   🚫 بن‌شده' if t.banned else ''}\n\n"
            + card(f"👤 نام تلگرام: {esc(t.full_name)}", f"🪪 شناسه: <code>{t.user_id}</code>", f"🔗 یوزرنیم: {esc(uname)}",
                   f"🎭 نقش: {ROLE_NAME.get(t.role, t.role)}",
                   f"🏷 لقب: <b>{esc(t.title) if t.title else 'ندارد'}</b>")
            + "\n"
            + card(f"⚠️ اخطار: {bar(t.warns, chat.max_warns, chat.max_warns)} ({t.warns}/{chat.max_warns})",
                   f"🔇 سابقهٔ سکوت خودکار: <b>{t.strikes}</b>", f"💬 پیام‌ها: <b>{t.messages}</b>")
            + "\n"
            + card(f"🎂 تولد: {bd_text}", f"🕓 اولین حضور: {jfmt(t.joined_at)}",
                   f"👁 آخرین فعالیت: {jfmt(t.last_seen)}")
            + "\n🛠 اقدام مورد نظر را انتخاب کنید 👇")
    k = dict(c=chat.id, u=t.user_id, p=page)
    rows = [
        [btn("⚠️ اخطار", P, a="warn", **k), btn("🧹 پاک‌کردن اخطارها", a="clrw", **k)],
        [btn("🔇 سکوت ۱ ساعته", a="mute", v="60", **k), btn("🔇 سکوت ۱ روزه", a="mute", v="1440", **k)],
        [btn("🔊 رفع سکوت", G, a="unmute", **k)],
        [btn("🚫 بن", R, a="ban", **k), btn("♻️ رفع بن", G, a="unban", **k)],
        [btn("🎂 تولد", a="bd_m", **k), btn("🏷 لقب", a="ttl", **k)],
        [btn("🗑 حذف کاربر از لیست", R, a="mdel", **k)],
    ]
    if viewer_admin:
        rows.append([btn(f"{ROLE_ICON[r]} {ROLE_NAME[r]}" + (" ✓" if t.role == r else ""),
                         P if t.role == r else None, a="role", v=r, **k) for r in ROLE_NAME])
    rows.append([btn("🔙 فهرست اعضا", a="members", c=chat.id, p=page)])
    return text, kb(*rows)


async def member_screen(s, chat: Chat, t: Member, admin: bool, page: int):
    b = await s.get(Birthday, t.user_id)
    return member_view(chat, t, admin, page, fmt_bd(b.year, b.month, b.day) if b else "ثبت نشده")


# ---------- بن‌شده‌ها ----------
async def bans_view(s, chat: Chat, page: int):
    total = await count(s, Member, Member.chat_id == chat.id, Member.banned.is_(True))
    pages = max(1, -(-total // PAGE))
    page = max(0, min(page, pages - 1))
    rows_db = (await s.scalars(select(Member).where(Member.chat_id == chat.id, Member.banned.is_(True))
                               .order_by(Member.id.desc()).offset(page * PAGE).limit(PAGE))).all()
    rows = [[btn(f"♻️ رفع بن  ·  {(m.full_name or str(m.user_id))[:26]}", G, a="ub", c=chat.id, u=m.user_id, p=page)]
            for m in rows_db]
    rows += [pager("bans", chat.id, page, pages),
             [btn("🔍 رفع بن با آیدی", P, a="ub_id", c=chat.id)], [btn("🏠 منوی اصلی", a="home", c=chat.id)]]
    text = (f"{head('🚫', 'بن‌شده‌ها')}\n💬 {esc(chat.title)}\n\n"
            + card(f"تعداد: <b>{total}</b>")
            + "\nبا زدن روی هر نفر، بن او برداشته می‌شود و می‌تواند دوباره به گروه بپیوندد.")
    if not rows_db:
        text += "\n\n✅ فعلاً کسی از طریق ربات بن نشده است."
    return text, kb(*rows)


# ---------- تکالیف ----------
async def assignments_view(s, chat: Chat):
    rows_db = (await s.scalars(select(Assignment).where(Assignment.chat_id == chat.id, Assignment.due_at > utcnow())
                               .order_by(Assignment.due_at).limit(20))).all()
    rows = [[btn(f"📌 {a.title[:26]}  ·  ⏳ {fmt_left(a.due_at - utcnow())}", a="asgv", c=chat.id, u=a.id)] for a in rows_db]
    rows += [[btn("➕ تکلیف جدید", G, a="asg_new", c=chat.id)], [btn("🏠 منوی اصلی", a="home", c=chat.id)]]
    text = (f"{head('📝', 'تکالیف کلاس')}\n💬 {esc(chat.title)}\n\n"
            + card("🔔 یادآوری خودکار ۲۴ ساعت و ۱ ساعت مانده به مهلت، در گروه ارسال می‌شود."))
    text += ("\n🎉 تکلیف بازی وجود ندارد؛ همه‌چیز مرتب است!" if not rows_db
             else f"\n📌 تکالیف باز: <b>{len(rows_db)}</b> — برای دیدن جزئیات روی هرکدام بزنید 👇")
    return text, kb(*rows)


def assignment_view(a: Assignment):
    text = (f"{head('📝', esc(a.title))}\n\n"
            + card(f"🗓 مهلت تحویل: {jfmt(a.due_at)}", f"⏳ زمان باقی‌مانده: <b>{fmt_left(a.due_at - utcnow())}</b>")
            + "\n💡 پیام گروه فقط «زمان باقی‌مانده» را نشان می‌دهد.")
    return text, kb(
        [btn("📤 ارسال به گروه", G, a="asg_send", c=a.chat_id, u=a.id), btn("🗑 حذف", R, a="asg_del", c=a.chat_id, u=a.id)],
        [btn("🔙 فهرست تکالیف", a="asg", c=a.chat_id)])


# ---------- شمارش معکوس ----------
async def countdowns_view(s, chat: Chat):
    rows_db = (await s.scalars(select(Countdown).where(
        Countdown.chat_id == chat.id, Countdown.done.is_(False), Countdown.due_at > utcnow())
        .order_by(Countdown.due_at).limit(20))).all()
    rows = [[btn(f"⏳ {c.title[:26]}  ·  {fmt_left(c.due_at - utcnow())}", a="cdv", c=chat.id, u=c.id)] for c in rows_db]
    rows += [[btn("➕ شمارش معکوس جدید", G, a="cd_new", c=chat.id)], [btn("🏠 منوی اصلی", a="home", c=chat.id)]]
    text = (f"{head('⏳', 'شمارش معکوس')}\n💬 {esc(chat.title)}\n\n"
            + card("برای امتحان، ددلاین پروژه یا جلسهٔ مهم.",
                   "پیام داخل گروه خودکار به‌روز می‌شود و در پایان، سنجاق آن برداشته می‌شود."))
    text += ("\n📭 هنوز موردی ثبت نشده است." if not rows_db
             else f"\n🔥 رویدادهای فعال: <b>{len(rows_db)}</b> 👇")
    return text, kb(*rows)


def countdown_view(cd: Countdown):
    body, _ = countdown_text(cd)
    posted = "✅ در گروه ارسال شده و خودکار به‌روز می‌شود." if cd.message_id else "⚪️ هنوز در گروه ارسال نشده است."
    return f"{body}\n\n{card('📡 ' + posted)}", kb(
        [btn("📤 ارسال در گروه", G, a="cd_post", c=cd.chat_id, u=cd.id, v="0"),
         btn("📌 ارسال و سنجاق", P, a="cd_post", c=cd.chat_id, u=cd.id, v="1")],
        [btn("🗑 حذف رویداد", R, a="cd_del", c=cd.chat_id, u=cd.id)],
        [btn("🔙 فهرست رویدادها", a="cd", c=cd.chat_id)])


# ---------- تولدها ----------
async def birthdays_view(s, chat: Chat):
    today = jtoday()
    rows = (await s.execute(select(Birthday, Member).join(Member, Member.user_id == Birthday.user_id)
                            .where(Member.chat_id == chat.id))).all()
    total = await count(s, Member, Member.chat_id == chat.id)
    items = []
    for b, m in rows:
        d = days_until_birthday(today, b.month, b.day)
        if d is not None:
            items.append((d, b, m))
    items.sort(key=lambda x: x[0])
    lines = [f"{'🎉 امروز' if d == 0 else f'🎈 {d} روز دیگر'} — {esc(m.full_name)} ({fmt_bd(None, b.month, b.day)})"
             for d, b, m in items[:10]] or ["—"]
    text = (f"{head('🎂', 'تولدها')}\n💬 {esc(chat.title)}\n\n"
            + card(f"✅ تولد ثبت‌شده: <b>{len(rows)}</b> از {total} عضو")
            + "\n<b>نزدیک‌ترین تولدها</b>\n" + card(*lines)
            + "\n🎁 تبریک خودکار هر روز ساعت ۸ صبح (وقت تهران) ارسال و همان روز سنجاق می‌شود.")
    return text, kb([btn("✏️ تغییر تولد اعضا", P, a="bdl", c=chat.id), btn("📣 دعوت به ثبت تولد", a="bd_inv", c=chat.id)],
                    [btn("🏠 منوی اصلی", a="home", c=chat.id)])


async def bd_list_view(s, chat: Chat, page: int):
    total = await count(s, Member, Member.chat_id == chat.id)
    pages = max(1, -(-total // PAGE))
    page = max(0, min(page, pages - 1))
    rows_db = (await s.execute(select(Member, Birthday).outerjoin(Birthday, Birthday.user_id == Member.user_id)
                               .where(Member.chat_id == chat.id).order_by(Member.full_name, Member.id)
                               .offset(page * PAGE).limit(PAGE))).all()
    rows = [[btn(f"{(m.full_name or str(m.user_id))[:20]}  ·  🎂 {fmt_bd(b.year, b.month, b.day) if b else '—'}",
                 a="bd_m", c=chat.id, u=m.user_id, p=page, v="l")] for m, b in rows_db]
    rows += [pager("bdl", chat.id, page, pages), [btn("🔙 بازگشت", a="bds", c=chat.id)]]
    return (f"{head('✏️', 'تغییر تولد اعضا')}\n\n"
            "👆 روی هر نفر بزنید تا تاریخ تولدش را ثبت، تغییر یا حذف کنید."), kb(*rows)


# ---------- تنظیمات و گزارش ----------
def settings_view(chat: Chat):
    def sw(b, label, **kw):  # کلید روشن/خاموش: روشن = سبز
        return btn(f"{'✅' if b else '⬜️'} {label}", G if b else None, **kw)
    c = chat.id
    text = (f"{head('🛡', 'تنظیمات گروه')}\n💬 {esc(chat.title)}\n\n"
            "<b>ضد اسپم</b>\n"
            + card(f"بیش از <b>{FLOOD_LIMIT}</b> پیام در <b>{FLOOD_WINDOW}</b> ثانیه = اخطار")
            + "\n<b>پلکان تنبیه</b>\n"
            + card(f"سقف اخطار تا سکوت: <b>{chat.max_warns}</b>",
                   f"مدت سکوت خودکار: <b>{fmt_minutes(chat.mute_minutes)}</b>",
                   "تکرار بعد از سکوت: بن (رفع بن فقط با شما)")
            + "\n👑 فقط «استاد» می‌تواند تنظیمات را تغییر دهد.")
    return text, kb(
        [sw(chat.captcha, "کپچای عضو جدید", a="setv", c=c, v="captcha")],
        [sw(chat.block_links, "حذف لینک‌ها", a="setv", c=c, v="links"),
         sw(chat.block_forwards, "حذف فوروارد", a="setv", c=c, v="fwd")],
        [btn("➖", a="setv", c=c, v="warns-"), btn(f"سقف اخطار: {chat.max_warns}", P, a="noop"),
         btn("➕", a="setv", c=c, v="warns+")],
        [btn(f"⏱ مدت سکوت خودکار: {fmt_minutes(chat.mute_minutes)}", a="setv", c=c, v="mute")],
        [btn("📜 ویرایش قوانین", P, a="rules", c=c)],
        [btn("🏠 منوی اصلی", a="home", c=c)])


# ---------- مدیریت سکهٔ اعضا ----------
async def coins_view(s, chat: Chat, page: int):
    total = await count(s, Member, Member.chat_id == chat.id)
    pages = max(1, -(-total // PAGE))
    page = max(0, min(page, pages - 1))
    rows_db = await top_members(s, chat.id, PAGE, offset=page * PAGE)
    rows = [[btn(f"{ROLE_ICON.get(m.role, '👤')} {(m.title or m.full_name or str(m.user_id))[:22]}  ·  🪙 {c}",
                 a="coin_m", c=chat.id, u=m.user_id, p=page)] for m, c in rows_db]
    rows += [pager("coins", chat.id, page, pages),
             [btn(f"🔄 ریست سکهٔ همه به {START_COINS}", R, a="coin_all", c=chat.id)],
             [btn("🏠 منوی اصلی", a="home", c=chat.id)]]
    text = (f"{head('🪙', 'مدیریت سکه')}\n💬 {esc(chat.title)}\n\n"
            + card(f"ثبت‌شده: <b>{total}</b> نفر", "مرتب‌شده بر اساس بیشترین سکه")
            + "\n👆 روی هر عضو بزنید تا سکه‌اش را تغییر دهید.")
    return text, kb(*rows)


async def coin_member_view(s, chat: Chat, t: Member, page: int):
    w = await get_wallet(s, chat.id, t.user_id)
    c, u, p = chat.id, t.user_id, page
    text = (f"{head('🪙', 'سکهٔ ' + esc(t.title or t.full_name or t.user_id))}\n\n"
            + card(f"👤 نام تلگرام: {esc(t.full_name or t.user_id)}", f"🏷 لقب: <b>{esc(t.title) if t.title else 'ندارد'}</b>",
                   f"💰 موجودی: <b>{w.coins}</b>") + "\nیک گزینه را انتخاب کنید 👇")
    return text, kb(
        [btn("−۱۰", R, a="coin_add", c=c, u=u, p=p, v="-10"), btn("−۵", R, a="coin_add", c=c, u=u, p=p, v="-5"),
         btn("−۱", R, a="coin_add", c=c, u=u, p=p, v="-1")],
        [btn("+۱", G, a="coin_add", c=c, u=u, p=p, v="1"), btn("+۵", G, a="coin_add", c=c, u=u, p=p, v="5"),
         btn("+۱۰", G, a="coin_add", c=c, u=u, p=p, v="10")],
        [btn(f"🔄 برگرداندن به {START_COINS} سکه", a="coin_set", c=c, u=u, p=p, v=str(START_COINS))],
        [btn("🔙 بازگشت", a="coins", c=c, p=p)])


# ---------- شروع و لغو ----------
async def open_panel(m: Message, bot: Bot, session, settings: Settings) -> None:
    if await shop.blocked(session, m.from_user.id, settings.admin_ids):   # سفارش کانفیگِ تأییدنشده
        await m.answer(shop.BLOCK_TEXT)
        return await shop.resend_pending(bot, session, m.from_user.id)
    chats = await staff_chats(session, m.from_user.id, settings.admin_ids)
    if len(chats) == 1:
        text, markup = await home_view(session, chats[0])
    else:
        text, markup = await root_view(session, bot, m.from_user.id, settings)
    await m.answer(text, reply_markup=markup)


async def bd_status(bot: Bot, session, user_id: int, cid=None):
    """وضعیت تولد کاربر + دکمهٔ ویرایش (+ بازگشت به گروه)"""
    b = await session.get(Birthday, user_id)
    if b:
        text = (f"🎂 <b>تولد شما ثبت شده است</b>\n{LINE}\n"
                f"تاریخ تولد شما به تاریخ <b>{fmt_bd(b.year, b.month, b.day)}</b> ثبت شده است.\n"
                "در صورت نیاز، دکمهٔ ویرایش پایین را بزنید 👇")
        rows = [[btn("✏️ ویرایش تاریخ تولد", P, a="bd_edit")]]
    else:
        text = f"🎂 <b>ثبت تاریخ تولد</b>\n{LINE}\nهنوز تاریخ تولدت را ثبت نکرده‌ای. دکمهٔ زیر را بزن 👇"
        rows = [[btn("🎂 ثبت تاریخ تولد", G, a="bd_edit")]]
    if cid:
        link = await group_link(bot, session, cid)
        if link:
            rows.append([InlineKeyboardButton(text="↩️ بازگشت به گروه", url=link)])
    return text, kb(*rows)


def _payload_chat(args: str, prefix: str):
    tail = args[len(prefix):]
    return int(tail) if tail.lstrip("-").isdigit() else None


@router.message(Command("start"))
async def start(m: Message, command: CommandObject, bot: Bot, session, settings: Settings, state: FSMContext):
    await state.clear()
    uid = m.from_user.id
    staff = bool(await staff_chats(session, uid, settings.admin_ids))
    args = command.args or ""
    if staff:  # منوی دستورها (/start) فقط برای مدیران نمایش داده می‌شود
        with suppress(TelegramAPIError):
            await bot.set_my_commands(STAFF_COMMANDS, scope=BotCommandScopeChat(chat_id=uid))
    name = esc(m.from_user.full_name)
    greet = f"👋 سلام {name}!"

    if args == "help":  # دکمهٔ «راهنما» زیر پیام عضویت در گروه
        await m.answer(AI_GUIDE, reply_markup=main_keyboard(staff))
        return

    if args.startswith("cap_"):  # بعد از «من ربات نیستم» در گروه: تأیید نهایی داخل ربات
        cid = _payload_chat(args, "cap_")
        await m.answer(greet, reply_markup=main_keyboard(staff))
        if not cid or (cid, uid) not in group_mod.pending:
            return await m.answer("⌛ این تأیید دیگر فعال نیست. اگر هنوز نمی‌توانی در گروه پیام بدهی، دوباره به گروه ملحق شو.")
        await m.answer("🛡 <b>تأیید هویت</b>\n━━━━━━━━━━━━━━━━\nدکمهٔ «✅ تأیید» را بزنید تا ثابت شود شما ربات نیستید.",
                       reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
                           InlineKeyboardButton(text="✅ تأیید", callback_data=CapOk(c=cid).pack())]]))
        return

    if args.startswith("order_"):  # بعد از خرید کانفیگ: دکمهٔ «رفتن به ربات» داخل گروه
        await m.answer(greet, reply_markup=main_keyboard(staff))
        await shop.on_user_start(m, session, args)
        return

    if args.startswith("w_"):  # قوانین فقط برای خود فرد (بعد از تأیید کپچا)
        cid = _payload_chat(args, "w_")
        chat = await session.get(Chat, cid) if cid else None
        await m.answer(greet, reply_markup=main_keyboard(staff))
        if chat:
            st_text, st_markup = await bd_status(bot, session, uid, cid)
            await state.update_data(bd_chat=cid)
            await m.answer(rules_text(chat, guide=False) + "\n\n" + st_text,
                           reply_markup=st_markup)
        return

    if args.startswith("bd"):  # دکمهٔ «ثبت تاریخ تولد» داخل گروه
        cid = _payload_chat(args, "bd_")
        await m.answer(greet, reply_markup=main_keyboard(staff))
        await state.update_data(bd_chat=cid)
        if await session.get(Birthday, uid):
            text, markup = await bd_status(bot, session, uid, cid)
            await m.answer(text, reply_markup=markup)
        else:
            await ask_birthday(m, state)
        return

    hint = ("برای مدیریت از دکمه‌های پایین صفحه استفاده کنید." if staff
            else f"چه کاری از دستم برمیاد؟ 😊\nاز دکمه‌های پایین صفحه استفاده کن:\n{LINE}\n"
                 "🛍 فروشگاه (خرید کانفیگ با سکه)\n📦 پیگیری سفارش‌هات\n🪙 دیدن سکه‌هات\n"
                 "🎂 ثبت تولد\n📜 قوانین گروه\n📖 راهنما")
    await m.answer(f"{greet}\n\n{hint}", reply_markup=main_keyboard(staff))


@router.message(Command("panel"))
async def panel_cmd(m: Message, bot: Bot, session, settings: Settings, state: FSMContext):
    await state.clear()
    await open_panel(m, bot, session, settings)


@router.message(F.text == PANEL_BTN)
async def btn_panel(m: Message, bot: Bot, session, settings: Settings, state: FSMContext):
    await state.clear()
    await open_panel(m, bot, session, settings)


@router.message(F.text == MYBD_BTN)
async def btn_mybd(m: Message, session, state: FSMContext):
    await state.clear()
    text, markup = await mybd_view(session, m.from_user.id)
    await m.answer(text, reply_markup=markup)


async def user_chats(s, user_id: int) -> list:
    q = (select(Chat).join(Member, Member.chat_id == Chat.id)
         .where(Member.user_id == user_id).order_by(Chat.title))
    return list((await s.scalars(q)).all())


@router.message(F.text == RULES_BTN)
async def btn_rules(m: Message, session, state: FSMContext):
    await state.clear()
    chats = await user_chats(session, m.from_user.id)
    if not chats:
        return await m.answer("📜 هنوز در هیچ گروهی ثبت نشده‌ای؛ بعد از اولین پیامت در گروه، قوانین اینجا نمایش داده می‌شود.")
    if len(chats) == 1:
        return await m.answer(rules_text(chats[0], guide=False))
    await m.answer("📜 قوانین کدام گروه را می‌خواهی؟",
                   reply_markup=kb(*[[btn(f"📜 {c.title or c.id}"[:60], P, a="rl", u=c.id)] for c in chats]))


@router.callback_query(Menu.filter(F.a == "rl"))
async def rules_pick(cb: CallbackQuery, callback_data: Menu, session):
    chat = await session.get(Chat, callback_data.u)
    if not chat or not await get_member(session, chat.id, cb.from_user.id):
        return await cb.answer("گروه پیدا نشد.", show_alert=True)
    await cb.message.answer(rules_text(chat, guide=False))
    await cb.answer()


@router.message(F.text == COINS_BTN)
async def btn_coins(m: Message, session, state: FSMContext):
    """تعداد سکه‌های کاربر در هر گروهی که عضو ثبت‌شدهٔ آن است"""
    await state.clear()
    chats = await user_chats(session, m.from_user.id)
    if not chats:
        return await m.answer("🪙 هنوز در هیچ گروهی ثبت نشده‌ای؛ بعد از اولین پیامت در گروه، سکه‌هایت اینجا نمایش داده می‌شود.")
    rows = {w.chat_id: w.coins for w in (await session.scalars(select(Wallet).where(
        Wallet.user_id == m.from_user.id, Wallet.chat_id.in_([c.id for c in chats])))).all()}
    lines = "\n".join(f"💬 {esc(c.title or c.id)} — <b>{rows.get(c.id, START_COINS)}</b> 🪙" for c in chats)
    await m.answer(f"🪙 ❖ <b>کیف پول من</b> ❖\n{LINE}\n{card(lines)}\n"
                   "🎮 شما می‌توانید در بازی دوز شرکت کنید و برای شرکت در بازی یک سکه از شما گرفته می‌شود. "
                   "در صورت بردن، سکهٔ داده‌شده برای بازی برگردانده می‌شود و ۱ سکهٔ دیگر هم می‌گیرید؛ "
                   "اگر ببازید یک سکه از شما کم می‌شود و پس داده نمی‌شود؛ و اگر مساوی شوید سکه‌ها پس داده می‌شوند.\n"
                   "🎁 علاوه بر این، می‌توانید سکهٔ روزانه را هم در بخش «بازی‌ها» دریافت کنید.\n"
                   "🛍 سکه‌هات را در فروشگاه خرج کن 👇",
                   reply_markup=kb([InlineKeyboardButton(text="🛍 رفتن به فروشگاه", style=G,
                                                         callback_data=shop.ShopU(a="shop").pack())]))


@router.message(F.text == HELP_BTN)
async def btn_help(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(AI_GUIDE)


@router.message(F.text == ADD_BTN)
async def btn_add(m: Message, bot: Bot, state: FSMContext):
    await state.clear()
    me = await bot.me()
    await m.answer("برای افزودن ربات به گروه دکمهٔ زیر را بزنید. بعد از اضافه‌شدن، ربات ادمین می‌شود؛ "
                   "سپس یک پیام در گروه بفرستید.", reply_markup=kb([add_group_button(me.username)]))


@router.message(Command("cancel"))
async def cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("لغو شد.")


# ---------- ناوبری ----------
@router.callback_query(Menu.filter(F.a == "noop"))
async def noop(cb: CallbackQuery):
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "chats"))
async def chats(cb: CallbackQuery, bot: Bot, session, settings: Settings, state: FSMContext):
    await state.clear()
    text, markup = await root_view(session, bot, cb.from_user.id, settings)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "home"))
async def home(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = await home_view(session, await session.get(Chat, callback_data.c))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a.in_({"zzz", "wake"})))
async def sleep_toggle(cb: CallbackQuery, callback_data: Menu, bot: Bot, session):
    """ربات تا فردا صبح می‌خوابد (ai کار نمی‌کند) یا زودتر بیدار می‌شود."""
    d = callback_data
    chat = await session.get(Chat, d.c)
    if d.a == "zzz":
        chat.sleep_until, msg, note = next_wake(), SLEEP_TEXT, "😴 ربات خوابید؛ فردا صبح بیدار می‌شود."
    else:
        chat.sleep_until, msg, note = None, WAKE_TEXT, "☀️ ربات بیدار شد."
    with suppress(TelegramAPIError):
        await bot.send_message(chat.id, msg)
    text, markup = await home_view(session, chat)
    await show(cb, text, markup)
    await cb.answer(note)


@router.callback_query(Menu.filter(F.a == "stats"))
async def stats(cb: CallbackQuery, callback_data: Menu, session):
    text, markup = await stats_view(session, await session.get(Chat, callback_data.c))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "grp"))
async def grp(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = group_view(await session.get(Chat, callback_data.c), callback_data.v)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "coins"))
async def coins(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = await coins_view(session, await session.get(Chat, callback_data.c), callback_data.p)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "coin_m"))
async def coin_member(cb: CallbackQuery, callback_data: Menu, session):
    d = callback_data
    chat, t = await session.get(Chat, d.c), await get_member(session, d.c, d.u)
    if not t:
        return await cb.answer("عضو پیدا نشد.", show_alert=True)
    text, markup = await coin_member_view(session, chat, t, d.p)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a.in_({"coin_add", "coin_set"})))
async def coin_change(cb: CallbackQuery, callback_data: Menu, session):
    d = callback_data
    chat, t = await session.get(Chat, d.c), await get_member(session, d.c, d.u)
    if not t:
        return await cb.answer("عضو پیدا نشد.", show_alert=True)
    w = await get_wallet(session, d.c, d.u)
    w.coins = max(0, w.coins + int(d.v)) if d.a == "coin_add" else max(0, int(d.v))
    text, markup = await coin_member_view(session, chat, t, d.p)
    await show(cb, text, markup)
    await cb.answer(f"🪙 موجودی: {w.coins}")


@router.callback_query(Menu.filter(F.a == "coin_all"))
async def coin_all_ask(cb: CallbackQuery, callback_data: Menu):
    c = callback_data.c
    await show(cb, f"🔄 <b>ریست سکه‌ها</b>\n{LINE}\nسکهٔ همهٔ اعضای این گروه به <b>{START_COINS}</b> برگردانده شود؟",
               kb([btn("✅ بله، ریست شود", R, a="coin_all_y", c=c)], [btn("❌ لغو", a="coins", c=c)]))
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "coin_all_y"))
async def coin_all_do(cb: CallbackQuery, callback_data: Menu, session):
    await reset_coins(session, callback_data.c)
    text, markup = await coins_view(session, await session.get(Chat, callback_data.c), 0)
    await show(cb, text, markup)
    await cb.answer(f"✅ سکهٔ همه به {START_COINS} برگشت.", show_alert=True)


# ---------- تولد من (همهٔ کاربران) ----------
async def ask_birthday(target, state: FSMContext):
    await state.set_state(Form.bd_self)
    text = ("🎂 تاریخ تولدت را به <b>شمسی</b> بفرست:\n<code>1380/05/20</code>\n"
            "اگر نمی‌خواهی سال را بگویی، فقط ماه/روز: <code>05/20</code>")
    markup = kb([btn("❌ لغو", a="mybd")])
    if isinstance(target, Message):
        await target.answer(text, reply_markup=markup)
    else:
        await show(target, text, markup)


async def mybd_view(s, user_id: int):
    b = await s.get(Birthday, user_id)
    if b:
        text = (f"🎂 <b>تولد شما ثبت شده است</b>\n{LINE}\n"
                f"تاریخ تولد شما به تاریخ <b>{fmt_bd(b.year, b.month, b.day)}</b> ثبت شده است.\n"
                "در صورت نیاز، دکمهٔ ویرایش پایین را بزنید 👇")
        return text, kb([btn("✏️ ویرایش تاریخ تولد", P, a="bd_edit")], [btn("🗑 حذف تاریخ تولد", R, a="bd_del")])
    return (f"🎂 <b>تولد من</b>\n{LINE}\nهنوز تاریخ تولدت ثبت نشده است.\n"
            "روز تولدت ربات در گروه برایت تبریک می‌فرستد 🎉"), kb([btn("🎂 ثبت تاریخ تولد", G, a="bd_edit")])


@router.callback_query(Menu.filter(F.a == "mybd"))
async def mybd(cb: CallbackQuery, session, state: FSMContext):
    await state.clear()
    text, markup = await mybd_view(session, cb.from_user.id)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "bd_edit"))
async def bd_edit(cb: CallbackQuery, state: FSMContext):
    await ask_birthday(cb, state)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "bd_del"))
async def bd_del(cb: CallbackQuery, session):
    b = await session.get(Birthday, cb.from_user.id)
    if b:
        await session.delete(b)
    await cb.answer("🗑 حذف شد.")
    await show(cb, "تاریخ تولد حذف شد.")


async def save_birthday(session, user_id: int, parsed) -> None:
    y, mo, d = parsed
    b = await session.get(Birthday, user_id)
    if b is None:
        session.add(Birthday(user_id=user_id, year=y, month=mo, day=d, last_congrats=""))
    else:
        b.year, b.month, b.day, b.last_congrats = y, mo, d, ""


@router.message(Form.bd_self, F.text)
async def bd_self_msg(m: Message, session, state: FSMContext, bot: Bot):
    parsed = parse_birthday(m.text)
    if not parsed:
        return await m.answer("❌ فرمت درست نیست. مثل <code>1380/05/20</code> یا <code>05/20</code> بفرست. لغو: /cancel")
    data = await state.get_data()
    await save_birthday(session, m.from_user.id, parsed)
    await state.clear()
    if data.get("bd_chat"):
        chat_ids = [data["bd_chat"]]
    else:
        chat_ids = list((await session.scalars(
            select(Member.chat_id).where(Member.user_id == m.from_user.id).limit(3))).all())
    rows = []
    for cid in chat_ids:  # هدایت به گروه اصلی
        link = await group_link(bot, session, cid)
        if link:
            chat = await session.get(Chat, cid)
            rows.append([InlineKeyboardButton(text=f"↩️ بازگشت به گروه {chat.title if chat else ''}".strip()[:60],
                                              url=link)])
    await m.answer(f"✅ تولدت ثبت شد: <b>{fmt_bd(*parsed)}</b> 🎂\nروز تولدت در گروه برایت تبریک می‌گوییم! 🎉"
                   + ("\n\nحالا به گروه برگرد 👇" if rows else ""),
                   reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None)


# ---------- اعضا ----------
@router.callback_query(Menu.filter(F.a == "members"))
async def members(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = await members_view(session, await session.get(Chat, callback_data.c), callback_data.p)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "mem"))
async def mem(cb: CallbackQuery, callback_data: Menu, session, settings: Settings, state: FSMContext):
    await state.clear()
    d = callback_data
    chat, t = await session.get(Chat, d.c), await get_member(session, d.c, d.u)
    if not t:
        return await cb.answer("عضو پیدا نشد.", show_alert=True)
    text, markup = await member_screen(session, chat, t, await can_admin(session, d.c, cb.from_user.id, settings.admin_ids), d.p)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "ban"))
async def ban_confirm(cb: CallbackQuery, callback_data: Menu):
    d = callback_data
    await show(cb, f"<b>🚫 تأیید بن کاربر</b>\n\nآیا مطمئنید این کاربر از گروه بن شود؟\n⚠️ این اقدام فوراً اعمال می‌شود؛ رفع بن فقط از پنل شماست.",
               kb([btn("✅ بله، بن شود", R, a="ban_ok", c=d.c, u=d.u, p=d.p)],
                  [btn("↩️ انصراف", a="mem", c=d.c, u=d.u, p=d.p)]))
    await cb.answer()


MEMBER_ACTIONS = {"clrw", "unmute", "unban", "role"}
REASON_ACTIONS = {"warn", "mute", "ban_ok"}  # قبل از اجرا، دلیل پرسیده می‌شود


@router.callback_query(Menu.filter(F.a.in_(MEMBER_ACTIONS)))
async def member_action(cb: CallbackQuery, callback_data: Menu, session, bot: Bot, settings: Settings):
    d, actor = callback_data, cb.from_user
    chat, t = await session.get(Chat, d.c), await get_member(session, d.c, d.u)
    if not t:
        return await cb.answer("عضو پیدا نشد.", show_alert=True)
    viewer_role = await role_of(session, d.c, actor.id, settings.admin_ids)
    if t.user_id == actor.id and d.a != "role":
        return await cb.answer("روی خودتان نمی‌شود.", show_alert=True)
    if d.a != "role" and (t.user_id in settings.admin_ids or (t.role in STAFF_ROLES and viewer_role != "teacher")):
        return await cb.answer("⛔ اجازهٔ اقدام روی این مدیر را ندارید.", show_alert=True)

    msg = "انجام شد ✅"
    try:
        if d.a == "clrw":
            t.warns = 0
            t.strikes = 0
            await audit(session, d.c, actor.id, actor.full_name, "clrw", t.user_id)
            msg = "🧹 هشدارها صفر شد."
        elif d.a == "unmute":
            await moderation.unrestrict(bot, d.c, t.user_id)
            t.muted_until = None
            await audit(session, d.c, actor.id, actor.full_name, "unmute", t.user_id)
            msg = "🔊 سکوت برداشته شد."
        elif d.a == "unban":
            await moderation.unban(bot, d.c, t.user_id)
            t.banned = False
            t.warns = t.strikes = 0
            await audit(session, d.c, actor.id, actor.full_name, "unban", t.user_id)
            msg = "♻️ رفع بن شد."
        elif d.a == "role":
            if viewer_role != "teacher":
                return await cb.answer("فقط استاد می‌تواند نقش تغییر دهد.", show_alert=True)
            if d.v not in ROLE_NAME or t.user_id in settings.admin_ids:
                return await cb.answer("نقش نامعتبر.", show_alert=True)
            t.role = d.v
            await audit(session, d.c, actor.id, actor.full_name, "role", t.user_id, ROLE_NAME[d.v])
            msg = f"نقش: {ROLE_NAME[d.v]}"
    except TelegramAPIError as e:
        msg = f"❌ {e.message}"[:190]

    text, markup = await member_screen(session, chat, t, viewer_role == "teacher", d.p)
    await show(cb, text, markup)
    await cb.answer(msg[:190])


# ---------- اخطار / سکوت / بن با پرسیدن دلیل و اعلام در گروه ----------
def _target_error(t: Member, actor_id: int, viewer_role, admin_ids):
    if t.user_id == actor_id:
        return "روی خودتان نمی‌شود."
    if t.user_id in admin_ids or (t.role in STAFF_ROLES and viewer_role != "teacher"):
        return "⛔ اجازهٔ اقدام روی این مدیر را ندارید."
    return None


def _act_label(act: str, minutes: int = 0) -> str:
    return {"warn": "صدور اخطار", "mute": f"سکوت {fmt_minutes(minutes)}", "ban_ok": "بن"}[act]


@router.callback_query(Menu.filter(F.a.in_(REASON_ACTIONS)))
async def reason_ask(cb: CallbackQuery, callback_data: Menu, session, settings: Settings, state: FSMContext):
    d = callback_data
    chat, t = await session.get(Chat, d.c), await get_member(session, d.c, d.u)
    if not t:
        return await cb.answer("عضو پیدا نشد.", show_alert=True)
    err = _target_error(t, cb.from_user.id, await role_of(session, d.c, cb.from_user.id, settings.admin_ids),
                        settings.admin_ids)
    if err:
        return await cb.answer(err, show_alert=True)
    minutes = int(d.v or chat.mute_minutes) if d.a == "mute" else 0
    await state.set_state(Form.reason)
    await state.update_data(chat_id=d.c, user_id=d.u, page=d.p, act=d.a, minutes=minutes)
    await show(cb, f"<b>📝 ثبت دلیل</b>\n\n• اقدام: <b>{_act_label(d.a, minutes)}</b>\n• کاربر: «{esc(t.full_name)}»\n{THIN}\n"
                   "✍️ دلیل را بفرستید (حداکثر ۲۰۰ حرف). دلیل در گروه هم اعلام می‌شود 👇",
               kb([btn("❌ لغو", a="mem", c=d.c, u=d.u, p=d.p)]))
    await cb.answer()


@router.message(Form.reason, F.text)
async def reason_msg(m: Message, state: FSMContext, session, bot: Bot, settings: Settings):
    data = await state.get_data()
    c, u, act, minutes = data["chat_id"], data["user_id"], data["act"], data["minutes"]
    reason = m.text.strip()
    if not reason or len(reason) > 200:
        return await m.answer("❌ دلیل باید بین ۱ تا ۲۰۰ حرف باشد. دوباره بفرستید. لغو: /cancel")
    actor = m.from_user
    viewer_role = await role_of(session, c, actor.id, settings.admin_ids)
    chat, t = await session.get(Chat, c), await get_member(session, c, u)
    if not t or not await can_manage(session, c, actor.id, settings.admin_ids):
        await state.clear()
        return await m.answer("⛔ دسترسی ندارید یا عضو پیدا نشد.")
    err = _target_error(t, actor.id, viewer_role, settings.admin_ids)
    if err:
        await state.clear()
        return await m.answer(err)
    await state.clear()

    who = mention(t.user_id, t.full_name or str(t.user_id))
    why = esc(reason)
    announce, msg = None, "انجام شد ✅"
    try:
        if act == "warn":  # متن عمومی گروه (با دلیل و پیامد سقف اخطار) از خود add_warn می‌آید
            announce = await moderation.add_warn(bot, session, chat, t, actor.id, actor.full_name, reason, public=True)
            msg = "⚠️ اخطار ثبت شد."
        elif act == "mute":
            await moderation.restrict(bot, c, t.user_id, minutes)
            t.muted_until = utcnow() + timedelta(minutes=minutes)
            await audit(session, c, actor.id, actor.full_name, "mute", t.user_id, f"{fmt_minutes(minutes)} — {reason}")
            announce = (f"🔇 <b>سکوت</b>\n{LINE}\n👤 کاربر: {who}\n📌 دلیل: {why}\n"
                        f"⏱ مدت سکوت: <b>{fmt_minutes(minutes)}</b>")
            msg = f"🔇 {fmt_minutes(minutes)} سکوت شد."
        else:  # ban_ok
            await moderation.ban(bot, c, t.user_id)
            t.banned = True
            t.muted_until = None
            await audit(session, c, actor.id, actor.full_name, "ban", t.user_id, reason)
            announce = (f"🚫 <b>بن</b>\n{LINE}\n👤 کاربر: {who}\n📌 دلیل: {why}\n"
                        "🔓 رفع بن فقط با صلاح‌دید ادمین امکان‌پذیر است.")
            msg = "🚫 بن شد. از «بن‌شده‌ها» می‌توانید رفع بن کنید."
    except TelegramAPIError as e:
        msg = f"❌ {esc(e.message)}"[:190]
        announce = None
    if announce:
        try:
            await bot.send_message(c, announce)
        except TelegramAPIError:
            msg += "\n⚠️ اعلام در گروه انجام نشد."
    text, markup = await member_screen(session, chat, t, viewer_role == "teacher", data["page"])
    await m.answer(f"{msg}\n\n{text}", reply_markup=markup)


# ---------- حذف کاربر از فهرست اعضا ----------
@router.callback_query(Menu.filter(F.a == "mdel"))
async def mdel_confirm(cb: CallbackQuery, callback_data: Menu, session, settings: Settings):
    d = callback_data
    t = await get_member(session, d.c, d.u)
    if not t:
        return await cb.answer("عضو پیدا نشد.", show_alert=True)
    err = _target_error(t, cb.from_user.id, await role_of(session, d.c, cb.from_user.id, settings.admin_ids),
                        settings.admin_ids)
    if err:
        return await cb.answer(err, show_alert=True)
    await show(cb, f"<b>🗑 حذف کاربر از لیست</b>\n\nآیا مطمئنید «{esc(t.title or t.full_name)}» از فهرست اعضای ربات حذف شود؟\n"
                   "💡 فقط از فهرست ربات پاک می‌شود و از گروه بیرون نمی‌رود؛ اگر دوباره پیام بدهد یا به گروه برگردد، دوباره ثبت می‌شود.",
               kb([btn("✅ بله، حذف شود", R, a="mdel_ok", c=d.c, u=d.u, p=d.p)],
                  [btn("↩️ انصراف", a="mem", c=d.c, u=d.u, p=d.p)]))
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "mdel_ok"))
async def mdel_do(cb: CallbackQuery, callback_data: Menu, session, settings: Settings):
    d = callback_data
    t = await get_member(session, d.c, d.u)
    if t:
        err = _target_error(t, cb.from_user.id, await role_of(session, d.c, cb.from_user.id, settings.admin_ids),
                            settings.admin_ids)
        if err:
            return await cb.answer(err, show_alert=True)
        await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "member_del", d.u)
        await session.delete(t)
        await session.flush()
    text, markup = await members_view(session, await session.get(Chat, d.c), d.p)
    await show(cb, text, markup)
    await cb.answer("🗑 از لیست اعضا حذف شد.")


# ---------- پروکسی‌ها (برای دکمهٔ «پروکسی» در منوی ai) ----------
async def proxy_view(s, chat: Chat):
    rows, lines = [], []
    for k, name in PROXY_OPS.items():
        n = await count(s, Proxy, Proxy.chat_id == chat.id, Proxy.operator == k)
        lines.append(f"{PROXY_ICON[k]} {name}: <b>{n}</b> پروکسی")
        rows.append([btn(f"{PROXY_ICON[k]} {name} ({n})", P, a="px_op", c=chat.id, v=k)])
    rows.append([btn("🔙 تنظیمات", a="grp", c=chat.id, v="set")])
    text = (f"{head('🛡', 'پروکسی‌ها')}\n💬 {esc(chat.title)}\n\n" + card(*lines)
            + "\n👆 اپراتور را بزنید تا پروکسی‌هایش را ببینید، اضافه یا حذف کنید.\n"
              "کاربران با دکمهٔ «پروکسی» در منوی ai همین‌ها را می‌گیرند.")
    return text, kb(*rows)


async def proxy_op_view(s, chat: Chat, op: str, page: int):
    total = await count(s, Proxy, Proxy.chat_id == chat.id, Proxy.operator == op)
    pages = max(1, -(-total // PAGE))
    page = max(0, min(page, pages - 1))
    items = (await s.scalars(select(Proxy).where(Proxy.chat_id == chat.id, Proxy.operator == op)
                             .order_by(Proxy.id).offset(page * PAGE).limit(PAGE))).all()
    rows = [[btn(f"🗑 {proxy_label(p.link)}", R, a="px_del", c=chat.id, u=p.id, v=op, p=page)] for p in items]
    nav = []
    if page > 0:
        nav.append(btn("قبلی", a="px_op", c=chat.id, v=op, p=page - 1))
    if page < pages - 1:
        nav.append(btn("بعدی", a="px_op", c=chat.id, v=op, p=page + 1))
    if nav:
        rows.append(nav)
    rows += [[btn("➕ افزودن پروکسی", G, a="px_add", c=chat.id, v=op)],
             [btn("🔙 پروکسی‌ها", a="px", c=chat.id)]]
    text = (f"{head(PROXY_ICON[op], 'پروکسی ' + PROXY_OPS[op])}\n💬 {esc(chat.title)}\n\n"
            + card(f"ثبت‌شده: <b>{total}</b> پروکسی")
            + ("\n👆 برای حذف هر پروکسی روی آن بزنید." if total else "\nهنوز پروکسی‌ای ثبت نشده."))
    return text, kb(*rows)


@router.callback_query(Menu.filter(F.a == "px"))
async def px(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = await proxy_view(session, await session.get(Chat, callback_data.c))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "px_op"))
async def px_op(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    d = callback_data
    if d.v not in PROXY_OPS:
        return await cb.answer()
    text, markup = await proxy_op_view(session, await session.get(Chat, d.c), d.v, d.p)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "px_del"))
async def px_del(cb: CallbackQuery, callback_data: Menu, session):
    d = callback_data
    p = await session.get(Proxy, d.u)
    if p and p.chat_id == d.c:
        await session.delete(p)
        await session.flush()
    if d.v not in PROXY_OPS:
        return await cb.answer()
    text, markup = await proxy_op_view(session, await session.get(Chat, d.c), d.v, d.p)
    await show(cb, text, markup)
    await cb.answer("🗑 حذف شد.")


@router.callback_query(Menu.filter(F.a == "px_add"))
async def px_add(cb: CallbackQuery, callback_data: Menu, state: FSMContext):
    d = callback_data
    if d.v not in PROXY_OPS:
        return await cb.answer()
    await state.set_state(Form.px_add)
    await state.update_data(chat_id=d.c, op=d.v)
    await show(cb, f"<b>➕ افزودن پروکسی {PROXY_OPS[d.v]}</b>\n\n"
                   "✍️ لینک پروکسی را بفرستید؛ چند لینک را هم می‌توانید با هر لینک در یک خط یکجا بفرستید.\n"
                   "مثل: <code>https://t.me/proxy?server=1.2.3.4&amp;port=443&amp;secret=...</code> یا <code>tg://proxy?...</code> 👇",
               kb([btn("❌ لغو", a="px_op", c=d.c, v=d.v)]))
    await cb.answer()


@router.message(Form.px_add, F.text)
async def px_add_msg(m: Message, state: FSMContext, session, settings: Settings):
    data = await state.get_data()
    c, op = data["chat_id"], data["op"]
    if not await can_manage(session, c, m.from_user.id, settings.admin_ids):
        await state.clear()
        return await m.answer("⛔ دسترسی ندارید.")
    links = parse_proxies(m.text)
    if not links:
        return await m.answer("❌ لینک پروکسی معتبری پیدا نشد. باید server و port داشته باشد. دوباره بفرستید. لغو: /cancel")
    old = set((await session.scalars(select(Proxy.link).where(Proxy.chat_id == c, Proxy.operator == op))).all())
    new = [x for x in links if x not in old]
    for x in new:
        session.add(Proxy(chat_id=c, operator=op, link=x))
    await session.flush()
    await state.clear()
    text, markup = await proxy_op_view(session, await session.get(Chat, c), op, 0)
    dup = len(links) - len(new)
    await m.answer(f"✅ {len(new)} پروکسی اضافه شد" + (f" ({dup} تکراری نادیده گرفته شد)" if dup else "") + "\n\n" + text,
                   reply_markup=markup)


# ---------- لقب (فقط مدیران) ----------
@router.callback_query(Menu.filter(F.a == "ttl"))
async def title_ask(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    d = callback_data
    t = await get_member(session, d.c, d.u)
    if not t:
        return await cb.answer("عضو پیدا نشد.", show_alert=True)
    await state.set_state(Form.title)
    await state.update_data(chat_id=d.c, user_id=d.u, page=d.p)
    rows = []
    if t.title:
        rows.append([btn("🗑 حذف لقب", R, a="ttl_del", c=d.c, u=d.u, p=d.p)])
    rows.append([btn("❌ لغو", a="mem", c=d.c, u=d.u, p=d.p)])
    cur = esc(t.title) if t.title else "ندارد"
    await show(cb, f"<b>🏷 انتخاب لقب</b>\n\n• عضو: {esc(t.full_name)}\n• لقب فعلی: <b>{cur}</b>\n{THIN}\n✍️ لقب جدید را بفرستید (حداکثر ۴۰ حرف) 👇", kb(*rows))
    await cb.answer()


@router.message(Form.title, F.text)
async def title_msg(m: Message, state: FSMContext, session, settings: Settings):
    data = await state.get_data()
    c, u = data["chat_id"], data["user_id"]
    if not await can_manage(session, c, m.from_user.id, settings.admin_ids):
        await state.clear()
        return await m.answer("⛔ دسترسی ندارید.")
    title = m.text.strip()
    if not title or len(title) > 40:
        return await m.answer("❌ لقب باید بین ۱ تا ۴۰ حرف باشد. دوباره بفرستید. لغو: /cancel")
    t = await get_member(session, c, u)
    if not t:
        await state.clear()
        return await m.answer("عضو پیدا نشد.")
    t.title = title
    await audit(session, c, m.from_user.id, m.from_user.full_name, "title", u, title)
    await state.clear()
    text, markup = await member_screen(session, await session.get(Chat, c), t,
                                       await can_admin(session, c, m.from_user.id, settings.admin_ids), data["page"])
    await m.answer("✅ لقب ثبت شد.\n\n" + text, reply_markup=markup)


@router.callback_query(Menu.filter(F.a == "ttl_del"))
async def title_del(cb: CallbackQuery, callback_data: Menu, session, settings: Settings, state: FSMContext):
    d = callback_data
    t = await get_member(session, d.c, d.u)
    if not t:
        return await cb.answer("عضو پیدا نشد.", show_alert=True)
    t.title = None
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "title", d.u, "حذف")
    await state.clear()
    text, markup = await member_screen(session, await session.get(Chat, d.c), t,
                                       await can_admin(session, d.c, cb.from_user.id, settings.admin_ids), d.p)
    await show(cb, text, markup)
    await cb.answer("🗑 لقب حذف شد.")


@router.callback_query(Menu.filter(F.a == "find"))
async def find(cb: CallbackQuery, callback_data: Menu, state: FSMContext):
    await state.set_state(Form.find)
    await state.update_data(chat_id=callback_data.c)
    await show(cb, f"<b>🔍 جستجوی عضو</b>\n\n✍️ آیدی عددی یا @یوزرنیم را بفرستید 👇", kb([btn("❌ لغو", a="members", c=callback_data.c)]))
    await cb.answer()


@router.message(Form.find, F.text)
async def find_msg(m: Message, state: FSMContext, session, settings: Settings):
    c = (await state.get_data())["chat_id"]
    await state.clear()
    q = m.text.strip().lstrip("@")
    if q.isdigit():
        t = await get_member(session, c, int(q))
    else:
        t = await session.scalar(select(Member).where(Member.chat_id == c, func.lower(Member.username) == q.lower()))
    if not t:
        return await m.answer("❌ پیدا نشد (فقط افرادی که در گروه فعالیت داشته‌اند ثبت شده‌اند).",
                              reply_markup=kb([btn("🔙 اعضا", a="members", c=c)]))
    text, markup = await member_screen(session, await session.get(Chat, c), t,
                                       await can_admin(session, c, m.from_user.id, settings.admin_ids), 0)
    await m.answer(text, reply_markup=markup)


# ---------- تغییر تولد اعضا توسط مدیر ----------
@router.callback_query(Menu.filter(F.a == "bdl"))
async def bdl(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = await bd_list_view(session, await session.get(Chat, callback_data.c), callback_data.p)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "bd_m"))
async def bd_member(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    d = callback_data
    back = "bdl" if d.v == "l" else "mem"
    await state.set_state(Form.bd_admin)
    await state.update_data(chat_id=d.c, user_id=d.u, page=d.p, back=back)
    b = await session.get(Birthday, d.u)
    cur = fmt_bd(b.year, b.month, b.day) if b else "ثبت نشده"
    rows = []
    if b:
        rows.append([btn("🗑 حذف تولد", R, a="bd_mdel", c=d.c, u=d.u, p=d.p, v=d.v)])
    rows.append([btn("❌ لغو", a=back, c=d.c, u=d.u, p=d.p)])
    await show(cb, f"<b>🎂 ثبت تاریخ تولد</b>\n\n• تولد فعلی: <b>{cur}</b>\n{THIN}\n"
                   "✍️ تاریخ جدید را به شمسی بفرستید:\n<code>1380/05/20</code> یا <code>05/20</code>", kb(*rows))
    await cb.answer()


async def _after_bd_change(session, settings, user_id, c, uid, page, back):
    chat = await session.get(Chat, c)
    if back == "bdl":
        return await bd_list_view(session, chat, page)
    t = await get_member(session, c, uid)
    return await member_screen(session, chat, t, await can_admin(session, c, user_id, settings.admin_ids), page)


@router.message(Form.bd_admin, F.text)
async def bd_admin_msg(m: Message, state: FSMContext, session, settings: Settings):
    data = await state.get_data()
    parsed = parse_birthday(m.text)
    if not parsed:
        return await m.answer("❌ فرمت درست نیست. مثل <code>1380/05/20</code> یا <code>05/20</code>. لغو: /cancel")
    c, u = data["chat_id"], data["user_id"]
    await save_birthday(session, u, parsed)
    await audit(session, c, m.from_user.id, m.from_user.full_name, "bd_set", u, fmt_bd(*parsed))
    await state.clear()
    text, markup = await _after_bd_change(session, settings, m.from_user.id, c, u, data["page"], data.get("back"))
    await m.answer("✅ ثبت شد.\n\n" + text, reply_markup=markup)


@router.callback_query(Menu.filter(F.a == "bd_mdel"))
async def bd_member_delete(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext, settings: Settings):
    d = callback_data
    b = await session.get(Birthday, d.u)
    if b:
        await session.delete(b)
        await session.flush()
        await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "bd_del", d.u)
    await state.clear()
    text, markup = await _after_bd_change(session, settings, cb.from_user.id, d.c, d.u, d.p, "bdl" if d.v == "l" else "mem")
    await show(cb, text, markup)
    await cb.answer("🗑 تولد حذف شد.")


# ---------- بن‌شده‌ها ----------
@router.callback_query(Menu.filter(F.a == "bans"))
async def bans(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = await bans_view(session, await session.get(Chat, callback_data.c), callback_data.p)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "ub"))
async def unban_from_list(cb: CallbackQuery, callback_data: Menu, session, bot: Bot):
    d = callback_data
    t = await get_member(session, d.c, d.u)
    try:
        await moderation.unban(bot, d.c, d.u)
    except TelegramAPIError as e:
        return await cb.answer(f"❌ {e.message}"[:190], show_alert=True)
    if t:
        t.banned = False
        t.warns = t.strikes = 0
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "unban", d.u)
    text, markup = await bans_view(session, await session.get(Chat, d.c), d.p)
    await show(cb, text, markup)
    await cb.answer("♻️ رفع بن شد. می‌تواند دوباره عضو شود.")


@router.callback_query(Menu.filter(F.a == "ub_id"))
async def unban_by_id(cb: CallbackQuery, callback_data: Menu, state: FSMContext):
    await state.set_state(Form.unban_id)
    await state.update_data(chat_id=callback_data.c)
    await show(cb, f"<b>♻️ رفع بن با آیدی</b>\n\n✍️ آیدی عددی کاربر را بفرستید تا بنش برداشته شود 👇",
               kb([btn("❌ لغو", a="bans", c=callback_data.c)]))
    await cb.answer()


@router.message(Form.unban_id, F.text)
async def unban_id_msg(m: Message, state: FSMContext, session, bot: Bot):
    q = m.text.strip()
    if not q.isdigit():
        return await m.answer("❌ فقط آیدی عددی بفرستید. لغو: /cancel")
    c = (await state.get_data())["chat_id"]
    await state.clear()
    try:
        await moderation.unban(bot, c, int(q))
    except TelegramAPIError as e:
        return await m.answer(f"❌ {esc(e.message)}", reply_markup=kb([btn("🔙 بن‌شده‌ها", a="bans", c=c)]))
    t = await get_member(session, c, int(q))
    if t:
        t.banned = False
        t.warns = t.strikes = 0
    await audit(session, c, m.from_user.id, m.from_user.full_name, "unban", int(q))
    await m.answer("♻️ رفع بن انجام شد.", reply_markup=kb([btn("🔙 بن‌شده‌ها", a="bans", c=c)]))


# ---------- اطلاعیه ----------
@router.callback_query(Menu.filter(F.a == "ann"))
async def ann(cb: CallbackQuery, callback_data: Menu, state: FSMContext):
    await state.set_state(Form.announce)
    await state.update_data(chat_id=callback_data.c)
    await show(cb, f"<b>📢 ارسال اطلاعیه</b>\n\n✍️ متن اطلاعیه را بفرستید.\n💡 قالب‌بندی تلگرام (bold، لینک و …) حفظ می‌شود.",
               kb([btn("❌ لغو", a="home", c=callback_data.c)]))
    await cb.answer()


@router.message(Form.announce, F.text)
async def ann_text(m: Message, state: FSMContext):
    c = (await state.get_data())["chat_id"]
    await state.update_data(text=m.html_text)
    await state.set_state(None)
    await m.answer(f"<b>👁 پیش‌نمایش اطلاعیه</b>\n\n{announce_text(m.html_text)}\n{LINE}\n👇 ارسال شود؟", reply_markup=kb(
        [btn("📤 ارسال", G, a="ann_go", c=c, v="0"), btn("📌 ارسال و پین", P, a="ann_go", c=c, v="1")],
        [btn("❌ لغو", a="home", c=c)]))


@router.callback_query(Menu.filter(F.a == "ann_go"))
async def ann_go(cb: CallbackQuery, callback_data: Menu, state: FSMContext, session, bot: Bot):
    d = callback_data
    text = (await state.get_data()).get("text")
    if not text:
        return await cb.answer("متنی برای ارسال نیست.", show_alert=True)
    try:
        sent = await bot.send_message(d.c, announce_text(text))
        if d.v == "1":
            await bot.pin_chat_message(d.c, sent.message_id)
    except TelegramAPIError as e:
        return await cb.answer(f"❌ {e.message}"[:190], show_alert=True)
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "announce", None, "با پین" if d.v == "1" else "")
    await state.clear()
    await show(cb, f"<b>✅ اطلاعیه ارسال شد</b>\n\nپیام شما با موفقیت در گروه منتشر شد 🎉", kb([btn("🔙 منو", a="home", c=d.c)]))
    await cb.answer()


# ---------- تکالیف ----------
@router.callback_query(Menu.filter(F.a == "asg"))
async def asg(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = await assignments_view(session, await session.get(Chat, callback_data.c))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "asgv"))
async def asgv(cb: CallbackQuery, callback_data: Menu, session):
    a = await session.get(Assignment, callback_data.u)
    if not a or a.chat_id != callback_data.c:
        return await cb.answer("پیدا نشد.", show_alert=True)
    text, markup = assignment_view(a)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "asg_new"))
async def asg_new(cb: CallbackQuery, callback_data: Menu, state: FSMContext):
    await state.set_state(Form.a_title)
    await state.update_data(chat_id=callback_data.c)
    await show(cb, f"<b>📝 تکلیف جدید</b>\n\n✍️ عنوان تکلیف را بفرستید 👇", kb([btn("❌ لغو", a="asg", c=callback_data.c)]))
    await cb.answer()


@router.message(Form.a_title, F.text)
async def asg_title(m: Message, state: FSMContext):
    await state.update_data(title=m.text.strip()[:200])
    await state.set_state(Form.a_due)
    await m.answer(f"<b>🗓 مهلت تحویل</b>\n\n✍️ تاریخ را به شمسی و وقت تهران بفرستید:\nمثال: <code>1405/10/05 18:00</code>\n"
                   "💡 اگر ساعت ننویسید، ۲۳:۵۹ در نظر گرفته می‌شود.\n❌ لغو: /cancel")


@router.message(Form.a_due, F.text)
async def asg_due(m: Message, state: FSMContext, session):
    due = jparse(m.text)
    if due is None or due <= utcnow():
        return await m.answer("❌ تاریخ نامعتبر یا گذشته است. دوباره بفرستید، مثل <code>1405/10/05 18:00</code>")
    data = await state.get_data()
    a = Assignment(chat_id=data["chat_id"], title=data["title"], due_at=due, created_by=m.from_user.id)
    session.add(a)
    await session.flush()
    await audit(session, a.chat_id, m.from_user.id, m.from_user.full_name, "asg_new", None, a.title)
    await state.clear()
    text, markup = assignment_view(a)
    await m.answer(f"<b>✅ تکلیف ثبت شد</b>\n\n🔔 یادآوری خودکار ۲۴ ساعت و ۱ ساعت قبل از مهلت در گروه ارسال می‌شود.\n{LINE}\n" + text,
                   reply_markup=markup)


@router.callback_query(Menu.filter(F.a == "asg_send"))
async def asg_send(cb: CallbackQuery, callback_data: Menu, session, bot: Bot):
    a = await session.get(Assignment, callback_data.u)
    if not a or a.chat_id != callback_data.c:
        return await cb.answer("پیدا نشد.", show_alert=True)
    try:
        await bot.send_message(a.chat_id, assignment_text(a.title, a.due_at - utcnow()))
    except TelegramAPIError as e:
        return await cb.answer(f"❌ {e.message}"[:190], show_alert=True)
    await audit(session, a.chat_id, cb.from_user.id, cb.from_user.full_name, "asg_send", None, a.title)
    await cb.answer("📤 در گروه ارسال شد.")


@router.callback_query(Menu.filter(F.a == "asg_del"))
async def asg_del(cb: CallbackQuery, callback_data: Menu, session):
    d = callback_data
    a = await session.get(Assignment, d.u)
    if not a or a.chat_id != d.c:
        return await cb.answer("پیدا نشد.", show_alert=True)
    if d.v != "1":
        return await show(cb, f"<b>🗑 حذف تکلیف</b>\n\nتکلیف «{esc(a.title)}» حذف شود؟", kb(
            [btn("✅ حذف", R, a="asg_del", c=d.c, u=d.u, v="1")], [btn("↩️ انصراف", a="asgv", c=d.c, u=d.u)]))
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "asg_del", None, a.title)
    await session.delete(a)
    await session.flush()
    text, markup = await assignments_view(session, await session.get(Chat, d.c))
    await show(cb, text, markup)
    await cb.answer("🗑 حذف شد.")


# ---------- شمارش معکوس ----------
@router.callback_query(Menu.filter(F.a == "cd"))
async def cd(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = await countdowns_view(session, await session.get(Chat, callback_data.c))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "cdv"))
async def cdv(cb: CallbackQuery, callback_data: Menu, session):
    c = await session.get(Countdown, callback_data.u)
    if not c or c.chat_id != callback_data.c:
        return await cb.answer("پیدا نشد.", show_alert=True)
    text, markup = countdown_view(c)
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "cd_new"))
async def cd_new(cb: CallbackQuery, callback_data: Menu, state: FSMContext):
    await state.set_state(Form.c_title)
    await state.update_data(chat_id=callback_data.c)
    await show(cb, f"<b>⏳ شمارش معکوس جدید</b>\n\n✍️ عنوان رویداد را بفرستید (مثلاً «امتحان میان‌ترم») 👇",
               kb([btn("❌ لغو", a="cd", c=callback_data.c)]))
    await cb.answer()


@router.message(Form.c_title, F.text)
async def cd_title(m: Message, state: FSMContext):
    await state.update_data(title=m.text.strip()[:200])
    await state.set_state(Form.c_due)
    await m.answer(f"<b>🗓 تاریخ رویداد</b>\n\n✍️ تاریخ را به شمسی و وقت تهران بفرستید:\nمثال: <code>1405/10/20 09:00</code>\n"
                   "💡 اگر ساعت ننویسید، ۲۳:۵۹ در نظر گرفته می‌شود.\n❌ لغو: /cancel")


@router.message(Form.c_due, F.text)
async def cd_due(m: Message, state: FSMContext, session):
    due = jparse(m.text)
    if due is None or due <= utcnow():
        return await m.answer("❌ تاریخ نامعتبر یا گذشته است. دوباره بفرستید، مثل <code>1405/10/20 09:00</code>")
    data = await state.get_data()
    c = Countdown(chat_id=data["chat_id"], title=data["title"], due_at=due, created_by=m.from_user.id)
    session.add(c)
    await session.flush()
    await audit(session, c.chat_id, m.from_user.id, m.from_user.full_name, "cd_new", None, c.title)
    await state.clear()
    text, markup = countdown_view(c)
    await m.answer(f"<b>✅ رویداد ثبت شد</b>\n\n📡 برای نمایش در گروه، «ارسال» یا «ارسال و سنجاق» را بزنید.\n{LINE}\n" + text, reply_markup=markup)


@router.callback_query(Menu.filter(F.a == "cd_post"))
async def cd_post(cb: CallbackQuery, callback_data: Menu, session, bot: Bot):
    d = callback_data
    c = await session.get(Countdown, d.u)
    if not c or c.chat_id != d.c:
        return await cb.answer("پیدا نشد.", show_alert=True)
    text, _ = countdown_text(c)
    try:
        if c.message_id:  # پیام قبلی را پاک کن تا دو نسخه نماند
            try:
                await bot.delete_message(c.chat_id, c.message_id)
            except TelegramAPIError:
                pass
        sent = await bot.send_message(c.chat_id, text)
        if d.v == "1":
            await bot.pin_chat_message(c.chat_id, sent.message_id, disable_notification=True)
    except TelegramAPIError as e:
        return await cb.answer(f"❌ {e.message}"[:190], show_alert=True)
    c.message_id, c.last_text = sent.message_id, text
    await audit(session, c.chat_id, cb.from_user.id, cb.from_user.full_name, "cd_post", None, c.title)
    text2, markup = countdown_view(c)
    await show(cb, text2, markup)
    await cb.answer("📤 ارسال شد.")


@router.callback_query(Menu.filter(F.a == "cd_del"))
async def cd_del(cb: CallbackQuery, callback_data: Menu, session, bot: Bot):
    d = callback_data
    c = await session.get(Countdown, d.u)
    if not c or c.chat_id != d.c:
        return await cb.answer("پیدا نشد.", show_alert=True)
    if d.v != "1":
        return await show(cb, f"<b>🗑 حذف رویداد</b>\n\n«{esc(c.title)}» حذف شود؟", kb(
            [btn("✅ حذف", R, a="cd_del", c=d.c, u=d.u, v="1")], [btn("↩️ انصراف", a="cdv", c=d.c, u=d.u)]))
    if c.message_id:
        try:
            await bot.delete_message(c.chat_id, c.message_id)
        except TelegramAPIError:
            pass
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "cd_del", None, c.title)
    await session.delete(c)
    await session.flush()
    text, markup = await countdowns_view(session, await session.get(Chat, d.c))
    await show(cb, text, markup)
    await cb.answer("🗑 حذف شد.")


# ---------- تولدها ----------
@router.callback_query(Menu.filter(F.a == "bds"))
async def bds(cb: CallbackQuery, callback_data: Menu, session):
    text, markup = await birthdays_view(session, await session.get(Chat, callback_data.c))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "bd_inv"))
async def bd_inv(cb: CallbackQuery, callback_data: Menu, session, bot: Bot):
    d = callback_data
    try:
        sent = await bot.send_message(
            d.c, "🎂 بچه‌ها، تاریخ تولدتان را ثبت کنید تا روز تولدتان در گروه تبریک بگوییم!\n"
                 "دکمهٔ زیر را بزنید و تاریخ شمسی‌تان را بفرستید.", reply_markup=await bd_markup(bot, d.c))
        await bot.pin_chat_message(d.c, sent.message_id, disable_notification=True)
    except TelegramAPIError as e:
        return await cb.answer(f"❌ {e.message}"[:190], show_alert=True)
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "bd_inv")
    await cb.answer("📣 در گروه ارسال و پین شد.", show_alert=True)


# ---------- تنظیمات ----------
@router.callback_query(Menu.filter(F.a == "set"))
async def set_view(cb: CallbackQuery, callback_data: Menu, session):
    text, markup = settings_view(await session.get(Chat, callback_data.c))
    await show(cb, text, markup)
    await cb.answer()


MUTE_OPTIONS = [15, 60, 360, 1440, 10080]


@router.callback_query(Menu.filter(F.a == "setv"))
async def set_value(cb: CallbackQuery, callback_data: Menu, session, settings: Settings):
    d = callback_data
    if not await can_admin(session, d.c, cb.from_user.id, settings.admin_ids):
        return await cb.answer("⛔ فقط استاد می‌تواند تنظیمات را تغییر دهد.", show_alert=True)
    chat = await session.get(Chat, d.c)
    if d.v == "captcha":
        chat.captcha = not chat.captcha
    elif d.v == "links":
        chat.block_links = not chat.block_links
    elif d.v == "fwd":
        chat.block_forwards = not chat.block_forwards
    elif d.v == "warns+":
        chat.max_warns = min(10, chat.max_warns + 1)
    elif d.v == "warns-":
        chat.max_warns = max(1, chat.max_warns - 1)
    elif d.v == "mute":
        i = MUTE_OPTIONS.index(chat.mute_minutes) if chat.mute_minutes in MUTE_OPTIONS else -1
        chat.mute_minutes = MUTE_OPTIONS[(i + 1) % len(MUTE_OPTIONS)]
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "settings", None, d.v)
    text, markup = settings_view(chat)
    await show(cb, text, markup)
    await cb.answer("ذخیره شد ✅")


# ---------- قوانین گروه ----------
def rules_view(chat: Chat):
    c = chat.id
    return (f"<b>📜 قوانین فعلی گروه</b>\n\n{chat.rules or DEFAULT_RULES}\n{LINE}\n"
            "💡 این متن در بخش «قوانین» (دکمهٔ قوانین گروه و منوی ai) نمایش داده می‌شود."), kb(
        [btn("✏️ ویرایش", P, a="rules_edit", c=c)], [btn("↩️ بازگشت به پیش‌فرض", a="rules_reset", c=c)],
        [btn("🔙 تنظیمات", a="set", c=c)])


@router.callback_query(Menu.filter(F.a == "rules"))
async def rules(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = rules_view(await session.get(Chat, callback_data.c))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "rules_edit"))
async def rules_edit(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext, settings: Settings):
    if not await can_admin(session, callback_data.c, cb.from_user.id, settings.admin_ids):
        return await cb.answer("⛔ فقط استاد می‌تواند قوانین را تغییر دهد.", show_alert=True)
    await state.set_state(Form.rules)
    await state.update_data(chat_id=callback_data.c)
    await show(cb, f"<b>✏️ ویرایش قوانین</b>\n\n✍️ متن جدید قوانین را در یک پیام بفرستید.\n💡 هر قانون در یک خط؛ ایموجی و bold مجاز است.",
               kb([btn("❌ لغو", a="rules", c=callback_data.c)]))
    await cb.answer()


@router.message(Form.rules, F.text)
async def rules_msg(m: Message, state: FSMContext, session):
    c = (await state.get_data())["chat_id"]
    chat = await session.get(Chat, c)
    chat.rules = m.html_text[:1500]
    await audit(session, c, m.from_user.id, m.from_user.full_name, "rules")
    await state.clear()
    text, markup = rules_view(chat)
    await m.answer("✅ ذخیره شد.\n\n" + text, reply_markup=markup)


@router.callback_query(Menu.filter(F.a == "rules_reset"))
async def rules_reset(cb: CallbackQuery, callback_data: Menu, session, settings: Settings):
    if not await can_admin(session, callback_data.c, cb.from_user.id, settings.admin_ids):
        return await cb.answer("⛔ فقط استاد می‌تواند قوانین را تغییر دهد.", show_alert=True)
    chat = await session.get(Chat, callback_data.c)
    chat.rules = None
    await audit(session, chat.id, cb.from_user.id, cb.from_user.full_name, "rules", None, "پیش‌فرض")
    text, markup = rules_view(chat)
    await show(cb, text, markup)
    await cb.answer("↩️ به پیش‌فرض برگشت.")


# ---------- برنامهٔ هفتگی ----------
async def schedule_view(s, chat: Chat):
    cid = chat.id
    slots = (await s.scalars(select(ClassSlot).where(ClassSlot.chat_id == cid))).all()
    text = (f"<b>📅 برنامهٔ هفتگی کلاس</b>\n\n"
            "بچه‌ها با نوشتن <code>ai برنامه</code> یا از منوی ai، برنامهٔ امروز، فردا و کل هفته را می‌بینند.\n"
            f"{THIN}\n" + sched.week_text(slots, head=False))
    rows = [[btn("➕ افزودن کلاس", G, a="sch_new", c=cid)], [btn("📥 بارگذاری برنامهٔ کلاس ۱۰۴", P, a="sch_104", c=cid)]]
    if slots:
        rows += [[btn("🗑 حذف کلاس", R, a="sch_del", c=cid), btn("🧹 پاک‌کردن همه", R, a="sch_clr", c=cid)],
                 [btn("📤 ارسال برنامه به گروه", G, a="sch_send", c=cid)]]
    rows.append([btn("🔙 بازگشت", a="grp", c=cid, v="class")])
    return text, kb(*rows)


@router.callback_query(Menu.filter(F.a == "sch"))
async def sch(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    await state.clear()
    text, markup = await schedule_view(session, await session.get(Chat, callback_data.c))
    await show(cb, text, markup)
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "sch_new"))
async def sch_new(cb: CallbackQuery, callback_data: Menu, state: FSMContext):
    await state.clear()
    c = callback_data.c
    days = [btn(name, a="sch_day", c=c, v=str(i)) for i, name in enumerate(sched.DAYS)]
    await show(cb, f"<b>📅 افزودن کلاس</b>\n\nکلاس برای کدام روز هفته است؟ 👇",
               kb(days[:3], days[3:6], days[6:], [btn("❌ لغو", a="sch", c=c)]))
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "sch_day"))
async def sch_day(cb: CallbackQuery, callback_data: Menu, session, state: FSMContext):
    d = callback_data
    if not (d.v.isdigit() and 0 <= int(d.v) <= 6):
        return await cb.answer()
    if await count(session, ClassSlot, ClassSlot.chat_id == d.c) >= sched.MAX_SLOTS:
        return await cb.answer(f"سقف {sched.MAX_SLOTS} کلاس پر شده؛ چند مورد را حذف کنید.", show_alert=True)
    await state.set_state(Form.s_add)
    await state.update_data(chat_id=d.c, day=int(d.v))
    await show(cb, f"<b>📅 کلاس‌های {sched.DAYS[int(d.v)]}</b>\n\n"
                   "✍️ هر کلاس را در یک خط بفرستید (می‌توانید چند خط را یکجا بفرستید):\n\n"
                   f"<code>{sched.EXAMPLE}</code>\n\n"
                   "• جداکننده <code>|</code> یا <code>،</code> است\n"
                   "• به‌جای ساعت، شمارهٔ زنگ را بنویسید؛ درس دو زنگه را مثل <code>3-4</code> بنویسید\n"
                   "• مکان و استاد اختیاری‌اند\n❌ لغو: /cancel",
               kb([btn("❌ لغو", a="sch", c=d.c)]))
    await cb.answer()


@router.message(Form.s_add, F.text)
async def sch_add(m: Message, state: FSMContext, session):
    data = await state.get_data()
    cid, day = data["chat_id"], data["day"]
    ok, errors = sched.parse_slot_lines(m.text)
    room = sched.MAX_SLOTS - await count(session, ClassSlot, ClassSlot.chat_id == cid)
    ok = ok[:max(room, 0)]
    if not ok:
        bad = "\n".join(f"• {esc(e)}" for e in errors[:5]) or f"سقف {sched.MAX_SLOTS} کلاس پر شده است."
        return await m.answer(f"❌ چیزی ثبت نشد:\n{bad}\n\nدوباره بفرستید، مثل:\n<code>{sched.EXAMPLE}</code>\n❌ لغو: /cancel")
    for it in ok:
        session.add(ClassSlot(chat_id=cid, weekday=day, **it))
    await session.flush()
    await audit(session, cid, m.from_user.id, m.from_user.full_name, "sch_add", None, f"{sched.DAYS[day]}: {len(ok)} کلاس")
    await state.clear()
    note = f"✅ {len(ok)} کلاس برای <b>{sched.DAYS[day]}</b> ثبت شد."
    if errors:
        note += "\n⚠️ این خط‌ها رد شدند:\n" + "\n".join(f"• {esc(e)}" for e in errors[:5])
    text, markup = await schedule_view(session, await session.get(Chat, cid))
    await m.answer(f"{note}\n{LINE}\n{text}", reply_markup=markup)


@router.callback_query(Menu.filter(F.a == "sch_del"))
async def sch_del(cb: CallbackQuery, callback_data: Menu, session):
    d = callback_data
    slots = sorted((await session.scalars(select(ClassSlot).where(ClassSlot.chat_id == d.c))).all(),
                   key=lambda x: (x.weekday, x.start_min))
    if not slots:
        return await cb.answer("برنامه‌ای ثبت نشده است.", show_alert=True)
    pages = max(1, -(-len(slots) // PAGE))
    page = min(max(d.p, 0), pages - 1)
    rows = [[btn(f"🗑 {sched.DAYS[x.weekday]} {sched.period_label(x)} · {x.title[:18]}{' 🔁' if x.alt else ''}", a="sch_rm", c=d.c, u=x.id)]
            for x in slots[page * PAGE:(page + 1) * PAGE]]
    if pages > 1:
        rows.append(pager("sch_del", d.c, page, pages))
    rows.append([btn("🔙 بازگشت", a="sch", c=d.c)])
    await show(cb, f"<b>🗑 حذف کلاس</b>\n\nکلاسی را که می‌خواهید حذف شود انتخاب کنید 👇", kb(*rows))
    await cb.answer()


@router.callback_query(Menu.filter(F.a == "sch_rm"))
async def sch_rm(cb: CallbackQuery, callback_data: Menu, session):
    d = callback_data
    x = await session.get(ClassSlot, d.u)
    if not x or x.chat_id != d.c:
        return await cb.answer("پیدا نشد.", show_alert=True)
    if d.v != "1":
        return await show(cb, f"<b>🗑 حذف کلاس</b>\n\n«{esc(x.title)}» ({sched.DAYS[x.weekday]}، {sched.period_label(x)}) حذف شود؟",
                          kb([btn("✅ حذف", R, a="sch_rm", c=d.c, u=d.u, v="1")], [btn("↩️ انصراف", a="sch_del", c=d.c)]))
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "sch_del", None, x.title)
    await session.delete(x)
    await session.flush()
    text, markup = await schedule_view(session, await session.get(Chat, d.c))
    await show(cb, text, markup)
    await cb.answer("🗑 حذف شد.")


@router.callback_query(Menu.filter(F.a == "sch_clr"))
async def sch_clr(cb: CallbackQuery, callback_data: Menu, session):
    d = callback_data
    if d.v != "1":
        return await show(cb, f"<b>🧹 پاک‌کردن برنامه</b>\n\nهمهٔ کلاس‌های برنامهٔ هفتگی حذف شود؟ (مثلاً برای شروع ترم جدید)",
                          kb([btn("✅ بله، همه حذف شود", R, a="sch_clr", c=d.c, v="1")], [btn("↩️ انصراف", a="sch", c=d.c)]))
    await session.execute(delete(ClassSlot).where(ClassSlot.chat_id == d.c))
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "sch_clear", None, "")
    text, markup = await schedule_view(session, await session.get(Chat, d.c))
    await show(cb, text, markup)
    await cb.answer("🧹 برنامه پاک شد.")


@router.callback_query(Menu.filter(F.a == "sch_send"))
async def sch_send(cb: CallbackQuery, callback_data: Menu, session, bot: Bot):
    d = callback_data
    slots = (await session.scalars(select(ClassSlot).where(ClassSlot.chat_id == d.c))).all()
    if not slots:
        return await cb.answer("برنامه‌ای ثبت نشده است.", show_alert=True)
    try:
        await bot.send_message(d.c, sched.week_text(slots))
    except TelegramAPIError as e:
        return await cb.answer(f"❌ {e.message}"[:190], show_alert=True)
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "sch_send", None, "")
    await cb.answer("📤 در گروه ارسال شد.")


@router.callback_query(Menu.filter(F.a == "sch_104"))
async def sch_104(cb: CallbackQuery, callback_data: Menu, session):
    d = callback_data
    if d.v != "1":
        return await show(cb, f"<b>📥 بارگذاری برنامهٔ کلاس ۱۰۴</b>\n\nبرنامهٔ هفتگی ۱۰۴ (دهم کامپیوتر) ثبت شود؟\n"
                              "⚠️ اگر برنامه‌ای از قبل ثبت شده باشد، با این برنامه جایگزین می‌شود.",
                          kb([btn("✅ بله، بارگذاری شود", G, a="sch_104", c=d.c, v="1")], [btn("↩️ انصراف", a="sch", c=d.c)]))
    await session.execute(delete(ClassSlot).where(ClassSlot.chat_id == d.c))
    for it in sched.class104_slots():
        session.add(ClassSlot(chat_id=d.c, **it))
    await session.flush()
    await audit(session, d.c, cb.from_user.id, cb.from_user.full_name, "sch_104", None, "")
    text, markup = await schedule_view(session, await session.get(Chat, d.c))
    await show(cb, text, markup)
    await cb.answer("✅ برنامهٔ ۱۰۴ بارگذاری شد.")
