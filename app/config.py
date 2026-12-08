import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    bot_token: str
    admin_ids: frozenset
    database_url: str
    owner_id: int | None = None          # اولین آیدی در ADMIN_IDS
    owner_birthday: str = ""             # تولد شمسی مالک؛ خودکار ثبت می‌شود
    fixed_ids: frozenset = frozenset()   # آیدی‌های عددیِ اکانت‌های خودِ مالک برای نتیجهٔ ثابت تست‌ها


def load() -> Settings:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN تنظیم نشده است.")
    ordered = [int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x]
    url = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./classbot.db")
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql+asyncpg://", 1)
    elif url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    fixed = frozenset(int(x) for x in os.getenv("FIXED_IDS", "").replace(" ", "").split(",") if x.lstrip("-").isdigit())
    return Settings(token, frozenset(ordered), url,
                    owner_id=ordered[0] if ordered else None,
                    owner_birthday=os.getenv("OWNER_BIRTHDAY", "1389/07/16").strip(),
                    fixed_ids=fixed)
