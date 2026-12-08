"""بازی‌های ایرانی: ادمین‌های ربات (ADMIN_IDS) بازی را وارد و نتیجه را دستی به‌روز می‌کنند.

/iran_add استقلال - پرسپولیس 20:30     ← بازی امروز (ساعت تهران)
/iran_list                               ← لیست بازی‌های امروز با شماره
/iran_score 3 1-0 35                     ← نتیجه ۱-۰ در دقیقهٔ ۳۵ (بازی زنده)
/iran_score 3 1-1 ht                     ← نیمه‌تایم
/iran_score 3 2-1 ft                     ← پایان بازی
/iran_del 3                              ← حذف
"""
import re
from datetime import datetime, timedelta, timezone

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from sqlalchemy import and_, or_, select

from app import fa_football as fa
from app.models import IranMatch
from app.utils import TZ, esc, utcnow

router = Router()

HELP = ("🇮🇷 <b>بازی‌های ایرانی (فقط ادمین ربات)</b>\n"
        "/iran_add استقلال - پرسپولیس 20:30\n"
        "/iran_list\n"
        "/iran_score 3 1-0 35  (دقیقه)\n"
        "/iran_score 3 1-1 ht  (نیمه‌تایم)\n"
        "/iran_score 3 2-1 ft  (پایان)\n"
        "/iran_del 3")
ADD_RE = re.compile(r"^(.+?)\s+[-–—]\s+(.+?)\s+(\d{1,2}):(\d{2})$")
SCORE_RE = re.compile(r"^(\d+)\s+(\d{1,2})\s*[-:]\s*(\d{1,2})(?:\s+(\w+))?$")


def tehran_day_bounds():
    now = datetime.now(TZ)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).replace(tzinfo=None)
    return start, start + timedelta(days=1)


async def today_iran(session):
    start, end = tehran_day_bounds()
    cond = IranMatch.kickoff >= start
    if datetime.now(TZ).hour < fa.CARRY_UNTIL_HOUR:   # ۰۰:۰۰ تا ۰۱:۵۹: بازی‌های تمام‌شدهٔ دیروز هم نشان داده می‌شوند
        cond = or_(cond, and_(IranMatch.kickoff >= start - timedelta(days=1), IranMatch.status == "ft"))
    return list((await session.scalars(
        select(IranMatch).where(cond, IranMatch.kickoff < end).order_by(IranMatch.kickoff))).all())


def _hm(dt: datetime) -> str:
    return dt.replace(tzinfo=timezone.utc).astimezone(TZ).strftime("%H:%M")


def _kind(m: IranMatch) -> str:
    return {"live": "live", "ht": "ht", "ft": "ft"}.get(m.status, "ns")


def label(m: IranMatch) -> str:
    mn = fa.minute_text(m.minute) if m.status == "live" and m.minute else ""
    return fa.button(_kind(m), m.home, m.away, m.home_goals, m.away_goals, _hm(m.kickoff), mn)


def popup(m: IranMatch) -> str:
    kind = _kind(m)
    foot = f"🔄 به‌روزرسانی {fa.fa_digits(_hm(m.updated_at))}" if kind == "live" else ""
    return fa.card(m.home, m.away, m.home_goals, m.away_goals, kind, _hm(m.kickoff),
                   minute=fa.minute_text(m.minute) if kind == "live" and m.minute else "",
                   progress=m.minute if kind == "live" and isinstance(m.minute, int) else None, foot=foot)


def _is_admin(m: Message, settings) -> bool:
    return bool(m.from_user and m.from_user.id in settings.admin_ids)


@router.message(Command("iran"))
async def iran_help(m: Message, settings):
    if _is_admin(m, settings):
        await m.answer(HELP)


@router.message(Command("iran_add"))
async def iran_add(m: Message, command: CommandObject, session, settings):
    if not _is_admin(m, settings):
        return
    mt = ADD_RE.match((command.args or "").strip())
    if not mt or int(mt.group(3)) > 23 or int(mt.group(4)) > 59:
        return await m.answer("فرمت: /iran_add استقلال - پرسپولیس 20:30")
    ko = datetime.now(TZ).replace(hour=int(mt.group(3)), minute=int(mt.group(4)), second=0, microsecond=0)
    g = IranMatch(home=mt.group(1).strip()[:60], away=mt.group(2).strip()[:60],
                  kickoff=ko.astimezone(timezone.utc).replace(tzinfo=None))
    session.add(g)
    await session.flush()
    await m.answer(f"✅ بازی {g.id} ثبت شد: {esc(g.home)} - {esc(g.away)} ساعت {_hm(g.kickoff)}")


@router.message(Command("iran_list"))
async def iran_list(m: Message, session, settings):
    if not _is_admin(m, settings):
        return
    rows = await today_iran(session)
    if not rows:
        return await m.answer("امروز بازی ایرانی ثبت نشده.")
    await m.answer("\n".join(f"{g.id}. {esc(g.home)} - {esc(g.away)} · {_hm(g.kickoff)} · "
                             f"{'—' if g.home_goals is None else f'{g.home_goals}-{g.away_goals}'} · {g.status}"
                             for g in rows))


@router.message(Command("iran_score"))
async def iran_score(m: Message, command: CommandObject, session, settings):
    if not _is_admin(m, settings):
        return
    mt = SCORE_RE.match((command.args or "").strip())
    g = await session.get(IranMatch, int(mt.group(1))) if mt else None
    if not mt or g is None:
        return await m.answer("فرمت: /iran_score 3 1-0 35  (یا ht یا ft)")
    g.home_goals, g.away_goals = int(mt.group(2)), int(mt.group(3))
    tok = (mt.group(4) or "").lower()
    if tok == "ft":
        g.status = "ft"
    elif tok == "ht":
        g.status = "ht"
    else:
        g.status = "live"
        if tok.isdigit():
            g.minute = int(tok)
    g.updated_at = utcnow()
    await m.answer(f"✅ {esc(g.home)} {g.home_goals}-{g.away_goals} {esc(g.away)} ({g.status})")


@router.message(Command("iran_del"))
async def iran_del(m: Message, command: CommandObject, session, settings):
    if not _is_admin(m, settings):
        return
    arg = (command.args or "").strip()
    g = await session.get(IranMatch, int(arg)) if arg.isdigit() else None
    if g is None:
        return await m.answer("فرمت: /iran_del 3")
    await session.delete(g)
    await m.answer("🗑 حذف شد.")
