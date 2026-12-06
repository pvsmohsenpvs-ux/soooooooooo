"""بازی دوز دو نفره (داخل چت خصوصی ربات) + نمایش نفرات برتر سکه + ریست ماهانهٔ سکه‌ها."""
import asyncio
import logging
from contextlib import suppress

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy import select

from app import config, db
from app.coins import (ACTIVE, BOT_ID, ENTRY_FEE, PRIZE, START_COINS, CoinMonth, MonthlyReport, TttGame, active_game,
                       bot_play, check_winner, finish_game, get_game, get_wallet, refund_game, reset_coins, top_members)
from app.features import deep_link, jtoday
from app.models import Chat
from app.services import group_link, touch_member
from app.utils import LINE, esc, jfmt, mention, utcnow

log = logging.getLogger(__name__)
router = Router()

OPEN_TIMEOUT = 300    # چالشی که حریف نداشته باشد (ثانیه)
WAIT_TIMEOUT = 300    # مهلت ورود هر دو بازیکن به ربات (ثانیه)
MOVE_TIMEOUT = 180    # مهلت هر حرکت (ثانیه)؛ بعد از آن حریف برنده می‌شود
SYM = {"1": "❌", "2": "⭕"}
CHEAT_TURN = 3   # نوبت حرکت دوم (چیت مالک در بازی با ربات)
MEDALS = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣"]
LEVEL_NAME = {"easy": "😌 راحت", "normal": "🙂 نرمال", "hard": "😈 سخت", "iran": "🇮🇷 ایران مود"}


class Ttt(CallbackData, prefix="ttt"):
    a: str          # join | cancel | mv | x
    g: int = 0      # شمارهٔ بازی
    i: int = 0      # خانهٔ انتخاب‌شده (۰ تا ۸)


async def _delete_later(bot: Bot, chat_id: int, message_id: int, delay: int) -> None:
    await asyncio.sleep(delay)
    with suppress(TelegramAPIError):
        await bot.delete_message(chat_id, message_id)


def _cleanup_group_msg(bot: Bot, g: TttGame) -> None:
    """پیام نتیجه/لغو در گروه بعد از ۵ دقیقه پاک می‌شود."""
    if g.group_msg:
        asyncio.create_task(_delete_later(bot, g.chat_id, g.group_msg, 300))


