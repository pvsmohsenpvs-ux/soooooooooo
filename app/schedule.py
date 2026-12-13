"""برنامهٔ هفتگی کلاس بر اساس زنگ: تحلیل ورودی ادمین و ساخت متن‌ها (منطق خالص؛ بدون تلگرام و دیتابیس).
در ClassSlot: start_min = شمارهٔ اولین زنگ و end_min = شمارهٔ آخرین زنگ (مثلاً درس دو زنگه: ۳ و ۴)."""
import re
from datetime import date, datetime, timedelta

import jdatetime

from app.utils import _DIGITS, esc

DAYS = ["شنبه", "یکشنبه", "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه"]
ORD = {1: "اول", 2: "دوم", 3: "سوم", 4: "چهارم", 5: "پنجم", 6: "ششم", 7: "هفتم", 8: "هشتم"}
LINE = "━━━━━━━━━━━━━━━━"
MAX_SLOTS = 80          # سقف تعداد درس برای هر گروه
MAX_PERIOD = 8
ALT_ANCHOR = date(2026, 12, 5)   # شنبهٔ هفته‌ای که عربی برگزار شد؛ هفتهٔ مبنای درس‌های یک‌هفته‌درمیون
EXAMPLE = "3-4 | اتوکد | کارگاه | نجمی"

# ساعت زنگ‌ها (موقت: کلاس‌ها مجازی است). برای برگشت به حالت عادی PERIOD_TIMES را خالی بگذار: PERIOD_TIMES = {}
# هر زنگ ۶۰ دقیقه و بین زنگ‌ها ۱۵ دقیقه استراحت: ۸:۱۵–۹:۱۵ ، ۹:۳۰–۱۰:۳۰ ، ۱۰:۴۵–۱۱:۴۵ ، ۱۲:۰۰–۱۳:۰۰
PERIOD_TIMES = {1: ("8:15", "9:15"), 2: ("9:30", "10:30"), 3: ("10:45", "11:45"), 4: ("12:00", "13:00")}
_FA = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
TIMES_NOTE = "💻 کلاس‌ها فعلاً مجازی برگزار می‌شه  ·  ☕ بین زنگ‌ها ۱۵ دقیقه استراحت داریم"


def _FA_NUM(n) -> str:
    return str(n).translate(_FA)


def period_time(s) -> str:
    """ساعت شروع تا پایان درس (از اولین زنگ تا آخرین زنگ)؛ رشتهٔ خالی اگر ساعت زنگ‌ها تعریف نشده باشد."""
    a, b = PERIOD_TIMES.get(s.start_min), PERIOD_TIMES.get(s.end_min)
    return f"{a[0]} تا {b[1]}".translate(_FA) if a and b else ""

# برنامهٔ کلاس ۱۰۴ (دهم کامپیوتر): (روز [۰=شنبه], زنگ اول, زنگ آخر, درس, استاد[, alt])
# alt: ۰=هر هفته (پیش‌فرض)، ۱=یک‌هفته‌درمیون در هفتهٔ مبنا (ALT_ANCHOR)، ۲=یک‌هفته‌درمیون در هفتهٔ بعدش
CLASS_104 = [
    (0, 1, 1, "دانش فنی", "شیخ انصاری"), (0, 2, 2, "عربی", "فرهادی", 1), (0, 2, 2, "دانش فنی", "شیخ انصاری", 2),
    (0, 3, 4, "اتوکد", "نجمی"),
    (1, 1, 1, "فیزیک", "همتی"), (1, 2, 2, "دینی", "صالح‌آبادی"), (1, 3, 4, "ارائه", "رحیمی"),
    (2, 1, 1, "ورزش", "صالح‌آبادی"), (2, 2, 2, "جغرافیا", "منصوری"), (2, 3, 3, "زبان", "گودرزی"),
    (2, 4, 4, "ادبیات", "احمدی"),
    (3, 1, 2, "ارائه", "رحیمی"), (3, 3, 4, "نگهداری", "چپردار"),
    (4, 1, 2, "نگهداری", "چپردار"), (4, 3, 3, "ریاضی", "بهمنی"), (4, 4, 4, "الزامات", "همتی"),
]


