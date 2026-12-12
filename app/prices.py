"""قیمت لحظه‌ای طلا، دلار و ارزهای دیجیتال به تومان (منوی «ai» ← قیمت ارز).

منابع (رایگان و بدون کلید):
  • طلا و دلار: tgju.org  (قیمت‌ها به ریال می‌آیند و به تومان تبدیل می‌شوند)
  • ارزهای دیجیتال: CoinGecko (قیمت دلاری، از هر سرور خارجی قابل دریافت) × نرخ دلار به تومان
    و اگر CoinGecko جواب نداد، بازار ریالی نوبیتکس
اگر tgju در دسترس نبود، قیمت دلار از جفت‌ارز تتر/تومان نوبیتکس گرفته می‌شود.
نتیجه‌ها ۴۵ ثانیه کش می‌شوند تا به منابع فشار نیاید.
"""
import logging
import time

import aiohttp

from app.shop import fa
from app.utils import LINE

log = logging.getLogger(__name__)

TGJU_URL = "https://call1.tgju.org/ajax.json"
NOBITEX_URL = "https://api.nobitex.ir/market/stats"
COINGECKO_URL = "https://api.coingecko.com/api/v3/simple/price"
TTL = 45
_cache: dict = {}

# ۱۰ ارز دیجیتال معروف: (نماد، نام فارسی)
CRYPTOS = [("btc", "بیت‌کوین"), ("eth", "اتریوم"), ("usdt", "تتر"), ("bnb", "بایننس کوین"),
           ("xrp", "ریپل"), ("sol", "سولانا"), ("ada", "کاردانو"), ("doge", "دوج‌کوین"),
           ("trx", "ترون"), ("ltc", "لایت‌کوین")]
GECKO_ID = {"btc": "bitcoin", "eth": "ethereum", "usdt": "tether", "bnb": "binancecoin", "xrp": "ripple",
            "sol": "solana", "ada": "cardano", "doge": "dogecoin", "trx": "tron", "ltc": "litecoin"}

# کلیدهای tgju برای بخش طلا: (کلید، عنوان)
GOLD_ITEMS = [("geram18", "🥇 طلای ۱۸ عیار (هر گرم)"), ("mesghal", "⚖️ مثقال طلا"),
              ("sekee", "🪙 سکه امامی"), ("sekeb", "🪙 سکه بهار آزادی"),
              ("nim", "🪙 نیم‌سکه"), ("rob", "🪙 ربع‌سکه")]


def _card(title: str, value: str, unit: str = "تومان", change=None, extra: str = "") -> str:
    """یک ردیف قیمت با ظاهر مرتب: عنوان پررنگ و قیمت زیرش."""
    return f"{title}\n   ◂ 💰 <b>{value}</b> {unit}{extra}{_arrow(change)}"


def _frame(head: str, body: str, foot: str) -> str:
    """قالب مشترک پیام‌های قیمت: سربرگ، خط، محتوا، پانویس."""
    return f"✨ {head} ✨\n{LINE}\n\n{body}\n\n{LINE}\n{foot}"


async def _get_json(url: str, params: dict | None = None):
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12)) as sess:
            async with sess.get(url, params=params, headers={"User-Agent": "Mozilla/5.0"}) as r:
                if r.status != 200:
                    log.warning("prices %s -> HTTP %s", url, r.status)
                    return None
                return await r.json(content_type=None)
    except Exception as e:  # noqa: BLE001
        log.warning("prices %s failed: %s", url, e)
        return None


def _num(v) -> float | None:
    try:
        n = float(str(v).replace(",", "").replace("٬", "").strip())
        return n if n > 0 else None
    except (TypeError, ValueError):
        return None


def money(toman: float) -> str:
    """عدد با جداکنندهٔ هزارگان و ارقام فارسی؛ ارزهای ارزان با اعشار."""
    if toman >= 100:
        s = f"{round(toman):,}"
    elif toman >= 1:
        s = f"{toman:,.2f}"
    else:
        s = f"{toman:.4f}"
    return fa(s.replace(",", "٬"))


def _arrow(pct) -> str:
    p = _num(pct) if _num(pct) is not None else None
    if p is None:
        try:
            p = float(str(pct))
        except (TypeError, ValueError):
            return ""
    if p == 0:
        return ""
    return f" {'🟢' if p > 0 else '🔴'}{fa(f'{abs(p):.1f}')}٪"


async def _cached(key: str, fetch):
    hit = _cache.get(key)
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    data = await fetch()
    if data is not None:
        _cache[key] = (time.monotonic(), data)
        return data
    return hit[1] if hit else None  # اگر منبع قطع بود، آخرین مقدار قبلی


async def _tgju():
    async def fetch():
        data = await _get_json(TGJU_URL)
        cur = data.get("current") if isinstance(data, dict) else None
        return cur if isinstance(cur, dict) else None
    return await _cached("tgju", fetch)


async def _nobitex(symbols: list):
    async def fetch():
        data = await _get_json(NOBITEX_URL, {"srcCurrency": ",".join(symbols), "dstCurrency": "rls"})
        st = data.get("stats") if isinstance(data, dict) else None
        return st if isinstance(st, dict) and st else None
    return await _cached("nbx:" + ",".join(symbols), fetch)


def _p(cur: dict, key: str):
    item = cur.get(key)
    return (_num(item.get("p")), item.get("dp") if "dp" in item else None) if isinstance(item, dict) else (None, None)