# ---------- متن‌ها و دکمه‌ها ----------
def board_markup(g: TttGame, back_link=None) -> InlineKeyboardMarkup:
    live = g.status == "play"
    rows = []
    for r in range(3):
        row = []
        for c in range(3):
            i = r * 3 + c
            ch = g.board[i]
            data = Ttt(a="mv", g=g.id, i=i) if (live and ch == ".") else Ttt(a="x")
            row.append(InlineKeyboardButton(text=SYM.get(ch, "⬜"), callback_data=data.pack()))
        rows.append(row)
    if back_link and g.status in ("done", "expired"):  # بعد از پایان بازی: برگشت به گروه
        rows.append([InlineKeyboardButton(text="↩️ بازگشت به گروه", url=back_link)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def private_text(g: TttGame, viewer: int) -> str:
    me = 1 if viewer == g.p1 else 2
    if g.bot_level:
        return _private_text_bot(g)
    head = (f"⭕ <b>بازی دوز</b>\n{LINE}\n❌ {esc(g.p1_name)}\n⭕ {esc(g.p2_name) if g.p2_name else '—'}\n"
            f"💰 جایزهٔ برنده: {PRIZE} سکه\n\n")
    if g.status == "open":
        tail = "⏳ منتظر هستیم یکی از اعضای گروه چالش را قبول کند..."
    elif g.status == "wait":
        tail = "⏳ منتظر ورود حریف به ربات هستیم..."
    elif g.status == "play":
        tail = (("🟢 نوبت توست؛ یک خانه را انتخاب کن." if g.turn == me else "⏳ نوبت حریف است...")
                + f"\n⏱ برای هر حرکت {MOVE_TIMEOUT // 60} دقیقه وقت داری.")
    elif g.status == "done":
        timed_out = g.winner in (1, 2) and check_winner(g.board) != str(g.winner)
        if g.winner == 0:
            tail = f"🤝 مساوی شد؛ سکه‌ات ({ENTRY_FEE}) برگشت."
        elif g.winner == me:
            tail = f"🏆 برنده شدی و {PRIZE} سکه گرفتی!" + (" (حریف وقتش را از دست داد)" if timed_out else "")
        else:
            tail = "⌛ وقتت تمام شد و باختی." if timed_out else "😔 این بار باختی؛ دوباره امتحان کن."
    else:
        tail = "⌛ بازی شروع نشد و لغو شد؛ سکه‌ات برگشت." if g.p2 else "⌛ این چالش لغو شد."
    return head + tail


def _private_text_bot(g: TttGame) -> str:
    head = (f"🤖 <b>بازی دوز با ربات</b>\n{LINE}\n❌ {esc(g.p1_name)}\n⭕ ربات — {LEVEL_NAME[g.bot_level]}\n"
            "🆓 این بازی سکه ندارد.\n\n")
    if g.status == "wait":
        tail = "⏳ بازی آماده است..."
    elif g.status == "play":
        tail = f"🟢 نوبت توست؛ یک خانه را انتخاب کن.\n⏱ برای هر حرکت {MOVE_TIMEOUT // 60} دقیقه وقت داری."
        if g.turn == CHEAT_TURN:
            tail = "😎 یه حرکت دیگه هم بزن!\n" + tail
        if g.bot_level == "iran" and g.board.count("2") > g.board.count("1"):
            tail = "😈 ایران مود: ربات یه حرکت اضافه زد!\n" + tail
    elif g.status == "done":
        timed_out = g.winner == 2 and check_winner(g.board) != "2"
        if g.winner == 0:
            tail = "🤝 مساوی شد!"
        elif g.winner == 1:
            tail = "🏆 از ربات بردی! آفرین 👏"
        else:
            tail = "⌛ وقتت تمام شد و ربات برنده شد." if timed_out else "🤖 ربات برنده شد؛ دوباره امتحان کن 😅"
    else:
        tail = "⌛ بازی شروع نشد و لغو شد."
    return head + tail


def _group_text_bot(g: TttGame) -> str:
    p1 = mention(g.p1, g.p1_name)
    head = f"🤖 <b>بازی دوز با ربات</b>\n{LINE}\n❌ {p1}\n⭕ ربات — {LEVEL_NAME[g.bot_level]}\n\n"
    if g.status == "wait":
        return (head + f"🚀 {p1} دکمهٔ «ورود به بازی» را بزن تا وارد ربات شوی.\n"
                f"⏱ اگر تا {WAIT_TIMEOUT // 60} دقیقه وارد نشوی، بازی لغو می‌شود.")
    if g.status == "play":
        return head + "⚔️ در حال بازی داخل ربات..."
    if g.status == "done":
        res = ("🤝 مساوی شد!" if g.winner == 0 else
               f"🏆 {p1} از ربات برد!" if g.winner == 1 else "🤖 ربات برنده شد!")
        return head + res
    return "⌛ بازی دوز با ربات شروع نشد و لغو شد."


def group_text(g: TttGame) -> str:
    if g.bot_level:
        return _group_text_bot(g)
    p1 = mention(g.p1, g.p1_name)
    p2 = mention(g.p2, g.p2_name) if g.p2 else ""
    if g.status == "open":
        return (f"⭕ <b>چالش دوز</b>\n{LINE}\n{p1} بازی دوز می‌خواهد!\n"
                f"💰 ورود: {ENTRY_FEE} سکه برای هر نفر | جایزهٔ برنده: {PRIZE} سکه\n\n"
                "هر کس می‌خواهد بازی کند، دکمهٔ زیر را بزند 👇")
    if g.status == "wait":
        return (f"🎮 <b>بازی دوز آماده شد</b>\n{LINE}\n❌ {p1}\n⭕ {p2}\n\n"
                f"🚀 حریف پیدا شد! هر دو نفر دکمهٔ «ورود به بازی» را بزنید تا وارد ربات شوید؛ بازی با ورود هر دو شروع می‌شود.\n"
                f"⏱ اگر تا {WAIT_TIMEOUT // 60} دقیقه وارد ربات نشوند، بازی لغو و سکه‌ها برگردانده می‌شود.")
    if g.status == "play":
        return f"🎮 <b>بازی دوز</b>\n{LINE}\n❌ {p1}\n⭕ {p2}\n\n⚔️ در حال بازی داخل ربات..."
    if g.status == "done":
        if g.winner == 0:
            res = "🤝 مساوی شد؛ سکهٔ هر دو نفر برگشت."
        else:
            res = f"🏆 {p1 if g.winner == 1 else p2} برنده شد و {PRIZE} سکه گرفت!"
        return f"🏁 <b>پایان بازی دوز</b>\n{LINE}\n❌ {p1}\n⭕ {p2}\n\n{res}"
    if g.p2:
        return "⌛ بازی دوز شروع نشد و لغو شد؛ سکهٔ هر دو نفر برگشت."
    return "⌛ این چالش دوز لغو شد."


async def group_markup(bot: Bot, g: TttGame):
    if g.status == "open":
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✋ قبول چالش", callback_data=Ttt(a="join", g=g.id).pack()),
            InlineKeyboardButton(text="✖️ لغو", callback_data=Ttt(a="cancel", g=g.id).pack())]])
    if g.status == "wait":  # حریف پیدا شد: هر دو بازیکن با این دکمه وارد ربات می‌شوند
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🎮 ورود به بازی", url=await deep_link(bot, f"ttt_{g.id}"))]])
    return None


