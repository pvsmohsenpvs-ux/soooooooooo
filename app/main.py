import asyncio
import logging
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommandScopeAllPrivateChats, BotCommandScopeChat

from sqlalchemy import text

from app import autoclean, config, db, scheduler, shop
from app.features import parse_birthday
from app.handlers import fun, group, iran, panel, shop_orders, ttt
from app.middlewares import DbSession
from app.models import Birthday


async def seed_owner_birthday(settings) -> None:
    """تولد مالک (اولین آیدی در ADMIN_IDS) از OWNER_BIRTHDAY خودکار ثبت می‌شود."""
    parsed = parse_birthday(settings.owner_birthday) if settings.owner_birthday else None
    if not (settings.owner_id and parsed):
        return
    async with db.Session() as s:
        if await s.get(Birthday, settings.owner_id) is None:
            y, mo, d = parsed
            s.add(Birthday(user_id=settings.owner_id, year=y, month=mo, day=d, last_congrats=""))
            await s.commit()


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = config.load()
    db.init(settings.database_url)
    await db.create_all()
    # لینک‌های دعوتِ ذخیره‌شده با ربات قبلی بعد از حذف آن ربات باطل می‌شوند؛ پاک می‌شوند تا دوباره ساخته شوند
    async with db.engine.begin() as conn:
        await conn.execute(text("UPDATE chats SET invite_link = NULL"))
    await seed_owner_birthday(settings)

    bot = Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    bot.session.middleware(autoclean.TrackBotMessages(settings.admin_ids))
    dp = Dispatcher(storage=MemoryStorage())
    dp["settings"] = settings
    dp.update.outer_middleware(DbSession(db.Session))
    buttons = {shop.SHOP_BTN, shop.ORDERS_BTN, panel.COINS_BTN, panel.MYBD_BTN, panel.RULES_BTN, panel.HELP_BTN}
    activity = autoclean.UserActivity(settings.admin_ids, buttons)
    dp.message.outer_middleware(activity)
    dp.callback_query.outer_middleware(activity)
    autoclean.configure(dp.storage, int(settings.bot_token.split(":")[0]))
    dp.include_router(iran.router)
    dp.include_router(ttt.router)
    dp.include_router(panel.router)
    dp.include_router(shop_orders.router)
    dp.include_router(fun.router)
    dp.include_router(group.router)

    # منوی دستورها برای کاربران عادی حذف می‌شود و فقط برای ادمین‌ها نمایش داده می‌شود
    with suppress(TelegramAPIError):
        await bot.delete_my_commands(scope=BotCommandScopeAllPrivateChats())
    for admin_id in settings.admin_ids:
        with suppress(TelegramAPIError):
            await bot.set_my_commands(panel.STAFF_COMMANDS, scope=BotCommandScopeChat(chat_id=admin_id))
    await bot.delete_webhook()
    sched = scheduler.start(bot)
    try:
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        sched.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
