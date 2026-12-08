"""فال حافظ: بارگذاری غزل‌ها از app/data/hafez.txt و ساخت متن فال (منطق خالص).

قالب فایل: هر مصراع در یک خط؛ هر دو مصراع پشت‌سرهم یک بیت می‌شود (یا هر دو مصراع با | در یک خط).
غزل‌ها با خطی که فقط «---» دارد از هم جدا می‌شوند. خط اول هر غزل می‌تواند با # شروع شود و عنوان باشد.
برای ساخت فایل از tools/import_hafez.py استفاده کنید."""
import random
import re
from dataclasses import dataclass
from pathlib import Path

from app.utils import LINE, esc

DATA_FILE = Path(__file__).parent / "data" / "hafez.txt"
MAX_BEYTS = 7           # حداکثر تعداد بیتی که در گروه نمایش داده می‌شود
DAILY_LIMIT = 3         # تعداد فال روزانهٔ هر نفر

_cache = None


@dataclass(frozen=True)
class Ghazal:
    title: str
    beyts: tuple        # ((مصراع اول، مصراع دوم), ...)


def parse(text: str) -> list:
    out = []
    for block in re.split(r"(?m)^\s*---\s*$", text or ""):
        lines = [ln.strip() for ln in block.strip().splitlines() if ln.strip()]
        title = ""
        if lines and lines[0].startswith("#"):
            title, lines = lines[0].lstrip("#").strip(), lines[1:]
        half = []
        for ln in lines:
            half.extend(p.strip() for p in ln.split("|") if p.strip())
        beyts = tuple((half[i], half[i + 1] if i + 1 < len(half) else "") for i in range(0, len(half), 2))
        if beyts:
            out.append(Ghazal(title, beyts))
    return out


def load(force: bool = False) -> list:
    global _cache
    if _cache is None or force:
        try:
            _cache = parse(DATA_FILE.read_text(encoding="utf-8"))
        except OSError:
            _cache = []
    return _cache


def available() -> bool:
    return bool(load())


def pick():
    """-> (شماره، غزل) یا None اگر دیوان بارگذاری نشده"""
    data = load()
    if not data:
        return None
    i = random.randrange(len(data))
    return i, data[i]


def get(idx: int):
    data = load()
    return data[idx] if 0 <= idx < len(data) else None


def verses_plain(g: Ghazal, limit: int = MAX_BEYTS) -> str:
    return "\n".join(f"{a}\n{b}".rstrip() for a, b in g.beyts[:limit])


def fal_text(who: str, g: Ghazal) -> str:
    body = "\n\n".join(f"{esc(a)}\n{esc(b)}".rstrip() for a, b in g.beyts[:MAX_BEYTS])
    more = "\n\n<i>… ادامهٔ غزل را در دیوان بخوانید</i>" if len(g.beyts) > MAX_BEYTS else ""
    title = f"📖 <b>{esc(g.title)}</b>\n\n" if g.title else ""
    return (f"🔮 <b>فال حافظ</b>\n{LINE}\n👤 {who}\n🕯 نیتت رو کردی؟ این غزل برای توئه:\n\n"
            f"{title}<i>{body}</i>{more}\n\n{LINE}\n🌹 فال سرگرمی است؛ زندگی رو با تلاش خودت بساز.")


FAL_SYSTEM = (
    "تو مفسر مهربان دیوان حافظ در یک گروه تلگرامی دانشجویی هستی. غزلی که برای فال آمده به تو داده می‌شود. "
    "در حدود ۷۰ تا ۹۰ کلمه و به فارسی ساده و دوستانه، برداشت و پیامی امیدوارکننده و مناسب زندگی یک دانشجو "
    "(درس، دوستی، آینده) از آن بیرون بکش. دربارهٔ آینده ادعای قطعی نکن و یادآوری کن این تفأل سرگرمی است. "
    "شعر را تکرار نکن و از فرمت مارک‌داون استفاده نکن."
)

_FAL = re.compile(r"^(?:فال(?: حافظ)?(?: بگیر| بگیرم| میخوام| می خوام)?|یه فال|یک فال|فال حافظ برام بگیر)$")


def is_fal_request(question: str) -> bool:
    q = re.sub(r"[؟?!.،,]", " ", (question or "").replace("\u200c", " "))
    return bool(_FAL.match(re.sub(r"\s+", " ", q).strip()))
