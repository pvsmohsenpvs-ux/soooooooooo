"""بازی‌های فوتبال امروز و نتیجهٔ لحظه‌ای (football-data.org).

متغیرهای محیطی:
  FOOTBALL_API_KEY       کلید رایگان از football-data.org (بدون آن، قابلیت غیرفعال است)
  FOOTBALL_COMPETITIONS  اختیاری؛ کد لیگ‌ها با کاما، مثل PL,PD,SA,BL1,FL1,CL,WC
نکته: در پلن رایگان نتیجه‌ها ممکن است کمی با تأخیر برسند.
"""
import logging
import os
import time
from datetime import datetime, timedelta, timezone

import aiohttp

from app import fa_football as fa
from app.utils import TZ

log = logging.getLogger(__name__)
BASE = "https://api.football-data.org/v4"
LIST_TTL, MATCH_TTL = 120, 30     # ثانیه؛ برای رعایت سقف ۱۰ درخواست در دقیقهٔ پلن رایگان
_cache: dict = {}


def enabled() -> bool:
    return bool(os.getenv("FOOTBALL_API_KEY", "").strip())


async def _get(path: str, params: dict | None = None):
    key = os.getenv("FOOTBALL_API_KEY", "").strip()
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15)) as sess:
            async with sess.get(BASE + path, params=params, headers={"X-Auth-Token": key}) as r:
                data = await r.json()
                if r.status != 200:
                    log.warning("football API %s: %s", r.status, str(data)[:300])
                    return None
                return data
    except Exception as e:  # noqa: BLE001
        log.warning("football API failed: %s", e)
        return None


