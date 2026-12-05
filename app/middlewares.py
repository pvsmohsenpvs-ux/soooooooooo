from aiogram import BaseMiddleware


class DbSession(BaseMiddleware):
    def __init__(self, maker):
        self.maker = maker

    async def __call__(self, handler, event, data):
        async with self.maker() as session:
            data["session"] = session
            try:
                result = await handler(event, data)
                await session.commit()
                return result
            except Exception:
                await session.rollback()
                raise