async def push(bot: Bot, g: TttGame, session=None) -> None:
    """پیام بازی را برای هر دو بازیکن (چت خصوصی) و پیام گروه به‌روز می‌کند."""
    link = None
    if session is not None and g.status in ("done", "expired"):
        link = await group_link(bot, session, g.chat_id)  # دکمهٔ بازگشت به گروه
    for uid, mid in ((g.p1, g.p1_msg), (g.p2, g.p2_msg)):
        if uid and mid:
            with suppress(TelegramAPIError):
                await bot.edit_message_text(private_text(g, uid), chat_id=uid, message_id=mid,
                                            reply_markup=board_markup(g, link))
    if g.group_msg:
        with suppress(TelegramAPIError):
            await bot.edit_message_text(group_text(g), chat_id=g.chat_id, message_id=g.group_msg,
                                        reply_markup=await group_markup(bot, g))


# ---------- منوی ai داخل گروه ----------
async def challenge(bot: Bot, session, cb: CallbackQuery) -> bool:
    """دکمهٔ «بازی دوز» در منوی بازی‌ها. True یعنی چالش ساخته شد."""
    u, chat_id = cb.from_user, cb.message.chat.id
    await touch_member(session, chat_id, u)
    if await active_game(session, u.id):
        await cb.answer("⭕ همین الان یک بازی دوز باز داری؛ اول آن تمام شود.", show_alert=True)
        return False
    if (await get_wallet(session, chat_id, u.id)).coins < ENTRY_FEE:
        await cb.answer("🪙 سکه‌ات کافی نیست! برای بازی حداقل ۱ سکه لازم است.", show_alert=True)
        return False
    g = TttGame(chat_id=chat_id, p1=u.id, p1_name=u.full_name)
    session.add(g)
    await session.flush()
    sent = await bot.send_message(chat_id, group_text(g), reply_markup=await group_markup(bot, g))
    g.group_msg = sent.message_id
    await cb.answer("⭕ چالش ساخته شد؛ همین‌جا در گروه منتظر حریف بمان 👀")  # تا پیدا شدن حریف در گروه می‌ماند
    return True


async def challenge_bot(bot: Bot, session, cb: CallbackQuery, level: str) -> bool:
    """بازی با ربات در سطح انتخابی؛ بدون سکه. True یعنی بازی ساخته شد."""
    u, chat_id = cb.from_user, cb.message.chat.id
    await touch_member(session, chat_id, u)
    if await active_game(session, u.id):
        await cb.answer("⭕ همین الان یک بازی دوز باز داری؛ اول آن تمام شود.", show_alert=True)
        return False
    g = TttGame(chat_id=chat_id, p1=u.id, p1_name=u.full_name, p2=BOT_ID, status="wait", bot_level=level,
                p2_name=f"ربات ({LEVEL_NAME[level]})")
    session.add(g)
    await session.flush()
    sent = await bot.send_message(chat_id, group_text(g), reply_markup=await group_markup(bot, g))
    g.group_msg = sent.message_id
    await cb.answer("🤖 بازی آماده شد؛ دکمهٔ «🎮 ورود به بازی» را بزن.")
    return True


async def coins_alert(session, chat_id: int, u) -> str:
    """نفرات برتر سکه (پاپ‌آپ)؛ سقف متن پاپ‌آپ تلگرام ۲۰۰ کاراکتر است."""
    await touch_member(session, chat_id, u)
    top = await top_members(session, chat_id, 5)
    lines = [f"{MEDALS[i]} {(m.full_name or '—')[:13]} — {c}" for i, (m, c) in enumerate(top)]
    mine = (await get_wallet(session, chat_id, u.id)).coins
    return ("🪙 نفرات برتر سکه\n" + "\n".join(lines) + f"\n💰 سکهٔ تو: {mine}")[:200]


