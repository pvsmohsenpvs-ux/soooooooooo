"""هواشناسی و آلودگی هوا (Open-Meteo؛ بدون کلید). نتیجهٔ هر شهر چند دقیقه کش می‌شود."""
import logging
import time
from datetime import date

import aiohttp

from app.utils import LINE

log = logging.getLogger(__name__)

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
CACHE_TTL = 900  # ثانیه

# (اسم شهر، عرض جغرافیایی، طول جغرافیایی)
CITIES = [("تهران", 35.69, 51.39), ("مشهد", 36.30, 59.60), ("اصفهان", 32.65, 51.67),
          ("شیراز", 29.59, 52.58), ("تبریز", 38.08, 46.29), ("کرج", 35.84, 50.94),
          ("اهواز", 31.32, 48.67), ("قم", 34.64, 50.88), ("کرمانشاه", 34.31, 47.07),
          ("رشت", 37.28, 49.58), ("ارومیه", 37.55, 45.08), ("یزد", 31.90, 54.37),
          ("کرمان", 30.28, 57.08), ("بندرعباس", 27.19, 56.27), ("همدان", 34.80, 48.51)]

_cache: dict = {}   # اندیس شهر -> {"t": زمان, "text": متن}

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
_DAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه"]  # date.weekday(): دوشنبه = ۰

# کد وضعیت هوا (WMO) -> (ایموجی روز، ایموجی شب، توضیح)
_CODES = {0: ("☀️", "🌙", "صاف"), 1: ("🌤", "🌙", "عمدتاً صاف"), 2: ("⛅", "☁️", "نیمه‌ابری"), 3: ("☁️", "☁️", "ابری"),
          45: ("🌫", "🌫", "مه"), 48: ("🌫", "🌫", "مه یخ‌زده"),
          51: ("🌦", "🌧", "نم‌نم باران"), 53: ("🌦", "🌧", "نم‌نم باران"), 55: ("🌧", "🌧", "نم‌نم باران شدید"),
          56: ("🌧", "🌧", "نم‌نم یخ‌زده"), 57: ("🌧", "🌧", "نم‌نم یخ‌زده"),
          61: ("🌦", "🌧", "باران ضعیف"), 63: ("🌧", "🌧", "باران"), 65: ("🌧", "🌧", "باران شدید"),
          66: ("🌧", "🌧", "باران یخ‌زده"), 67: ("🌧", "🌧", "باران یخ‌زدهٔ شدید"),
          71: ("🌨", "🌨", "برف ضعیف"), 73: ("❄️", "❄️", "برف"), 75: ("❄️", "❄️", "برف شدید"), 77: ("🌨", "🌨", "دانه برف"),
          80: ("🌦", "🌧", "رگبار ضعیف"), 81: ("🌧", "🌧", "رگبار"), 82: ("⛈", "⛈", "رگبار شدید"),
          85: ("🌨", "🌨", "رگبار برف"), 86: ("❄️", "❄️", "رگبار برف شدید"),
          95: ("⛈", "⛈", "رعد و برق"), 96: ("⛈", "⛈", "رعد و برق و تگرگ"), 99: ("⛈", "⛈", "رعد و برق و تگرگ شدید")}


def fa(x) -> str:
    return str(x).translate(_FA_DIGITS)


def _num(v, nd: int = 0) -> str:
    s = f"{v:.{nd}f}"
    return fa(s[1:] if s in ("-0", "-0.0") else s).replace("-", "\u2212")   # علامت منفی واقعی


def _wx(code, is_day=1):
    d, n, txt = _CODES.get(code, ("🌡", "🌡", "نامشخص"))
    return (d if is_day else n), txt


def _aqi_level(aqi: float):
    """شاخص کیفیت هوا (US AQI) -> (ایموجی رنگ، توضیح)."""
    if aqi <= 50:
        return "🟢", "پاک و سالم"
    if aqi <= 100:
        return "🟡", "قابل قبول"
    if aqi <= 150:
        return "🟠", "ناسالم برای گروه‌های حساس"
    if aqi <= 200:
        return "🔴", "ناسالم"
    if aqi <= 300:
        return "🟣", "بسیار ناسالم"
    return "🟤", "خطرناک"


async def _get(url: str, params: dict):
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as s:
            async with s.get(url, params=params) as r:
                if r.status != 200:
                    log.warning("open-meteo %s: %s", url, r.status)
                    return None
                return await r.json()
    except Exception as e:  # noqa: BLE001
        log.warning("open-meteo failed: %s", e)
        return None


