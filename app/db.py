from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models import Base

engine = None
Session = None

# ستون‌هایی که بعداً اضافه شده‌اند (create_all ستون جدید به جدول موجود اضافه نمی‌کند)
EXTRA_COLUMNS = [
    ("members", "banned", "BOOLEAN DEFAULT FALSE"),
    ("members", "strikes", "INTEGER DEFAULT 0"),
    ("members", "title", "VARCHAR(40)"),
    ("members", "muted_until", "TIMESTAMP"),
    ("chats", "invite_link", "VARCHAR(255)"),
    ("chats", "rules", "TEXT"),
    ("ttt_games", "bot_level", "VARCHAR(8)"),
    ("chats", "sleep_until", "TIMESTAMP"),
    ("class_slots", "alt", "INTEGER DEFAULT 0"),
    ("wallets", "last_daily", "VARCHAR(10)"),
    ("config_orders", "name", "VARCHAR(40)"),
]


def init(url: str) -> None:
    global engine, Session
    engine = create_async_engine(url, pool_pre_ping=True)
    Session = async_sessionmaker(engine, expire_on_commit=False)


def _add_missing(conn) -> None:
    insp = inspect(conn)
    tables = set(insp.get_table_names())
    for table, col, ddl in EXTRA_COLUMNS:
        if table in tables and col not in {c["name"] for c in insp.get_columns(table)}:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}"))


async def create_all() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_add_missing)
