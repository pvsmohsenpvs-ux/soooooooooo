"""پاسخ‌گویی هوش مصنوعی با Claude API. اگر ANTHROPIC_API_KEY تنظیم نشده باشد غیرفعال است."""
import logging
import os

import aiohttp

log = logging.getLogger(__name__)

API_URL = "https://api.anthropic.com/v1/messages"
MODEL = os.getenv("AI_MODEL", "claude-haiku-5-5")

SYSTEM = (
    "تو «دستیار هوشمند کلاس» داخل یک گروه تلگرامی دانشجویی هستی. "
    "به فارسی، دوستانه، دقیق و خلاصه پاسخ بده (حداکثر حدود ۱۵۰ کلمه، مگر اینکه کد لازم باشد). "
    "اگر مطمئن نیستی صادقانه بگو. به سؤال‌های درسی، برنامه‌نویسی و مسائل عمومی کمک کن. "
    "از محتوای توهین‌آمیز، خطرناک یا نامناسب مؤدبانه خودداری کن. "
    "از فرمت مارک‌داون استفاده نکن؛ متن ساده بنویس."
)


def enabled() -> bool:
    return bool(os.getenv("ANTHROPIC_API_KEY", "").strip())


async def ask(question: str, system: str | None = None, max_tokens: int = 700):
    """متن پاسخ، یا None اگر کلید تنظیم نشده، یا 'ERR' در خطا."""
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not key:
        return None
    payload = {"model": MODEL, "max_tokens": max_tokens, "system": system or SYSTEM,
               "messages": [{"role": "user", "content": question[:1500]}]}
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=45)) as sess:
            async with sess.post(API_URL, json=payload, headers=headers) as r:
                data = await r.json(content_type=None)
                if r.status != 200:
                    log.warning("AI API error %s: %s", r.status, str(data)[:300])
                    return "ERR"
                return "".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text").strip() or "ERR"
    except Exception as e:  # noqa: BLE001
        log.warning("AI request failed: %s", e)
        return "ERR"
