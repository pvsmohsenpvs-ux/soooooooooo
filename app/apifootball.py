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
from datetime import datetime, timedelta, timezone

import aiohttp

from app import fa_football as fa
from app.utils import TZ

log = logging.getLogger(__name__)
URL = "https://v3.football.api-sports.io/fixtures"
LIVE_TTL, FOREIGN_LIVE_TTL, IDLE_TTL, TOMORROW_TTL, MIN_REMAINING = 180, 300, 900, 10800, 5
LIVE = {"1H", "2H", "ET", "BT", "P", "LIVE", "INT"}
DONE = {"FT", "AET", "PEN"}
_cache: dict = {}
_rem: dict = {}          # کلید -> (درخواست باقی‌مانده، روز UTC)؛ سهمیهٔ API-Football هر روزِ UTC دوباره پر می‌شود
_QUOTA = object()        # نشانهٔ «سهمیهٔ این کلید تمام شد»

# اسم فارسی تیم‌های پرطرفدار (ترتیب مهم است: اسم‌های خاص‌تر اول)
FA = [("esteghlal khuzestan", "استقلال خوزستان"), ("esteghlal", "استقلال"), ("persepolis", "پرسپولیس"),
      ("sepahan", "سپاهان"), ("tractor", "تراکتور"), ("foolad", "فولاد"), ("gol gohar", "گل‌گهر"),
      ("zob ahan", "ذوب‌آهن"), ("malavan", "ملوان"), ("nassaji", "نساجی"), ("havadar", "هوادار"),
      ("paykan", "پیکان"), ("aluminium", "آلومینیوم اراک"), ("mes rafsanjan", "مس رفسنجان"),
      ("mes shahr", "مس شهر بابک"), ("shams azar", "شمس‌آذر"), ("kheybar", "خیبر خرم‌آباد"),
      ("fajr", "فجر سپاسی")]


# لیگ‌های فوتبال خارجی (شناسهٔ API-Football -> کد کوتاه برای اسم فارسی و محبوبیت). با FOREIGN_LEAGUES می‌شود عوض کرد.
FOREIGN = {39: "PL", 40: "ELC", 140: "PD", 135: "SA", 78: "BL1", 61: "FL1", 88: "DED", 94: "PPL",
           2: "CL", 3: "EL", 848: "UECL", 1: "WC", 4: "EC", 5: "UNL", 13: "CLI", 71: "BSA",
           45: "FAC", 48: "ELCUP", 143: "CDR", 137: "CIT", 81: "DFB", 66: "CDF", 307: "SPL", 203: "TSL", 17: "ACL"}


def _keys() -> list:
    """کلیدها به ترتیب استفاده: APIFOOTBALL_KEY (می‌تواند چند کلید با کاما باشد) و APIFOOTBALL_KEY2، APIFOOTBALL_KEY3 ..."""
    raw = [os.getenv("APIFOOTBALL_KEY", "")] + [os.getenv(f"APIFOOTBALL_KEY{i}", "") for i in range(2, 6)]
    out = []
    for part in ",".join(raw).split(","):
        part = part.strip()
        if part and part not in out:
            out.append(part)
    return out


def enabled() -> bool:
    return bool(_keys())


def _left(key: str):
    """درخواست باقی‌ماندهٔ امروزِ یک کلید؛ None اگر هنوز نمی‌دانیم (یا روز عوض شده)."""
    v = _rem.get(key)
    return v[0] if v and v[1] == datetime.now(timezone.utc).date() else None


def _remaining():
    """بیشترین سهمیهٔ باقی‌مانده بین کلیدها؛ None یعنی لااقل یک کلید هنوز دست‌نخورده است."""
    lefts = [_left(k) for k in _keys()]
    return None if not lefts or None in lefts else max(lefts)


def _leagues() -> set:
    raw = os.getenv("IRAN_LEAGUES", "290,495,905")
    return {int(x) for x in raw.replace(" ", "").split(",") if x.isdigit()}


def _foreign() -> dict:
    raw = os.getenv("FOREIGN_LEAGUES", "").strip()
    if not raw:
        return FOREIGN
    return {int(x): FOREIGN.get(int(x), "") for x in raw.replace(" ", "").split(",") if x.isdigit()}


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
        out.append({"id": it["fixture"]["id"], "lid": it["league"]["id"], "lname": it["league"]["name"], "ts": it["fixture"]["timestamp"], "league": fa.LEAGUE_IDS.get(it["league"]["id"], it["league"]["name"]),
                    "home": _fa(it["teams"]["home"]["name"]), "away": _fa(it["teams"]["away"]["name"]),
                    "hg": it["goals"]["home"], "ag": it["goals"]["away"],
                    "status": st.get("short") or "NS", "elapsed": st.get("elapsed"), "extra": st.get("extra")})
    out.sort(key=lambda m: m["ts"])
    return out