@router.callback_query(Ttt.filter(F.a == "join"))
async def on_join(cb: CallbackQuery, callback_data: Ttt, bot: Bot, session):
    u = cb.from_user
    g = await get_game(session, callback_data.g, lock=True)
    if not g or g.status != "open" or g.chat_id != cb.message.chat.id:
        return await cb.answer("⌛ این چالش دیگر فعال نیست.", show_alert=True)
    if u.id == g.p1:
        return await cb.answer("😅 با خودت نمی‌توانی بازی کنی؛ منتظر حریف بمان یا چالش را لغو کن.", show_alert=True)
    if await active_game(session, u.id):
        return await cb.answer("⭕ همین الان یک بازی دوز باز داری؛ اول آن تمام شود.", show_alert=True)
    await touch_member(session, g.chat_id, u)
    w1, w2 = await get_wallet(session, g.chat_id, g.p1), await get_wallet(session, g.chat_id, u.id)
    if w2.coins < ENTRY_FEE:
        return await cb.answer("🪙 سکه‌ات کافی نیست! برای بازی حداقل ۱ سکه لازم است.", show_alert=True)
    if w1.coins < ENTRY_FEE:  # سازندهٔ چالش در این فاصله سکه‌اش را خرج کرده
        g.status, g.updated_at = "expired", utcnow()
        await session.flush()
        await push(bot, g, session)
        _cleanup_group_msg(bot, g)
        return await cb.answer("⌛ سازندهٔ چالش دیگر سکه ندارد؛ چالش بسته شد.", show_alert=True)
    w1.coins -= ENTRY_FEE
    w2.coins -= ENTRY_FEE
    g.p2, g.p2_name, g.status, g.updated_at = u.id, u.full_name, "wait", utcnow()
    await session.flush()
    await push(bot, g, session)
    await cb.answer("✅ چالش قبول شد! دکمهٔ «🎮 ورود به بازی» را بزن تا وارد ربات شوی.", show_alert=True)


@router.callback_query(Ttt.filter(F.a == "cancel"))
async def on_cancel(cb: CallbackQuery, callback_data: Ttt, bot: Bot, session):
    g = await get_game(session, callback_data.g, lock=True)
    if not g or g.status != "open":
        return await cb.answer("⌛ این چالش دیگر فعال نیست.", show_alert=True)
    if cb.from_user.id != g.p1:
        return await cb.answer("🔒 فقط کسی که چالش را ساخته می‌تواند آن را لغو کند.", show_alert=True)
    g.status, g.updated_at = "expired", utcnow()
    await session.flush()
    await push(bot, g, session)
    _cleanup_group_msg(bot, g)
    await cb.answer()


# ---------- داخل چت خصوصی ربات ----------
@router.message(F.chat.type == "private", Command("start", magic=F.args.startswith("ttt_")))
async def start_game(m: Message, command: CommandObject, bot: Bot, session):
    try:
        gid = int((command.args or "")[4:])
    except ValueError:
        return await m.answer("❌ لینک بازی معتبر نیست.")
    g = await get_game(session, gid, lock=True)
    if not g or g.status not in ("open", "wait", "play"):
        return await m.answer("⌛ این بازی دیگر فعال نیست.")
    uid = m.from_user.id
    if uid not in (g.p1, g.p2):
        return await m.answer("🚫 تو بازیکن این بازی نیستی.")
    old = g.p1_msg if uid == g.p1 else g.p2_msg
    if old:  # دوباره وارد شده؛ پیام قبلی جایگزین می‌شود
        with suppress(TelegramAPIError):
            await bot.delete_message(uid, old)
    sent = await m.answer(private_text(g, uid), reply_markup=board_markup(g))
    if uid == g.p1:
        g.p1_msg = sent.message_id
    else:
        g.p2_msg = sent.message_id
    if g.status == "wait" and g.p1_msg and (g.bot_level or g.p2_msg):  # هر دو وارد شدند (یا بازی با ربات): شروع
        g.status, g.turn, g.updated_at = "play", 1, utcnow()
        await session.flush()
        await push(bot, g, session)


@router.callback_query(Ttt.filter(F.a == "x"))
async def on_noop(cb: CallbackQuery):
    await cb.answer()