def class104_slots() -> list:
    return [{"weekday": r[0], "start_min": r[1], "end_min": r[2], "title": r[3], "place": None, "teacher": r[4],
             "alt": r[5] if len(r) > 5 else 0} for r in CLASS_104]


def weekday_of(dt: datetime) -> int:
    """datetime محلی -> ۰=شنبه ... ۶=جمعه"""
    return (dt.weekday() + 2) % 7


def week_parity(d) -> int:
    """۰ یا ۱: هفتهٔ شمسی (شنبه تا جمعه) که d در آن است نسبت به هفتهٔ مبنا زوج است یا فرد"""
    d = d.date() if isinstance(d, datetime) else d
    start = d - timedelta(days=(d.weekday() + 2) % 7)
    return ((start - ALT_ANCHOR).days // 7) % 2


def is_active(s, parity: int) -> bool:
    alt = getattr(s, "alt", 0) or 0
    return alt == 0 or (alt == 1 and parity == 0) or (alt == 2 and parity == 1)


def period_label(s) -> str:
    a, b = s.start_min, s.end_min
    if a == b:
        return f"زنگ {ORD.get(a, a)}"
    if b == a + 1:
        return f"زنگ {ORD.get(a, a)} و {ORD.get(b, b)}"
    return f"زنگ {ORD.get(a, a)} تا {ORD.get(b, b)}"


# ---------- ورودی ادمین ----------
_PERIOD = re.compile(r"^\s*(?:زنگ\s*)?(\d)(?:\s*(?:-|–|—|تا|و)\s*(\d))?\s*[|،,:]\s*(.+)$", re.S)


def parse_slot_lines(text: str):
    """هر خط: «۳-۴ | نام درس | مکان | استاد» (شمارهٔ زنگ یا بازهٔ زنگ‌ها؛ مکان و استاد اختیاری؛ جداکننده | یا ،)
    -> (فهرست دیکشنری‌های معتبر، فهرست خطاهای قابل نمایش)"""
    ok, errors = [], []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        m = _PERIOD.match(line.translate(_DIGITS))   # ارقام فقط برای خواندن شمارهٔ زنگ یکدست می‌شوند
        if not m:
            errors.append(f"«{line[:40]}» — قالب درست نیست")
            continue
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) else a
        if not (1 <= a <= MAX_PERIOD and 1 <= b <= MAX_PERIOD) or b < a:
            errors.append(f"«{line[:40]}» — شمارهٔ زنگ نامعتبر")
            continue
        parts = [p.strip() for p in re.split(r"\s*[|،]\s*", line[m.start(3):]) if p.strip()]
        if not parts:
            errors.append(f"«{line[:40]}» — نام درس نیست")
            continue
        ok.append({"start_min": a, "end_min": b, "title": parts[0][:120],
                   "place": parts[1][:80] if len(parts) > 1 else None,
                   "teacher": parts[2][:80] if len(parts) > 2 else None})
    return ok, errors


# ---------- ساخت متن ----------
def _by_day(slots, wd):
    return sorted((s for s in slots if s.weekday == wd), key=lambda s: (s.start_min, s.end_min, s.title))


def _details(s) -> str:
    bits = ([f"📍 {esc(s.place)}"] if s.place else []) + ([f"👨‍🏫 {esc(s.teacher)}"] if s.teacher else [])
    return ("\n   " + " · ".join(bits)) if bits else ""


def _line(s, parity=None, times: bool = False) -> str:
    note = ""
    alt = getattr(s, "alt", 0) or 0
    if alt:
        when = "" if parity is None else (" · این هفته" if is_active(s, parity) else " · هفتهٔ بعد")
        note = f" <i>(🔁 یک‌هفته‌درمیون{when})</i>"
    clock = period_time(s) if times else ""
    when = f"\n   ⏰ <b>{clock}</b>" if clock else ""
    return f"🔹 <b>{period_label(s)}</b> · {esc(s.title)}{note}{when}{_details(s)}"


