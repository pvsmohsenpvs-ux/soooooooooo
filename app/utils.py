import html
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import jdatetime

TZ = ZoneInfo("Asia/Tehran")
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def esc(s) -> str:
    return html.escape(str(s or ""))


def mention(user_id: int, name: str) -> str:
    return f'<a href="tg://user?id={user_id}">{esc(name)}</a>'


def jfmt(dt) -> str:
    """UTC naive -> تاریخ شمسی به وقت تهران"""
    if not dt:
        return "—"
    local = dt.replace(tzinfo=timezone.utc).astimezone(TZ).replace(tzinfo=None)
    return jdatetime.datetime.fromgregorian(datetime=local).strftime("%Y/%m/%d %H:%M")


def jparse(text: str):
    """'1405/10/05 18:00' یا '1405/10/05' -> UTC naive، یا None"""
    t = (text or "").translate(_DIGITS).strip()
    for fmt, default_end in (("%Y/%m/%d %H:%M", False), ("%Y/%m/%d", True)):
        try:
            j = jdatetime.datetime.strptime(t, fmt)
        except ValueError:
            continue
        g = j.togregorian()
        if default_end:
            g = g.replace(hour=23, minute=59)
        return g.replace(tzinfo=TZ).astimezone(timezone.utc).replace(tzinfo=None)
    return None


def fmt_minutes(n: int) -> str:
    if n < 60:
        return f"{n} دقیقه"
    if n < 1440:
        return f"{n // 60} ساعت"
    return f"{n // 1440} روز"


def fmt_left(td) -> str:
    """زمان باقی‌مانده (بدون تاریخ): «۳ روز و ۴ ساعت»"""
    secs = max(int(td.total_seconds()), 0)
    d, rem = divmod(secs, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return f"{d} روز و {h} ساعت" if h else f"{d} روز"
    if h:
        return f"{h} ساعت و {m} دقیقه" if m else f"{h} ساعت"
    return f"{max(m, 1)} دقیقه"


LINE = "━━━━━━━━━━━━━━━━"


def bar(value: int, total: int, width: int = 10) -> str:
    total = max(total, 1)
    filled = max(0, min(width, round(width * value / total)))
    return "▰" * filled + "▱" * (width - filled)