@router.callback_query(Ttt.filter(F.a == "mv"))
async def on_move(cb: CallbackQuery, callback_data: Ttt, bot: Bot, session):
    u = cb.from_user
    g = await get_game(session, callback_data.g, lock=True)
    if not g or g.status != "play":
        return await cb.answer("⌛ این بازی تمام شده است.", show_alert=True)
    if u.id not in (g.p1, g.p2):
        return await cb.answer("🚫 تو بازیکن این بازی نیستی.", show_alert=True)
    me = 1 if u.id == g.p1 else 2
    if g.turn != me and not (g.bot_level and g.turn == CHEAT_TURN):
        return await cb.answer("⏳ نوبت تو نیست!")
    i = callback_data.i
    if not 0 <= i < 9 or g.board[i] != ".":
        return await cb.answer("این خانه پر است!")
    g.board = g.board[:i] + str(me) + g.board[i + 1:]
    res = check_winner(g.board)
    if res is None and g.bot_level and g.turn == 1 and u.id == _owner_id():
        g.turn, g.updated_at = CHEAT_TURN, utcnow()  # چیت مالک: حرکت دوم قبل از نوبت ربات
    else:
        if res is None and g.bot_level:  # نوبت ربات
            g.board, res = bot_play(g.board, g.bot_level)
        if res is None:
            g.turn, g.updated_at = (1 if g.bot_level else 3 - me), utcnow()
    if res is not None:
        await finish_game(session, g, 0 if res == "draw" else int(res))
    await session.flush()
    await push(bot, g, session)
    if g.status == "done":
        _cleanup_group_msg(bot, g)
    await cb.answer()


# ---------- گزارش ماهانهٔ نفر اول سکه‌ها برای ادمین ----------
MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
          "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
REPORT_REMIND_EVERY = 12 * 3600   # تا وقتی تأیید نشده، هر ۱۲ ساعت یادآوری
REPORT_MAX_SENDS = 10


class MonthAck(CallbackData, prefix="mack"):
    r: int      # شمارهٔ گزارش


def _owner_id():
    return config.load().owner_id


def _admin_ids() -> list:
    return sorted(config.load().admin_ids)


def month_label(ym: str) -> str:
    try:
        y, m = ym.split("/")
        return f"{MONTHS[int(m) - 1]} {y}"
    except (ValueError, IndexError):
        return ym


def report_summary(chat, ym: str, top: list) -> str:
    w, wc = top[0]
    uname = f" (@{esc(w.username)})" if w.username else ""
    others = "\n".join(f"{MEDALS[i]} {esc(m.full_name or m.user_id)} — <b>{c}</b> سکه"
                       for i, (m, c) in enumerate(top[:3]))
    return (f"🏆 ❖ <b>گزارش ماهانهٔ بازی دوز</b> ❖\n✦━━━━━━━━━━━━━━━━✦\n"
            f"💬 گروه: <b>{esc(chat.title)}</b>\n🗓 ماه: <b>{month_label(ym)}</b>\n\n"
            f"🥇 <b>نفر اول سکه‌ها</b>\n"
            f"▸ 👤 {mention(w.user_id, w.full_name or str(w.user_id))}{uname}\n"
            f"▸ 🆔 <code>{w.user_id}</code>\n"
            f"▸ 🪙 سکه: <b>{wc}</b>\n\n"
            f"📊 <b>سه نفر برتر</b>\n{others}\n"
            f"✦━━━━━━━━━━━━━━━━✦\n"
            f"🎁 یادآوری: برای نفر اول جایزه (۱۰ گیگ کانفیگ) ثبت کن.\n"
            f"👇 بعد از خواندن، دکمهٔ تأیید را بزن تا یادآوری‌ها متوقف شود.")


