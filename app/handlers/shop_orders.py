"""سفارش‌های کانفیگ از دید ادمین: تأیید خواندن و ارسال کانفیگ به خریدار (داخل چت خصوصی ربات)."""
from contextlib import suppress

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app import shop
from app.coins import get_wallet
from app.handlers.panel import user_chats
from app.models import Chat
from app.services import get_member
from app.shop import ConfigOrder, ShopOrd, ShopU, admin_markup, admin_text
from app.utils import LINE, esc, utcnow

router = Router()
router.message.filter(F.chat.type == "private")


class ShopForm(StatesGroup):
    deliver = State()     # ادمین بعد از «ارسال کانفیگ»، پیام حاوی کانفیگ را می‌فرستد
    gb = State()          # کاربر: حجم دلخواه
    name = State()        # کاربر: اسم کانفیگ
    confirm = State()     # کاربر: منتظر زدن «تأیید و پرداخت»


async def _refresh(cb: CallbackQuery, o: ConfigOrder) -> None:
    with suppress(TelegramAPIError):   # «not modified» هم نادیده گرفته می‌شود
        await cb.message.edit_text(admin_text(o), reply_markup=admin_markup(o))


@router.callback_query(ShopOrd.filter(F.a == "ack"))
async def on_ack(cb: CallbackQuery, callback_data: ShopOrd, session, settings):
    if cb.from_user.id not in settings.admin_ids:
        return await cb.answer("⛔ فقط ادمین می‌تواند تأیید کند.", show_alert=True)
    o = await session.get(ConfigOrder, callback_data.o)
    if o is None:
        return await cb.answer("سفارش پیدا نشد.", show_alert=True)
    if not o.acked:
        o.acked, o.acked_by, o.acked_at = True, cb.from_user.id, utcnow()
    await _refresh(cb, o)
    await cb.answer("✅ تأیید شد؛ پنل مدیریت باز است.")


@router.callback_query(ShopOrd.filter(F.a == "snd"))
async def on_send(cb: CallbackQuery, callback_data: ShopOrd, session, settings, state: FSMContext):
    if cb.from_user.id not in settings.admin_ids:
        return await cb.answer("⛔ فقط ادمین می‌تواند کانفیگ ارسال کند.", show_alert=True)
    o = await session.get(ConfigOrder, callback_data.o)
    if o is None:
        return await cb.answer("سفارش پیدا نشد.", show_alert=True)
    if not o.acked:
        return await cb.answer("اول تأیید خواندن را بزنید.", show_alert=True)
    if o.delivered:
        await _refresh(cb, o)
        return await cb.answer("📦 این سفارش قبلاً ارسال شده است.", show_alert=True)
    await state.set_state(ShopForm.deliver)
    await state.update_data(order_id=o.id)
    await cb.message.answer(
        f"📤 <b>ارسال کانفیگ سفارش #{o.id}</b>\n"
        f"🏷 {esc(o.name) or '—'} · 👤 {esc(o.user_name or o.user_id)} · {o.gb} گیگ\n\n"
        "کانفیگ را همین‌جا بفرستید (متن، عکس یا فایل)؛ عیناً برای خریدار ارسال می‌شود 👇\n"
        "لغو: /cancel",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="❌ لغو", callback_data=ShopOrd(a="x", o=o.id).pack())]]))
    await cb.answer()


@router.callback_query(ShopOrd.filter(F.a == "x"))
async def on_cancel(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    with suppress(TelegramAPIError):
        await cb.message.delete()
    await cb.answer("لغو شد.")


# ---------- فروشگاه در چت خصوصی (کاربران عادی) ----------
def _ub(text: str, style=None, **kw) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=ShopU(**kw).pack(), style=style)


