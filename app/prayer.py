"""اوقات شرعی به افق شهرها (Aladhan؛ بدون کلید؛ روش مؤسسهٔ ژئوفیزیک دانشگاه تهران، همان تقویم‌های رسمی ایران).
اوقات هر شهر برای هر روز فقط یک بار گرفته و تا آخر همان روز کش می‌شود."""
import logging
import re
from datetime import datetime, timedelta

import aiohttp
import jdatetime

from app.utils import LINE, TZ
from app.weather import CITIES, fa

log = logging.getLogger(__name__)

URL = "https://api.aladhan.com/v1/timings/{day}"
METHOD = 7   # Institute of Geophysics, University of Tehran

_cache: dict = {}   # (اندیس شهر، تاریخ) -> {نام وقت: "HH:MM"}

# (کلید Aladhan، ایموجی، عنوان، توضیح کوتاه)
TIMES = [("Fajr", "🌙", "اذان صبح", "شروع نماز صبح"),
         ("Sunrise", "🌅", "طلوع آفتاب", "پایان وقت نماز صبح"),
         ("Dhuhr", "☀️", "اذان ظهر", "شروع نماز ظهر و عصر"),
         ("Sunset", "🌇", "غروب آفتاب", "غروب خورشید"),
         ("Maghrib", "🌃", "اذان مغرب", "شروع نماز مغرب و عشا"),
         ("Midnight", "🌌", "نیمه‌شب شرعی", "پایان وقت نماز مغرب و عشا")]

_MONTHS = ["فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
           "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند"]
_DAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]   # datetime.weekday()


async def _timings(idx: int, day) -> dict | None:
    key = (idx, day.isoformat())
    if key in _cache:
        return _cache[key]
    _, lat, lon = CITIES[idx]
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as s:
            async with s.get(URL.format(day=day.strftime("%d-%m-%Y")),
                             params={"latitude": lat, "longitude": lon, "method": METHOD,
                                     "timezonestring": "Asia/Tehran"}) as r:
                if r.status != 200:
                    log.warning("aladhan HTTP %s", r.status)
                    return None
                data = (await r.json()).get("data", {}).get("timings", {})
    except Exception as e:  # noqa: BLE001
        log.warning("aladhan failed: %s", e)
        return None
    out = {}
    for k, *_ in TIMES:
        m = re.search(r"(\d{1,2}):(\d{2})", str(data.get(k, "")))
        if m:
            out[k] = f"{int(m.group(1)):02d}:{m.group(2)}"
    if len(out) < len(TIMES):
        return None
    if len(_cache) > 300:
        _cache.clear()
    _cache[key] = out
    return out


def _at(day, hhmm: str) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, h, m)


def _when(day, k: str, t: dict) -> datetime:
    """زمان کامل یک وقت؛ نیمه‌شب شرعی اگر بعد از ۰۰:۰۰ باشد مال شبِ همین روز (فردایش) است."""
    dt = _at(day, t[k])
    return dt + timedelta(days=1) if k == "Midnight" and t[k] < t["Fajr"] else dt


def _left(delta: timedelta) -> str:
    mins = max(1, int(delta.total_seconds() // 60))
    h, m = divmod(mins, 60)
    if h and m:
        return f"{fa(h)} ساعت و {fa(m)} دقیقه"
    return f"{fa(h)} ساعت" if h else f"{fa(m)} دقیقه"


async def city_text(idx: int) -> str:
    if not 0 <= idx < len(CITIES):
        return "⚠️ شهر پیدا نشد."
    now = datetime.now(TZ).replace(tzinfo=None)
    today = now.date()
    t = await _timings(idx, today)
    if not t:
        return "⚠️ الان نتونستم اوقات شرعی رو بگیرم؛ چند دقیقهٔ دیگه دوباره امتحان کن."

    # وقت بعدی: اولین وقتی که هنوز نرسیده؛ اگر همه گذشته، اذان صبح فردا
    nxt_key, nxt_at = None, None
    for k, *_ in TIMES:
        if _when(today, k, t) > now:
            nxt_key, nxt_at = k, _when(today, k, t)
            break
    tomorrow_fajr = None
    if nxt_key is None:
        tm = await _timings(idx, today + timedelta(days=1))
        if tm:
            nxt_key, nxt_at = "Fajr", _at(today + timedelta(days=1), tm["Fajr"])
            tomorrow_fajr = tm["Fajr"]

    rows = []
    for k, em, title, hint in TIMES:
        clock = fa(t[k])
        if k == nxt_key and tomorrow_fajr is None:
            rows.append(f"🔔 <b>{title}</b>  ◂  <b>{clock}</b>\n      <i>⏳ {_left(nxt_at - now)} دیگه · {hint}</i>")
        elif _when(today, k, t) <= now:
            rows.append(f"✅ {title}  ◂  {clock}")
        else:
            rows.append(f"{em} <b>{title}</b>  ◂  <b>{clock}</b>")

    j = jdatetime.date.fromgregorian(date=today)
    date_line = f"📅 {_DAYS[today.weekday()]} {fa(j.day)} {_MONTHS[j.month - 1]} {fa(j.year)}"
    if nxt_key is None:
        banner = "🌙 <b>وقت‌های امروز تموم شد.</b>"
    elif tomorrow_fajr is not None:
        banner = (f"🔔 <b>وقت بعدی: اذان صبح فردا</b> ◂ <b>{fa(tomorrow_fajr)}</b>\n"
                  f"⏳ <i>{_left(nxt_at - now)} دیگه</i>")
    else:
        title = next(x[2] for x in TIMES if x[0] == nxt_key)
        banner = f"🔔 <b>وقت بعدی: {title}</b> ◂ <b>{fa(t[nxt_key])}</b>\n⏳ <i>{_left(nxt_at - now)} دیگه</i>"

    legend = "✅ گذشته   🔔 وقت بعدی"
    foot = "🤲 <i>طاعات و عبادات قبول</i>\n🕐 <i>به افق شهر · مرجع: مؤسسهٔ ژئوفیزیک دانشگاه تهران</i>"
    return (f"🕌 <b>اوقات شرعی {CITIES[idx][0]}</b>\n{LINE}\n{date_line}\n\n"
            f"{banner}\n\n<blockquote>" + "\n".join(rows) + f"</blockquote>\n<i>{legend}</i>\n{LINE}\n{foot}")
