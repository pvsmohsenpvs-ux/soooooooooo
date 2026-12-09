"""سفارش‌های کانفیگ از دید ادمین: تأیید خواندن و ارسال کانفیگ به خریدار (داخل چت خصوصی ربات)."""
from contextlib import suppress

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from app.shop import ConfigOrder, ShopOrd, admin_markup, admin_text
from app.utils import esc, utcnow

router = Router()
router.message.filter(F.chat.type == "private")


class ShopForm(StatesGroup):
    deliver = State()     # ادمین بعد از «ارسال کانفیگ»، پیام حاوی کانفیگ را می‌فرستد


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
        f"👤 {esc(o.user_name or o.user_id)} · {o.gb} گیگ\n\n"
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
        await bot.send_message(o.user_id, f"📦 <b>کانفیگ شما آماده شد!</b>\n🧾 سفارش شمارهٔ {o.id} · {o.gb} گیگ\n👇")
        await m.copy_to(o.user_id)
    except TelegramAPIError as e:
        return await m.answer(f"❌ ارسال به خریدار نشد (شاید ربات را بلاک کرده یا استارت نکرده).\n"
                              f"({esc(e.message)[:150]})\nدوباره بفرستید یا /cancel بزنید.")
    o.delivered, o.delivered_at = True, utcnow()
    await state.clear()
    await m.answer(f"✅ کانفیگ سفارش #{o.id} برای <b>{esc(o.user_name or o.user_id)}</b> ارسال شد.")