def _gauge(aqi: float) -> str:
    """نوار ۱۰ تکه‌ای برای شاخص کیفیت هوا (۰ تا ۳۰۰+)."""
    n = max(1, min(10, -(-int(aqi) // 30)))
    return "▰" * n + "▱" * (10 - n)


def build_text(name: str, w: dict, air: dict | None) -> str:
    cur, daily = w["current"], w["daily"]
    icon, desc = _wx(cur.get("weather_code"), cur.get("is_day", 1))

    now = "\n".join([
        f"{icon} <b>{desc}</b>",
        f"🌡 دما: <b>{_num(cur['temperature_2m'])}°</b>  (حس واقعی {_num(cur['apparent_temperature'])}°)",
        f"💧 رطوبت: <b>{_num(cur['relative_humidity_2m'])}٪</b>",
        f"💨 سرعت باد: <b>{_num(cur['wind_speed_10m'])}</b> کیلومتر بر ساعت"])

    aq = (air or {}).get("current") or {}
    if aq.get("us_aqi") is not None:
        em, label = _aqi_level(aq["us_aqi"])
        rows = [f"{em} <b>{label}</b>",
                f"📊 شاخص کیفیت هوا: <b>{_num(aq['us_aqi'])}</b>",
                _gauge(aq["us_aqi"])]
        if aq.get("pm2_5") is not None:
            rows.append(f"🔬 ذرات PM2.5: <b>{_num(aq['pm2_5'])}</b> میکروگرم")
        if aq.get("pm10") is not None:
            rows.append(f"🔬 ذرات PM10: <b>{_num(aq['pm10'])}</b> میکروگرم")
        air_txt = "\n".join(rows)
    else:
        air_txt = "فعلاً اطلاعات آلودگی این شهر در دسترس نیست."

    days = []
    for i in range(1, min(4, len(daily["time"]))):
        d = date.fromisoformat(daily["time"][i])
        day = "فردا" if i == 1 else _DAYS[d.weekday()]
        ic, txt = _wx(daily["weather_code"][i])
        rain = daily.get("precipitation_probability_max", [None] * 9)[i]
        rain_s = f"  ·  🌧 بارش {_num(rain)}٪" if rain is not None else ""
        days.append(f"{ic} <b>{day}</b> · {txt}\n"
                    f"      🔺 بیشینه {_num(daily['temperature_2m_max'][i])}°   🔻 کمینه {_num(daily['temperature_2m_min'][i])}°{rain_s}")

    foot = '🕐 <i>بروزرسانی هر ۱۵ دقیقه</i> · <a href="https://open-meteo.com/">Open-Meteo</a>'
    return (f"🌤 <b>هواشناسی {name}</b>\n{LINE}\n\n"
            f"<b>🌡 هوای الان</b>\n<blockquote>{now}</blockquote>\n"
            f"<b>😷 آلودگی هوا</b>\n<blockquote>{air_txt}</blockquote>\n"
            f"<b>📅 پیش‌بینی ۳ روز آینده</b>\n<blockquote>" + "\n\n".join(days) + f"</blockquote>\n{LINE}\n{foot}")


async def _load(idx: int):
    """(داده‌ی هوا، داده‌ی آلودگی) یک شهر با کش ۱۵ دقیقه‌ای؛ None اگر دریافت نشد و کشی هم نیست."""
    c = _cache.get(idx)
    if c and time.monotonic() - c["t"] < CACHE_TTL:
        return c["w"], c["air"]
    _, lat, lon = CITIES[idx]
    w = await _get(WEATHER_URL, {
        "latitude": lat, "longitude": lon, "timezone": "Asia/Tehran", "forecast_days": 4,
        "current": "temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code,is_day",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
    if not w or "current" not in w:
        return (c["w"], c["air"]) if c else None
    air = await _get(AIR_URL, {"latitude": lat, "longitude": lon, "timezone": "Asia/Tehran",
                               "current": "us_aqi,pm2_5,pm10"})
    _cache[idx] = {"t": time.monotonic(), "w": w, "air": air}
    return w, air


async def city_text(idx: int) -> str:
    if not 0 <= idx < len(CITIES):
        return "⚠️ شهر پیدا نشد."
    data = await _load(idx)
    if not data:
        return "⚠️ الان نتونستم هواشناسی رو بگیرم؛ چند دقیقهٔ دیگه دوباره امتحان کن."
    return build_text(CITIES[idx][0], *data)


def city_index(name: str) -> int:
    """اندیس شهر از روی اسمش؛ پیش‌فرض تهران."""
    name = (name or "").strip()
    return next((i for i, c in enumerate(CITIES) if c[0] == name), 0)


async def brief(idx: int) -> str | None:
    """خلاصهٔ کوتاه هوا و آلودگی برای گزارش صبحگاهی؛ None اگر داده نبود."""
    data = await _load(idx)
    if not data:
        return None
    w, air = data
    cur, daily = w["current"], w["daily"]
    icon, desc = _wx(cur.get("weather_code"), cur.get("is_day", 1))
    rain = daily.get("precipitation_probability_max", [None])[0]
    rain_s = f"  ·  🌧 بارش {_num(rain)}٪" if rain is not None else ""
    lines = [f"{icon} <b>{desc}</b>  ·  🌡 الان <b>{_num(cur['temperature_2m'])}°</b>",
             f"🔺 بیشینهٔ امروز {_num(daily['temperature_2m_max'][0])}°   🔻 کمینه {_num(daily['temperature_2m_min'][0])}°{rain_s}"]
    aq = (air or {}).get("current") or {}
    if aq.get("us_aqi") is not None:
        em, label = _aqi_level(aq["us_aqi"])
        lines.append(f"😷 آلودگی: {em} <b>{label}</b> (شاخص {_num(aq['us_aqi'])})")
    return "\n".join(lines)
