"""بازی‌های ایرانی (و هر لیگ دلخواه) از API-Football؛ پلن رایگان ۱۰۰ درخواست در روز.

متغیرهای محیطی:
  APIFOOTBALL_KEY   کلید api-football.com (فقط در Railway Variables؛ در کد ننویس)
  IRAN_LEAGUES      شناسهٔ لیگ‌ها با کاما؛ پیش‌فرض 290 (لیگ برتر) ، 495 (جام حذفی) ، 905 (سوپرجام)
                    لیگ آزادگان 291 است.
چون سقف روزانه کم است، یک درخواست برای «همهٔ بازی‌های امروز» زده و کش می‌شود:
۳ دقیقه وقتی بازی زنده هست و ۱۵ دقیقه در غیر این صورت.
"""
import logging
import os
import time
from datetime import datetime, timedelta

import aiohttp

from app import fa_football as fa
from app.utils import TZ

log = logging.getLogger(__name__)
URL = "https://v3.football.api-sports.io/fixtures"
LIVE_TTL, IDLE_TTL, MIN_REMAINING = 180, 900, 5
LIVE = {"1H", "2H", "ET", "BT", "P", "LIVE", "INT"}
DONE = {"FT", "AET", "PEN"}
_cache: dict = {}
_remaining: int | None = None

# اسم فارسی تیم‌های پرطرفدار (ترتیب مهم است: اسم‌های خاص‌تر اول)
FA = [("esteghlal khuzestan", "استقلال خوزستان"), ("esteghlal", "استقلال"), ("persepolis", "پرسپولیس"),
      ("sepahan", "سپاهان"), ("tractor", "تراکتور"), ("foolad", "فولاد"), ("gol gohar", "گل‌گهر"),
      ("zob ahan", "ذوب‌آهن"), ("malavan", "ملوان"), ("nassaji", "نساجی"), ("havadar", "هوادار"),
      ("paykan", "پیکان"), ("aluminium", "آلومینیوم اراک"), ("mes rafsanjan", "مس رفسنجان"),
      ("mes shahr", "مس شهر بابک"), ("shams azar", "شمس‌آذر"), ("kheybar", "خیبر خرم‌آباد"),
      ("fajr", "فجر سپاسی")]


def enabled() -> bool:
    return bool(os.getenv("APIFOOTBALL_KEY", "").strip())


def _leagues() -> set:
    raw = os.getenv("IRAN_LEAGUES", "290,495,905")
    return {int(x) for x in raw.replace(" ", "").split(",") if x.isdigit()}


def _fa(name: str) -> str:
    low = (name or "").lower()
    for k, v in FA:
        if k in low:
            return v
    return fa.team_fa(name)


def parse(data: dict, leagues: set) -> list:
    out = []
    for it in data.get("response", []):
        if it["league"]["id"] not in leagues:
            continue
        st = it["fixture"]["status"]
        out.append({"id": it["fixture"]["id"], "ts": it["fixture"]["timestamp"], "league": fa.LEAGUE_IDS.get(it["league"]["id"], it["league"]["name"]),
                    "home": _fa(it["teams"]["home"]["name"]), "away": _fa(it["teams"]["away"]["name"]),
                    "hg": it["goals"]["home"], "ag": it["goals"]["away"],
                    "status": st.get("short") or "NS", "elapsed": st.get("elapsed"), "extra": st.get("extra")})
    out.sort(key=lambda m: m["ts"])
    return out


async def _fetch(day: str):
    global _remaining
    key = os.getenv("APIFOOTBALL_KEY", "").strip()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as sess:
            async with sess.get(URL, params={"date": day, "timezone": "Asia/Tehran"},
                                headers={"x-apisports-key": key}) as r:
                rem = r.headers.get("x-ratelimit-requests-remaining")
                if rem and rem.isdigit():
                    _remaining = int(rem)
                data = await r.json()
                if r.status != 200 or data.get("errors"):
                    log.warning("api-football %s: %s", r.status, str(data.get("errors"))[:300])
                    return None
                return parse(data, _leagues())
    except Exception as e:  # noqa: BLE001
        log.warning("api-football failed: %s", e)
        return None


async def today():
    """بازی‌های امروزِ لیگ‌های انتخاب‌شده؛ None اگر دریافت نشد و کشی هم نیست."""
    day = datetime.now(TZ).date().isoformat()
    c = _cache.get("c")
    if c and c["day"] == day:
        ttl = LIVE_TTL if any(m["status"] in LIVE for m in c["items"]) else IDLE_TTL
        if time.monotonic() - c["t"] < ttl:
            return c["items"]
        if _remaining is not None and _remaining <= MIN_REMAINING:
            return c["items"]          # سهمیهٔ امروز تمام می‌شود؛ از کش استفاده می‌کنیم
    elif _remaining is not None and _remaining <= MIN_REMAINING:
        return None
    items = await _fetch(day)
    now_ = datetime.now(TZ)
    if items is not None and now_.hour < 4:   # بازی‌های شب قبل که بعد از نیمه‌شب هنوز ادامه دارند
        prev = await _fetch((now_ - timedelta(days=1)).date().isoformat())
        items = sorted(items + [m for m in prev or [] if m["status"] in LIVE or m["ts"] >= time.time() - 4 * 3600
                                  or (now_.hour < fa.CARRY_UNTIL_HOUR and m["status"] in DONE)],
                       key=lambda m: m["ts"])
    if items is None:
        return c["items"] if c and c["day"] == day else None
    _cache["c"] = {"day": day, "t": time.monotonic(), "items": items, "at": datetime.now(TZ)}
    return items


async def get(fid: int):
    items = await today()
    return next((m for m in items or [] if m["id"] == fid), None)


def _hm(m: dict) -> str:
    return datetime.fromtimestamp(m["ts"], TZ).strftime("%H:%M")


def _kind(st: str) -> str:
    return "live" if st in LIVE else "ht" if st == "HT" else "ft" if st in DONE else "ns" if st in ("NS", "TBD") else "other"


def button_label(m: dict) -> str:
    mn = fa.minute_text(m.get("elapsed"), m.get("extra")) if m["status"] in LIVE else ""
    return fa.button(_kind(m["status"]), m["home"], m["away"], m["hg"], m["ag"], _hm(m), mn)


def popup_text(m: dict) -> str:
    st = m["status"]
    kind = _kind(st)
    note = ""
    if kind == "ft":
        note = "(وقت اضافه/پنالتی)" if st != "FT" else ""
    elif kind == "other":
        note = {"PST": "⏳ به تعویق افتاد", "CANC": "❌ لغو شد", "SUSP": "⏸ متوقف شد",
                "ABD": "❌ نیمه‌کاره رها شد", "AWD": "🏁 اعلام نتیجه", "WO": "🏁 بازی واگذار شد"}.get(st, st)
    c = _cache.get("c")
    foot = f"🔄 به‌روزرسانی {fa.fa_digits(c['at'].strftime('%H:%M'))}" if c and st in LIVE else ""
    el = m.get("elapsed")
    return fa.card(m["home"], m["away"], m["hg"], m["ag"], kind, _hm(m), comp=m.get("league", ""),
                   minute=fa.minute_text(el, m.get("extra")) if kind == "live" else "",
                   progress=el if isinstance(el, int) else None, note=note, foot=foot)