def _mk(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


async def _show(target, text: str, markup=None) -> None:
    if isinstance(target, Message):
        await target.answer(text, reply_markup=markup)
    else:
        with suppress(TelegramAPIError):   # «not modified» هم نادیده گرفته می‌شود
            await target.message.edit_text(text, reply_markup=markup)


async def _balance(session, chat_id: int, user_id: int) -> int:
    return (await get_wallet(session, chat_id, user_id)).coins


async def _home_view(session, user_id: int, chat: Chat):
    multi = len(await user_chats(session, user_id)) > 1
    text = (f"🛍 ❖ <b>فروشگاه ai</b> ❖\n{LINE}\n💬 {esc(chat.title or chat.id)}\n"
            + shop.card(f"🪙 موجودی تو: <b>{shop.fa(await _balance(session, chat.id, user_id))} سکه</b>",
                        f"💰 هر ۱ گیگ کانفیگ: <b>{shop.fa(shop.PRICE_PER_GB)} سکه</b>")
            + "\nیک محصول را انتخاب کن 👇")
    rows = [[_ub("🔐 کانفیگ v2ray", "primary", a="v2", c=chat.id)], [_ub("📦 سفارش‌های من", "success", a="ord")]]
    if multi:
        rows.append([_ub("🔁 تغییر گروه", a="shop")])
    rows.append([_ub("✖️ بستن منو", "danger", a="close")])
    return text, _mk(*rows)


async def _entry(target, session, user_id: int) -> None:
    chats = await user_chats(session, user_id)
    if not chats:
        return await _show(target, "🛍 هنوز در هیچ گروهی ثبت نشده‌ای؛ بعد از اولین پیامت در گروه، فروشگاه برایت باز می‌شود.")
    if len(chats) == 1:
        text, markup = await _home_view(session, user_id, chats[0])
        return await _show(target, text, markup)
    await _show(target, f"🛍 ❖ <b>فروشگاه ai</b> ❖\n{LINE}\nبا سکهٔ کدام گروه خرید می‌کنی؟ 👇",
                _mk(*[[_ub(f"💬 {c.title or c.id}"[:60], "primary", a="home", c=c.id)] for c in chats], [_ub("✖️ بستن منو", "danger", a="close")]))


async def _orders_view(session, user_id: int):
    return shop.orders_text(await shop.user_orders(session, user_id)), _mk(
        [_ub("🔄 بروزرسانی", "primary", a="ord")], [_ub("🛍 فروشگاه", "success", a="shop")],
        [_ub("✖️ بستن منو", "danger", a="close")])


@router.message(F.text == shop.SHOP_BTN)
async def btn_shop(m: Message, session, state: FSMContext):
    await state.clear()
    await _entry(m, session, m.from_user.id)


@router.message(F.text == shop.ORDERS_BTN)
async def btn_orders(m: Message, session, state: FSMContext):
    await state.clear()
    text, markup = await _orders_view(session, m.from_user.id)
    await m.answer(text, reply_markup=markup)


@router.callback_query(ShopU.filter())
async def on_shop(cb: CallbackQuery, callback_data: ShopU, bot: Bot, session, settings, state: FSMContext):
    d, u = callback_data, cb.from_user
    if d.a == "close":
        await state.clear()
        with suppress(TelegramAPIError):
            await cb.message.delete()
        return await cb.answer()
    if d.a == "shop":
        await state.clear()
        await _entry(cb, session, u.id)
        return await cb.answer()
    if d.a == "ord":
        await state.clear()
        text, markup = await _orders_view(session, u.id)
        await _show(cb, text, markup)
        return await cb.answer()
    chat = await session.get(Chat, d.c)
    if not chat or not await get_member(session, chat.id, u.id):
        return await cb.answer("گروه پیدا نشد.", show_alert=True)
    cancel = _mk([_ub("❌ لغو", "danger", a="home", c=chat.id)])
    if d.a == "home":
        await state.clear()
        text, markup = await _home_view(session, u.id, chat)
        await _show(cb, text, markup)
        return await cb.answer()
    if d.a == "v2":
        await state.clear()
        rows = [[_ub(f"📦 {shop.fa(g)} گیگ · {shop.fa(shop.price(g))} سکه", a="pk", c=chat.id, g=g)]
                for g in shop.PACKS]
        rows.append([_ub(f"✏️ حجم دلخواه (حداقل {shop.fa(shop.MIN_GB)} گیگ)", "primary", a="cu", c=chat.id)])
        rows.append([_ub("🔙 بازگشت", a="home", c=chat.id)])
        rows.append([_ub("✖️ بستن منو", "danger", a="close")])
        await _show(cb, f"🔐 ❖ <b>کانفیگ v2ray</b> ❖\n{LINE}\n"
                        + shop.card(f"💰 هر ۱ گیگ: <b>{shop.fa(shop.PRICE_PER_GB)} سکه</b>",
                                    f"🪙 موجودی تو: <b>{shop.fa(await _balance(session, chat.id, u.id))} سکه</b>")
                        + "\nحجم مورد نظر را انتخاب کن 👇", _mk(*rows))
        return await cb.answer()
    if d.a == "pk":
        if not shop.valid_gb(d.g):
            return await cb.answer()
        balance = await _balance(session, chat.id, u.id)
        if balance < shop.price(d.g):
            return await cb.answer(shop.low_coins_text(d.g, balance), show_alert=True)
        await state.set_state(ShopForm.name)
        await state.update_data(chat=chat.id, gb=d.g)
        await _show(cb, shop.name_prompt(d.g), cancel)
        return await cb.answer()
    if d.a == "cu":
        await state.set_state(ShopForm.gb)
        await state.update_data(chat=chat.id)
        await _show(cb, f"✏️ <b>حجم دلخواه</b>\n{LINE}\nحجم را به گیگ بفرست (فقط عدد، حداقل {shop.fa(shop.MIN_GB)}) 👇\n"
                        f"💰 هر ۱ گیگ {shop.fa(shop.PRICE_PER_GB)} سکه", cancel)
        return await cb.answer()
    if d.a == "pay":  # تأیید پرداخت
        data = await state.get_data()
        if (await state.get_state() != ShopForm.confirm.state or data.get("chat") != chat.id
                or data.get("gb") != d.g or not data.get("name")):
            await state.clear()
            return await cb.answer("⌛ مهلت این خرید تمام شد؛ دوباره از فروشگاه شروع کن.", show_alert=True)
        order, err = await shop.purchase(bot, session, chat.id, chat.title, u, d.g, settings.admin_ids,
                                         name=data["name"], notify_user=False)
        if err:
            return await cb.answer(err, show_alert=True)
        await state.clear()
        await _show(cb, "✅ <b>پرداخت انجام شد!</b>\n\n" + shop.user_text(order),
                    _mk([_ub("📦 سفارش‌های من", "success", a="ord")], [_ub("🛍 فروشگاه", a="home", c=chat.id)]))
        return await cb.answer("✅ پرداخت انجام شد.")
    await cb.answer()


def _plain_text(m: Message) -> bool:
    return bool(m.text) and not m.text.startswith("/")


@router.message(ShopForm.gb, _plain_text)
async def on_gb(m: Message, session, state: FSMContext):
    chat_id = (await state.get_data()).get("chat")
    gb = shop.parse_gb(m.text)
    if gb is None or gb < shop.MIN_GB:
        return await m.answer(f"❌ فقط یک عدد بفرست؛ حداقل {shop.fa(shop.MIN_GB)} گیگ. (لغو: /cancel)")
    balance = await _balance(session, chat_id, m.from_user.id)
    if balance < shop.price(gb):
        return await m.answer(shop.low_coins_text(gb, balance) + "\nعدد کمتری بفرست یا /cancel بزن.")
    await state.set_state(ShopForm.name)
    await state.update_data(gb=gb)
    await m.answer(shop.name_prompt(gb), reply_markup=_mk([_ub("❌ لغو", "danger", a="home", c=chat_id)]))


@router.message(ShopForm.name, _plain_text)
async def on_name(m: Message, session, state: FSMContext):
    data = await state.get_data()
    chat_id, gb = data.get("chat"), data.get("gb")
    name = shop.clean_name(m.text)
    if name is None:
        return await m.answer(f"❌ اسم حداکثر {shop.fa(shop.NAME_MAX)} حرف می‌تواند باشد؛ کوتاه‌تر بفرست. (لغو: /cancel)")
    balance = await _balance(session, chat_id, m.from_user.id)
    if balance < shop.price(gb):
        await state.clear()
        return await m.answer(shop.low_coins_text(gb, balance))
    await state.set_state(ShopForm.confirm)
    await state.update_data(name=name)
    await m.answer(shop.confirm_text(gb, balance, name), reply_markup=_mk(
        [_ub("✅ تأیید و پرداخت", "success", a="pay", c=chat_id, g=gb)],
        [_ub("❌ لغو", "danger", a="home", c=chat_id)]))


# دکمه‌های منو و دستورها (/panel ، /cancel و ...) پیش‌تر در panel.router گرفته می‌شوند؛ این‌جا فقط بقیهٔ پیام‌ها می‌رسد
@router.message(ShopForm.deliver, lambda m: not (m.text or "").startswith("/"))
async def on_deliver(m: Message, bot: Bot, session, settings, state: FSMContext):
    if m.from_user.id not in settings.admin_ids:
        return await state.clear()
    o = await session.get(ConfigOrder, (await state.get_data()).get("order_id"))
    if o is None or o.delivered:
        await state.clear()
        return await m.answer("📦 این سفارش دیگر قابل ارسال نیست.")
    try:
        await bot.send_message(o.user_id, f"📦 ❖ <b>کانفیگ شما آماده شد!</b> ❖\n{LINE}\n"
                                       f"{shop.card('🏷 اسم: <b>' + (esc(o.name) or '—') + '</b>', '🧾 سفارش شمارهٔ ' + shop.fa(o.id), '📦 ' + shop.fa(o.gb) + ' گیگ')}\n"
                                       "🟢 وضعیت: <b>تحویل داده شد</b>\n👇")
        await m.copy_to(o.user_id)
    except TelegramAPIError as e:
        return await m.answer(f"❌ ارسال به خریدار نشد (شاید ربات را بلاک کرده یا استارت نکرده).\n"
                              f"({esc(e.message)[:150]})\nدوباره بفرستید یا /cancel بزنید.")
    o.delivered, o.delivered_at = True, utcnow()
    await state.clear()
    await m.answer(f"✅ کانفیگ سفارش #{o.id} برای <b>{esc(o.user_name or o.user_id)}</b> ارسال شد.")