async def dollar_toman() -> float | None:
    cur = await _tgju()
    if cur:
        rial, _ = _p(cur, "price_dollar_rl")
        if rial:
            return rial / 10
    st = await _nobitex(["usdt"])
    if st:
        rial = _num((st.get("usdt-rls") or {}).get("latest"))
        if rial:
            return rial / 10
    return None


async def gold_text() -> str:
    cur = await _tgju()
    if not cur:
        return "⚠️ الان نتونستم قیمت طلا رو بگیرم؛ کمی بعد دوباره بزن."
    lines = []
    for key, title in GOLD_ITEMS:
        rial, dp = _p(cur, key)
        if rial:
            lines.append(_card(f"<b>{title}</b>", money(rial / 10), change=dp))
    ons, ons_dp = _p(cur, "ons")
    if ons:
        lines.append(_card("🌍 <b>انس جهانی طلا</b>", money(ons), "دلار", ons_dp))
    if not lines:
        return "⚠️ الان نتونستم قیمت طلا رو بگیرم؛ کمی بعد دوباره بزن."
    return _frame("🥇 <b>قیمت لحظه‌ای طلا</b>", "\n\n".join(lines),
                  "🟢 افزایش · 🔴 کاهش\n🕐 <i>بروزرسانی لحظه‌ای · منبع: tgju.org</i>")


async def dollar_text() -> str:
    cur = await _tgju()
    rate = None
    dp = None
    if cur:
        rial, dp = _p(cur, "price_dollar_rl")
        rate = rial / 10 if rial else None
    if rate is None:
        rate = await dollar_toman()
        dp = None
    if rate is None:
        return "⚠️ الان نتونستم قیمت دلار رو بگیرم؛ کمی بعد دوباره بزن."
    lines = [_card("💵 <b>دلار آمریکا</b>", money(rate), change=dp)]
    if cur:
        for key, title, unit in (("price_eur", "💶 یورو", ""), ("price_gbp", "💷 پوند", ""),
                                 ("price_aed", "🇦🇪 درهم امارات", "")):
            rial, d2 = _p(cur, key)
            if rial:
                lines.append(_card(f"<b>{title}</b>", money(rial / 10), change=d2))
    return _frame("💵 <b>قیمت لحظه‌ای دلار و ارز</b>", "\n\n".join(lines),
                  "🟢 افزایش · 🔴 کاهش\n🕐 <i>بروزرسانی لحظه‌ای · منبع: tgju.org</i>")


async def _gecko():
    async def fetch():
        data = await _get_json(COINGECKO_URL, {"ids": ",".join(GECKO_ID.values()), "vs_currencies": "usd",
                                               "include_24hr_change": "true"})
        return data if isinstance(data, dict) and data else None
    return await _cached("gecko", fetch)


def _row(i, sym, name, toman, change, usd=None) -> str:
    extra = f" · {fa(f'{usd:,.2f}' if usd >= 1 else f'{usd:.4f}')}$" if usd else ""
    return _card(f"🔸 <b>{name}</b> <code>{sym.upper()}</code>", money(toman), change=change, extra=extra)


async def crypto_text() -> str:
    fail = "⚠️ الان نتونستم قیمت ارزهای دیجیتال رو بگیرم؛ کمی بعد دوباره بزن."
    lines, source = [], ""
    rate, gecko = await dollar_toman(), await _gecko()
    if rate and gecko:  # منبع اصلی: قیمت دلاری × نرخ دلار
        for i, (sym, name) in enumerate(CRYPTOS, 1):
            item = gecko.get(GECKO_ID[sym])
            usd = _num(item.get("usd")) if isinstance(item, dict) else None
            if usd:
                lines.append(_row(i, sym, name, usd * rate, item.get("usd_24h_change"), usd))
        source = "📊 قیمت جهانی: CoinGecko × نرخ دلار بازار"
    if not lines:  # پشتیبان: بازار ریالی نوبیتکس
        st = await _nobitex([s for s, _ in CRYPTOS])
        for i, (sym, name) in enumerate(CRYPTOS, 1):
            item = (st or {}).get(f"{sym}-rls")
            rial = _num(item.get("latest")) if isinstance(item, dict) else None
            if rial:
                lines.append(_row(i, sym, name, rial / 10, item.get("dayChange")))
        source = "📊 منبع: نوبیتکس"
    if not lines:
        return fail
    return _frame("🪙 <b>قیمت لحظه‌ای ارزهای دیجیتال</b>", "\n\n".join(lines),
                  f"🟢 افزایش · 🔴 کاهش (تغییر ۲۴ ساعته)\n🕐 <i>قیمت‌ها به تومان و لحظه‌ای</i>\n{source}")


async def morning_block() -> str | None:
    """خلاصهٔ طلا و دلار برای گزارش صبحگاهی؛ None اگر هیچ قیمتی نبود."""
    cur = await _tgju()
    lines = []
    if cur:
        g, gdp = _p(cur, "geram18")
        if g:
            lines.append(f"🥇 طلای ۱۸ عیار (هر گرم)\n   ◂ <b>{money(g / 10)}</b> تومان{_arrow(gdp)}")
        d, ddp = _p(cur, "price_dollar_rl")
        if d:
            lines.append(f"💵 دلار آمریکا\n   ◂ <b>{money(d / 10)}</b> تومان{_arrow(ddp)}")
    if not any(l.startswith("💵") for l in lines):
        rate = await dollar_toman()
        if rate:
            lines.append(f"💵 دلار آمریکا\n   ◂ <b>{money(rate)}</b> تومان")
    return "\n\n".join(lines) or None