def today_items(slots, now: datetime, offset: int = 0) -> list:
    """درس‌های فعالِ امروز (یا offset روز بعد) به ترتیب زنگ."""
    day = now + timedelta(days=offset)
    parity = week_parity(day)
    return [s for s in _by_day(slots, weekday_of(day)) if is_active(s, parity)]


def jalali_str(dt: datetime) -> str:
    j = jdatetime.date.fromgregorian(date=dt.date())
    return f"{j.year}/{j.month:02d}/{j.day:02d}"


def day_text(slots, now: datetime, offset: int = 0) -> str:
    """برنامهٔ امروز (offset=0) یا فردا (offset=1). now: وقت محلی تهران."""
    day = now + timedelta(days=offset)
    wd = weekday_of(day)
    title = "امروز" if offset == 0 else "فردا"
    head = f"📅 <b>برنامهٔ {title}</b>\n{LINE}\n🗓 {DAYS[wd]} {jalali_str(day)}\n\n"
    parity = week_parity(day)
    items = [s for s in _by_day(slots, wd) if is_active(s, parity)]
    if not items:
        return head + ("🎉 امروز کلاسی نداریم؛ وقتشه استراحت کنی یا درس‌ها رو جمع‌وجور کنی 😎" if offset == 0
                       else "🎉 فردا کلاسی نداریم؛ فردا رو خوش بگذرون 😎")
    note = f"\n\n<i>{TIMES_NOTE}</i>" if PERIOD_TIMES else ""
    return head + "\n".join(_line(s, times=True) for s in items) + note


def week_text(slots, today_wd=None, title: str = "برنامهٔ هفتگی کلاس", head: bool = True, now=None) -> str:
    head = f"🗓 <b>{title}</b>\n{LINE}\n" if head else ""
    if not slots:
        return head + "📭 هنوز برنامه‌ای ثبت نشده است."
    blocks = []
    parity = week_parity(now) if now is not None else None
    for wd in range(7):
        items = _by_day(slots, wd)
        if items:
            mark = " 📍<i>امروز</i>" if wd == today_wd else ""
            blocks.append(f"🔸 <b>{DAYS[wd]}</b>{mark}\n" + "\n".join(_line(s, parity) for s in items))
    return head + "\n\n".join(blocks)


# ---------- تشخیص جملهٔ کاربر بعد از «ai» ----------
def _norm(q: str) -> str:
    q = (q or "").replace("\u200c", " ").translate(_DIGITS)
    q = re.sub(r"[؟?!.،,:؛]", " ", q)
    return re.sub(r"\s+", " ", q).strip()


_TODAY = re.compile(r"^(?:برنامه(?: کلاسی| کلاس ?ها| کلاس)?(?: امروز)?|امروز چه کلاس(?:ی|ایی)? دار(?:یم|ین)|کلاس(?: ?ها| ?های)? امروز)$")
_TOMORROW = re.compile(r"^(?:برنامه(?: کلاسی)? فردا|فردا چه کلاس(?:ی|ایی)? دار(?:یم|ین)|کلاس(?: ?ها| ?های)? فردا)$")
_WEEK = re.compile(r"^(?:برنامه(?: ?ی)? هفتگی|برنامه هفته|برنامه کلاس(?:ی)? هفته|کلاس(?: ?ها| ?های)? هفته|برنامه کل هفته)$")


def intent(question: str):
    """'today' | 'tomorrow' | 'week' | None"""
    q = _norm(question)
    if len(q) > 40:
        return None
    for name, rx in (("week", _WEEK), ("tomorrow", _TOMORROW), ("today", _TODAY)):
        if rx.match(q):
            return name
    return None