def report_markup(report_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ خواندم و تأیید می‌کنم", callback_data=MonthAck(r=report_id).pack())]])


async def send_report(bot: Bot, r: MonthlyReport, reminder: bool = False) -> None:
    text = (("🔔 <b>یادآوری:</b> این گزارش هنوز تأیید نشده است.\n\n" if reminder else "") + r.summary)
    for admin_id in _admin_ids():
        try:
            await bot.send_message(admin_id, text, reply_markup=report_markup(r.id))
        except TelegramAPIError as e:
            log.warning("monthly report to admin %s failed: %s", admin_id, e)


@router.callback_query(MonthAck.filter())
async def on_report_ack(cb: CallbackQuery, callback_data: MonthAck, session):
    if cb.from_user.id not in _admin_ids():
        return await cb.answer("⛔ فقط ادمین می‌تواند این گزارش را تأیید کند.", show_alert=True)
    r = await session.get(MonthlyReport, callback_data.r)
    if r is None:
        return await cb.answer("گزارش پیدا نشد.", show_alert=True)
    if not r.acked:
        r.acked, r.acked_by, r.acked_at = True, cb.from_user.id, utcnow()
    with suppress(TelegramAPIError):
        await cb.message.edit_text(f"{r.summary}\n\n✅ <b>خواندن تأیید شد</b> — {jfmt(r.acked_at)}", reply_markup=None)
    await cb.answer("✅ تأیید شد؛ یادآوری‌ها متوقف شد.")


async def remind_reports(bot: Bot) -> None:
    """گزارش‌های تأییدنشده هر ۱۲ ساعت دوباره برای ادمین فرستاده می‌شوند (حداکثر ۱۰ بار)."""
    now = utcnow()
    async with db.Session() as s:
        rows = (await s.scalars(select(MonthlyReport).where(
            MonthlyReport.acked.is_(False), MonthlyReport.sends < REPORT_MAX_SENDS))).all()
        for r in rows:
            if (now - r.last_sent).total_seconds() < REPORT_REMIND_EVERY:
                continue
            r.sends, r.last_sent = r.sends + 1, now
            await send_report(bot, r, reminder=True)
        await s.commit()


# ---------- کارهای زمان‌بندی‌شده (از scheduler.py صدا زده می‌شوند) ----------
async def check_games(bot: Bot) -> None:
    """چالش بی‌حریف و بازی شروع‌نشده لغو (و سکه‌ها برگردانده) می‌شود؛ کسی که حرکت نکند می‌بازد."""
    now = utcnow()
    changed = []
    async with db.Session() as s:
        rows = (await s.scalars(select(TttGame).where(TttGame.status.in_(ACTIVE)).with_for_update())).all()
        for g in rows:
            age = (now - g.updated_at).total_seconds()
            if g.status == "open" and age > OPEN_TIMEOUT:
                await refund_game(s, g)
            elif g.status == "wait" and age > WAIT_TIMEOUT:
                await refund_game(s, g)
            elif g.status == "play" and age > MOVE_TIMEOUT:
                await finish_game(s, g, 2 if g.bot_level else 3 - g.turn)  # کسی که نوبتش بود حرکت نکرد
            else:
                continue
            changed.append(g)
        await s.commit()
    async with db.Session() as s2:
        for g in changed:
            await push(bot, g, s2)
            _cleanup_group_msg(bot, g)
        await s2.commit()


async def monthly_reset(bot: Bot) -> None:
    """با شروع ماه شمسی جدید: نفرات برتر ماه قبل در گروه اعلام و سکهٔ همه دوباره ۱۰ می‌شود."""
    t = jtoday()
    ym = f"{t.year}/{t.month:02d}"
    async with db.Session() as s:
        for chat in (await s.scalars(select(Chat))).all():
            cm = await s.get(CoinMonth, chat.id)
            if cm is None:
                s.add(CoinMonth(chat_id=chat.id, ym=ym))
                continue
            if cm.ym == ym:
                continue
            top = await top_members(s, chat.id, 5)
            report = None
            if top and top[0][1] > START_COINS:  # نفر اولی که واقعاً سکه‌ای بیشتر از سکهٔ اولیه گرفته
                w, wc = top[0]
                report = MonthlyReport(chat_id=chat.id, ym=cm.ym, winner_id=w.user_id, coins=wc,
                                       winner_name=(w.full_name or str(w.user_id))[:255],
                                       summary=report_summary(chat, cm.ym, top), last_sent=utcnow(), sends=1)
                s.add(report)
            await reset_coins(s, chat.id)
            cm.ym = ym
            await s.commit()  # اول ثبت می‌شود تا اگر ارسال پیام خطا داد، ریست تکرار نشود
            if report:
                await send_report(bot, report)  # پیام به پنل ادمین + دریافت تأیید خواندن
            lines = [f"{MEDALS[i]} {mention(m.user_id, m.full_name or str(m.user_id))} — {c} سکه"
                     for i, (m, c) in enumerate(top)]
            if not lines:
                continue
            text = (f"🏆 <b>پایان ماه؛ نفرات برتر سکه</b>\n{LINE}\n" + "\n".join(lines)
                    + f"\n\n🔄 سکهٔ همه دوباره به {START_COINS} رسید؛ ماه جدید مبارک!")
            try:
                await bot.send_message(chat.id, text)
            except TelegramAPIError as e:
                log.warning("monthly coins announce failed chat %s: %s", chat.id, e)
        await s.commit()