async def _fetch_one(day: str, key: str):
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as sess:
            async with sess.get(URL, params={"date": day, "timezone": "Asia/Tehran"},
                                headers={"x-apisports-key": key}) as r:
                rem = r.headers.get("x-ratelimit-requests-remaining")
                if rem and rem.isdigit():
                    _rem[key] = (int(rem), datetime.now(timezone.utc).date())
                data = await r.json()
                errs = data.get("errors") or {}
                if r.status == 429 or (isinstance(errs, dict) and "requests" in errs):
                    _rem[key] = (0, datetime.now(timezone.utc).date())   # سهمیهٔ امروز این کلید تمام است
                    log.warning("api-football key quota exhausted: %s", str(errs)[:200])
                    return _QUOTA
                if r.status != 200 or errs:
                    log.warning("api-football %s: %s", r.status, str(errs)[:300])
                    return None
                return parse(data, _leagues() | set(_foreign()))
    except Exception as e:  # noqa: BLE001
        log.warning("api-football failed: %s", e)
        return None


async def _fetch(day: str):
    """از اولین کلیدی که سهمیه دارد می‌گیرد؛ اگر تمام شد خودکار سراغ کلید بعدی می‌رود."""
    for key in _keys():
        left = _left(key)
        if left is not None and left <= MIN_REMAINING:
            continue
        res = await _fetch_one(day, key)
        if res is not _QUOTA:
            return res
    return None


async def _all_today():
    """همهٔ بازی‌های امروزِ لیگ‌های ایرانی و خارجی با یک درخواست مشترک؛ None اگر دریافت نشد و کشی هم نیست."""
    day = datetime.now(TZ).date().isoformat()
    c = _cache.get("c")
    if c and c["day"] == day:
        ir, fo = _leagues(), _foreign()
        ttl = (LIVE_TTL if any(m["status"] in LIVE and m["lid"] in ir for m in c["items"])
               else FOREIGN_LIVE_TTL if any(m["status"] in LIVE and m["lid"] in fo for m in c["items"]) else IDLE_TTL)
        if (_remaining() is not None and _remaining() < 25):
            ttl *= 3                   # سهمیه کم شده؛ کش را طولانی‌تر می‌کنیم
        if time.monotonic() - c["t"] < ttl:
            return c["items"]
        if (_remaining() is not None and _remaining() <= MIN_REMAINING):
            return c["items"]          # سهمیهٔ امروز تمام می‌شود؛ از کش استفاده می‌کنیم
    elif (_remaining() is not None and _remaining() <= MIN_REMAINING):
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


async def today():
    """بازی‌های امروزِ لیگ‌های ایرانی؛ None اگر دریافت نشد و کشی هم نیست."""
    items = await _all_today()
    if items is None:
        return None
    lg = _leagues()
    return [m for m in items if m["lid"] in lg]


_STATUS_FD = {"PST": "POSTPONED", "CANC": "CANCELLED", "ABD": "CANCELLED", "SUSP": "SUSPENDED",
              "AWD": "AWARDED", "WO": "AWARDED"}


def as_fd(m: dict) -> dict:
    """بازی API-Football را به قالبی که football.py (نمایش بازی‌های خارجی) می‌شناسد تبدیل می‌کند."""
    st = m["status"]
    status = ("IN_PLAY" if st in LIVE else "PAUSED" if st == "HT" else "FINISHED" if st in DONE
              else "TIMED" if st in ("NS", "TBD") else _STATUS_FD.get(st, "UNKNOWN"))
    dur = {"AET": "EXTRA_TIME", "PEN": "PENALTY_SHOOTOUT"}.get(st, "REGULAR")
    return {"id": m["id"], "utcDate": datetime.fromtimestamp(m["ts"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": status, "minute": m.get("elapsed"),
            "homeTeam": {"name": m["home"], "shortName": m["home"]}, "awayTeam": {"name": m["away"], "shortName": m["away"]},
            "score": {"fullTime": {"home": m["hg"], "away": m["ag"]}, "duration": dur},
            "competition": {"code": _foreign().get(m["lid"], ""), "name": m["lname"]}}


async def foreign_today():
    """بازی‌های امروزِ لیگ‌های خارجی (از همان درخواست مشترک)؛ None اگر دریافت نشد."""
    items = await _all_today()
    if items is None:
        return None
    fo = _foreign()
    return [as_fd(m) for m in items if m["lid"] in fo]


async def foreign_tomorrow():
    """بازی‌های فردای لیگ‌های خارجی؛ کش ۳ ساعته چون زود عوض نمی‌شود."""
    day = (datetime.now(TZ) + timedelta(days=1)).date().isoformat()
    c = _cache.get("tom")
    fresh = c and c["day"] == day and time.monotonic() - c["t"] < TOMORROW_TTL
    if not fresh and not ((_remaining() is not None and _remaining() <= MIN_REMAINING)):
        items = await _fetch(day)
        if items is not None:
            c = _cache["tom"] = {"day": day, "t": time.monotonic(), "items": items}
    if not c or c["day"] != day:
        return None
    fo = _foreign()
    return [as_fd(m) for m in c["items"] if m["lid"] in fo]


async def foreign_match(fid: int):
    """یک بازی خارجی برای کارت نتیجه (از کش امروز/فردا)."""
    items = await _all_today() or []
    tom = (_cache.get("tom") or {}).get("items", [])
    m = next((x for x in items + tom if x["id"] == fid), None)
    return as_fd(m) if m else None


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