def _kickoff(m: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(m["utcDate"].replace("Z", "+00:00"))
    except (KeyError, ValueError):
        return None


def _day_bounds():
    now = datetime.now(TZ)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    return now.astimezone(timezone.utc), start, start + timedelta(days=1)


async def _window():
    """همهٔ بازی‌های دیروز تا فردا (یک درخواست برای هر سه لیست؛ کش ۲ دقیقه)؛ None اگر دریافت نشد."""
    hit = _cache.get("list")
    if hit and time.monotonic() - hit[0] < LIST_TTL:
        return hit[1]
    _, start, end = _day_bounds()
    # API روی «روز UTC» فیلتر می‌کند؛ بازه را کمی بازتر می‌گیریم و خودمان با وقت تهران جدا می‌کنیم
    params = {"dateFrom": (start - timedelta(days=1)).date().isoformat(), "dateTo": (end + timedelta(days=1)).date().isoformat()}
    comps = os.getenv("FOOTBALL_COMPETITIONS", "").strip()
    if comps:
        params["competitions"] = comps
    data = await _get("/matches", params)
    if data is None:
        return None
    out = sorted(data.get("matches", []), key=lambda m: m["utcDate"])
    _cache["list"] = (time.monotonic(), out)
    return out


async def today_matches():
    """بازی‌های امروز (به وقت تهران)؛ None اگر دریافت نشد."""
    allm = await _window()
    if allm is None:
        return None
    now_utc, start, end = _day_bounds()
    carry = datetime.now(TZ).hour < fa.CARRY_UNTIL_HOUR
    out = []
    for m in allm:
        k = _kickoff(m)
        # بازی‌های امروز + بازی‌هایی که در ۴ ساعت اخیر شروع شده‌اند (مثلاً بازی ساعت ۲۳:۳۰ که بعد از نیمه‌شب هنوز ادامه دارد)
        if k and (start <= k < end or now_utc - timedelta(hours=4) <= k < end):
            out.append(m)
        # بین ۰۰:۰۰ و ۰۱:۵۹ بازی‌های تمام‌شدهٔ دیروز هم به‌عنوان «امروز» نشان داده می‌شوند
        elif k and carry and start - timedelta(days=1) <= k < start and m.get("status") == "FINISHED":
            out.append(m)
    return out


async def tomorrow_matches():
    """بازی‌های فردا (به وقت تهران)؛ None اگر دریافت نشد."""
    allm = await _window()
    if allm is None:
        return None
    _, _, end = _day_bounds()
    return [m for m in allm if (k := _kickoff(m)) and end <= k < end + timedelta(days=1)]


async def match(match_id: int):
    hit = _cache.get(("m", match_id))
    if hit and time.monotonic() - hit[0] < MATCH_TTL:
        return hit[1]
    data = await _get(f"/matches/{match_id}")
    if data:
        _cache[("m", match_id)] = (time.monotonic(), data)
    return data


def _name(t: dict) -> str:
    return fa.team_fa(t.get("shortName"), t.get("name"))


def _hm(m: dict) -> str:
    k = _kickoff(m)
    return k.astimezone(TZ).strftime("%H:%M") if k else "؟"


def _kind(m: dict) -> str:
    return {"IN_PLAY": "live", "PAUSED": "ht", "FINISHED": "ft", "SCHEDULED": "ns", "TIMED": "ns"}.get(m.get("status"), "other")


def _min(m: dict):
    """(دقیقه، تخمینی؟)؛ API رایگان گاهی دقیقه نمی‌دهد و از روی ساعت شروع تخمین می‌زنیم."""
    if m.get("minute"):
        return m["minute"], False
    k = _kickoff(m)
    if not k:
        return None, False
    el = int((datetime.now(timezone.utc) - k).total_seconds() // 60)
    el = el if el <= 45 else max(46, el - 15)   # تخمین با کسر وقت نیمه‌تایم
    return min(el, 90), True


def _goals(m: dict):
    ft = (m.get("score") or {}).get("fullTime") or {}
    return ft.get("home"), ft.get("away")


def button_label(m: dict, popular: bool = False) -> str:
    h, a = _goals(m)
    mn, approx = _min(m) if _kind(m) == "live" else (None, False)
    return fa.button(_kind(m), _name(m["homeTeam"]), _name(m["awayTeam"]), h, a, _hm(m),
                     fa.minute_text(mn, approx=approx), popular)


def popup_text(m: dict) -> str:
    """کارت نتیجه (تلگرام حداکثر ۲۰۰ کاراکتر برای پاپ‌آپ اجازه می‌دهد)."""
    h, a = _goals(m)
    kind = _kind(m)
    mn, approx = _min(m) if kind == "live" else (None, False)
    comp = m.get("competition") or {}
    dur = (m.get("score") or {}).get("duration")
    note = {"EXTRA_TIME": "(وقت اضافه)", "PENALTY_SHOOTOUT": "(پنالتی)"}.get(dur, "") if kind == "ft" else \
        {"POSTPONED": "⏳ به تعویق افتاد", "SUSPENDED": "⏸ متوقف شد", "CANCELLED": "❌ لغو شد",
         "AWARDED": "🏁 اعلام نتیجه"}.get(m.get("status"), "")
    return fa.card(_name(m["homeTeam"]), _name(m["awayTeam"]), h, a, kind, _hm(m),
                   comp=fa.COMPS.get(comp.get("code"), comp.get("name") or ""),
                   minute=fa.minute_text(mn, approx=approx), progress=mn if isinstance(mn, int) else None, note=note)


def popular_ids(games: list, n: int = 3) -> set:
    """شناسهٔ n بازی محبوب امروز (برای دکمهٔ زرد)؛ اگر بازی محبوبی نباشد خالی است."""
    ranked = sorted(games, key=lambda m: (-fa.popularity(_name(m["homeTeam"]), _name(m["awayTeam"]),
                                                       (m.get("competition") or {}).get("code", "")), m["utcDate"]))
    return {m["id"] for m in ranked[:n]
            if fa.popularity(_name(m["homeTeam"]), _name(m["awayTeam"]), (m.get("competition") or {}).get("code", ""))}


def sections(today: list, tomorrow: list, limit: int = 30):
    """[(عنوان بخش, [(بازی, محبوب؟)])] به ترتیب: زنده‌ها، تمام‌شده‌های امروز، بازی‌های امروز (در آستانهٔ شروع یا شروع‌نشده)، فردا.
    در هر بخش ۳ بازی محبوب بالا و پین می‌شوند (دکمهٔ سبز)."""
    pop = popular_ids(today)
    pop_t = popular_ids(tomorrow)
    live = [m for m in today if _kind(m) in ("live", "ht")]
    done = [m for m in today if _kind(m) == "ft"]
    later = [m for m in today if _kind(m) not in ("live", "ht", "ft")]
    first = lambda ms, ids: sorted(ms, key=lambda m: m["id"] not in ids)   # sort پایدار؛ ترتیب ساعت حفظ می‌شود
    out = []
    if live:
        out.append((fa.RLM + "🔴 ━━ زنده‌ها ━━ 🔴", [(m, m["id"] in pop) for m in first(live, pop)]))
    if done:
        out.append((fa.RLM + "✅ ━━ بازی‌های تموم‌شدهٔ امروز ━━ ✅", [(m, m["id"] in pop) for m in first(done, pop)]))
    if later:
        out.append((fa.RLM + "📅 ━━ بازی‌های امروز ━━ 📅", [(m, m["id"] in pop) for m in first(later, pop)]))
    if tomorrow:
        out.append((fa.RLM + "🌅 ━━ بازی‌های فردا ━━ 🌅", [(m, m["id"] in pop_t) for m in first(tomorrow, pop_t)]))
    left, res = limit, []   # سقف تعداد دکمه‌ها؛ از ته لیست بریده می‌شود
    for head, items in out:
        items = items[:max(left, 0)]
        if items:
            res.append((head, items))
            left -= len(items)
    return res
