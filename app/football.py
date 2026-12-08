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


async def today_matches():
    """لیست بازی‌های امروز (به وقت تهران)؛ None اگر دریافت نشد."""
    hit = _cache.get("list")
    if hit and time.monotonic() - hit[0] < LIST_TTL:
        return hit[1]
    now = datetime.now(TZ)
    now_utc = now.astimezone(timezone.utc)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    end = start + timedelta(days=1)
    # API روی «روز UTC» فیلتر می‌کند؛ بازه را کمی بازتر می‌گیریم و خودمان با وقت تهران جدا می‌کنیم
    params = {"dateFrom": (start - timedelta(days=1)).date().isoformat(), "dateTo": (end + timedelta(days=1)).date().isoformat()}
    comps = os.getenv("FOOTBALL_COMPETITIONS", "").strip()
    if comps:
        params["competitions"] = comps
    data = await _get("/matches", params)
    if data is None:
        return None
    out = []
    for m in data.get("matches", []):
        k = _kickoff(m)
        # بازی‌های امروز + بازی‌هایی که در ۴ ساعت اخیر شروع شده‌اند (مثلاً بازی ساعت ۲۳:۳۰ که بعد از نیمه‌شب هنوز ادامه دارد)
        if k and (start <= k < end or now_utc - timedelta(hours=4) <= k < end):
            out.append(m)
    out.sort(key=lambda m: m["utcDate"])
    _cache["list"] = (time.monotonic(), out)
    return out


async def match(match_id: int):
    hit = _cache.get(("m", match_id))
    if hit and time.monotonic() - hit[0] < MATCH_TTL:
        return hit[1]
    data = await _get(f"/matches/{match_id}")
    if data:
        _cache[("m", match_id)] = (time.monotonic(), data)
    return data


def _name(t: dict) -> str:
    return t.get("shortName") or t.get("name") or t.get("tla") or "؟"


def _hm(m: dict) -> str:
    k = _kickoff(m)
    return k.astimezone(TZ).strftime("%H:%M") if k else "؟"


def button_label(m: dict) -> str:
    st = m.get("status")
    mark = {"IN_PLAY": "🔴", "PAUSED": "⏸", "FINISHED": "✅"}.get(st, "🕒")
    return f"{mark} {_name(m['homeTeam'])} - {_name(m['awayTeam'])} · {_hm(m)}"[:60]


def _minute(m: dict) -> str:
    if m.get("minute"):
        return f"{m['minute']}'"
    k = _kickoff(m)
    if not k:
        return ""
    el = int((datetime.now(timezone.utc) - k).total_seconds() // 60)
    el = el if el <= 45 else max(46, el - 15)   # تخمین با کسر وقت نیمه‌تایم
    return f"≈{min(el, 90)}'"


def status_line(m: dict) -> str:
    st = m.get("status")
    if st == "IN_PLAY":
        return f"🔴 زنده · دقیقهٔ {_minute(m)}"
    if st == "PAUSED":
        return "⏸ نیمه‌تایم"
    if st == "FINISHED":
        return "✅ بازی تمام شد"
    if st in ("SCHEDULED", "TIMED"):
        return f"🕒 شروع ساعت {_hm(m)} (وقت تهران)"
    return {"POSTPONED": "⏳ به تعویق افتاد", "SUSPENDED": "⏸ متوقف شد",
            "CANCELLED": "❌ لغو شد", "AWARDED": "🏁 اعلام نتیجه"}.get(st, st or "؟")


def score_line(m: dict) -> str:
    ft = (m.get("score") or {}).get("fullTime") or {}
    h, a = ft.get("home"), ft.get("away")
    if h is None or a is None:
        return f"{_name(m['homeTeam'])}  ➖  {_name(m['awayTeam'])}"
    return f"{_name(m['homeTeam'])}  {h} - {a}  {_name(m['awayTeam'])}"


def popup_text(m: dict) -> str:
    """متن پاپ‌آپ (تلگرام حداکثر ۲۰۰ کاراکتر اجازه می‌دهد)."""
    return f"{score_line(m)}\n{status_line(m)}"[:200]
