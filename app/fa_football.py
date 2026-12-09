"""نمایش فارسی و زیبای بازی‌های فوتبال: اسم فارسی تیم‌ها و لیگ‌ها، ارقام فارسی و کارتِ نتیجه.

تلگرام برای پاپ‌آپ حداکثر ۲۰۰ کاراکتر اجازه می‌دهد؛ card() همیشه زیر این سقف می‌ماند.
اسمی که در فهرست نباشد همان اسم لاتین نشان داده می‌شود (می‌توانی به TEAMS اضافه کنی).
"""
import re
import unicodedata

from app.utils import bar

CARRY_UNTIL_HOUR = 2   # تا قبل از این ساعت (وقت تهران) بازی‌های تمام‌شدهٔ دیروز در لیست «امروز» می‌مانند (۰۰:۰۰ تا ۰۱:۵۹)
RLM = "\u200f"   # علامت راست‌به‌چپ؛ با اسم انگلیسی هم ایموجی اول متن سمت راست می‌ماند
FSI, PDI = "\u2068", "\u2069"   # جداکنندهٔ جهت: اسم تیم (فارسی/انگلیسی) روی جای گل‌ها اثر نمی‌گذارد


def iso(text) -> str:
    return f"{FSI}{text}{PDI}"


_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

# (کلید لاتین به‌صورت کلمهٔ کامل، اسم فارسی) — موارد خاص‌تر اول
TEAMS = [
    # انگلیس
    ("manchester city", "منچسترسیتی"), ("man city", "منچسترسیتی"),
    ("manchester united", "منچستریونایتد"), ("man united", "منچستریونایتد"), ("man utd", "منچستریونایتد"),
    ("arsenal", "آرسنال"), ("chelsea", "چلسی"), ("liverpool", "لیورپول"),
    ("tottenham", "تاتنهام"), ("spurs", "تاتنهام"), ("newcastle", "نیوکاسل"), ("aston villa", "استون‌ویلا"),
    ("west ham", "وست‌هام"), ("brighton", "برایتون"), ("crystal palace", "کریستال‌پالاس"),
    ("everton", "اورتون"), ("fulham", "فولام"), ("brentford", "برنتفورد"), ("bournemouth", "بورنموث"),
    ("wolverhampton", "ولورهمپتون"), ("wolves", "ولورهمپتون"), ("nottingham", "ناتینگهام‌فارست"),
    ("leeds", "لیدز"), ("leicester", "لسترسیتی"), ("burnley", "برنلی"), ("sunderland", "ساندرلند"),
    ("southampton", "ساوتهمپتون"), ("ipswich", "ایپسویچ"), ("sheffield united", "شفیلد‌یونایتد"),
    ("west brom", "وست‌برومویچ"), ("watford", "واتفورد"), ("norwich", "نوریچ"), ("middlesbrough", "میدلزبرو"),
    # اسپانیا
    ("real madrid", "رئال‌مادرید"), ("barcelona", "بارسلونا"), ("atletico", "اتلتیکو‌مادرید"),
    ("sevilla", "سویا"), ("valencia", "والنسیا"), ("villarreal", "ویارئال"), ("betis", "رئال‌بتیس"),
    ("athletic", "اتلتیک‌بیلبائو"), ("real sociedad", "رئال‌سوسیداد"), ("girona", "ژیرونا"),
    ("celta", "سلتاویگو"), ("osasuna", "اوساسونا"), ("getafe", "ختافه"), ("mallorca", "مایورکا"),
    ("rayo", "رایو‌وایکانو"), ("alaves", "آلاوس"), ("espanyol", "اسپانیول"), ("las palmas", "لاس‌پالماس"),
    ("levante", "لوانته"), ("elche", "التچه"), ("oviedo", "اوویدو"),
    # ایتالیا
    ("juventus", "یوونتوس"), ("inter miami", "اینترمیامی"), ("inter milan", "اینترمیلان"),
    ("internazionale", "اینترمیلان"), ("inter", "اینترمیلان"), ("ac milan", "میلان"), ("milan", "میلان"),
    ("napoli", "ناپولی"), ("roma", "رم"), ("lazio", "لاتزیو"), ("atalanta", "آتالانتا"),
    ("fiorentina", "فیورنتینا"), ("bologna", "بولونیا"), ("torino", "تورینو"), ("genoa", "جنوا"),
    ("udinese", "اودینزه"), ("sassuolo", "ساسوئولو"), ("cagliari", "کالیاری"), ("lecce", "لچه"),
    ("parma", "پارما"), ("como", "کومو"), ("verona", "ورونا"), ("cremonese", "کرمونزه"), ("pisa", "پیزا"),
    # آلمان
    ("bayern", "بایرن‌مونیخ"), ("dortmund", "دورتموند"), ("leverkusen", "لورکوزن"),
    ("leipzig", "لایپزیگ"), ("frankfurt", "آینتراخت‌فرانکفورت"), ("stuttgart", "اشتوتگارت"),
    ("wolfsburg", "ولفسبورگ"), ("monchengladbach", "مونشن‌گلادباخ"), ("gladbach", "مونشن‌گلادباخ"),
    ("freiburg", "فرایبورگ"), ("hoffenheim", "هوفنهایم"), ("union berlin", "اونیون‌برلین"),
    ("werder", "وردر‌برمن"), ("mainz", "ماینتس"), ("augsburg", "آگسبورگ"), ("heidenheim", "هایدنهایم"),
    ("koln", "کلن"), ("cologne", "کلن"), ("st pauli", "سنت‌پائولی"), ("hamburg", "هامبورگ"),
    # فرانسه
    ("paris fc", "پاریس‌اف‌سی"), ("paris saint germain", "پاری‌سن‌ژرمن"), ("paris saint-germain", "پاری‌سن‌ژرمن"),
    ("psg", "پاری‌سن‌ژرمن"), ("marseille", "مارسی"), ("lyon", "لیون"), ("monaco", "موناکو"),
    ("lille", "لیل"), ("nice", "نیس"), ("lens", "لانس"), ("rennes", "رن"), ("nantes", "نانت"),
    ("strasbourg", "استراسبورگ"), ("brest", "برست"), ("toulouse", "تولوز"), ("reims", "رنس"),
    ("auxerre", "اوکسر"), ("angers", "آنژه"), ("lorient", "لورین"), ("metz", "مس"), ("le havre", "لوهاور"),
    # سایر باشگاه‌ها
    ("porto", "پورتو"), ("benfica", "بنفیکا"), ("sporting", "اسپورتینگ‌لیسبون"), ("braga", "براگا"),
    ("ajax", "آژاکس"), ("psv", "پی‌اس‌وی"), ("feyenoord", "فاینورد"), ("az alkmaar", "آاز‌آلکمار"),
    ("celtic", "سلتیک"), ("rangers", "رنجرز"), ("galatasaray", "گالاتاسرای"), ("fenerbahce", "فنرباغچه"),
    ("besiktas", "بشیکتاش"), ("shakhtar", "شاختار"), ("dynamo kyiv", "دینامو‌کیف"), ("olympiacos", "المپیاکوس"),
    ("panathinaikos", "پاناتینایکوس"), ("club brugge", "کلاب‌بروژ"), ("anderlecht", "آندرلشت"),
    ("union saint gilloise", "یونیون‌سن‌ژیلواز"), ("salzburg", "ردبول‌سالزبورگ"), ("sturm graz", "اشتورم‌گراتس"),
    ("copenhagen", "کپنهاگ"), ("slavia", "اسلاویا‌پراگ"), ("sparta praha", "اسپارتا‌پراگ"),
    ("young boys", "یانگ‌بویز"), ("qarabag", "قره‌باغ"), ("bodo", "بودو‌گلیمت"), ("pafos", "پافوس"),
    ("kairat", "کایرات"), ("red star", "ستاره‌سرخ"), ("dinamo zagreb", "دینامو‌زاگرب"),
    ("maccabi", "مکابی"), ("al hilal", "الهلال"), ("al nassr", "النصر"), ("al ittihad", "الاتحاد"),
    ("al ahli", "الاهلی"), ("flamengo", "فلامنگو"), ("palmeiras", "پالمیراس"), ("boca juniors", "بوکاجونیورز"),
    ("river plate", "ریورپلیت"), ("al ain", "العین"),
    # تیم‌های ملی
    ("north korea", "کره‌شمالی"), ("south korea", "کره‌جنوبی"), ("korea republic", "کره‌جنوبی"),
    ("northern ireland", "ایرلند‌شمالی"), ("ireland", "ایرلند"), ("united states", "آمریکا"), ("usa", "آمریکا"),
    ("saudi arabia", "عربستان"), ("ivory coast", "ساحل‌عاج"), ("cote d ivoire", "ساحل‌عاج"),
    ("south africa", "آفریقای‌جنوبی"), ("new zealand", "نیوزیلند"), ("costa rica", "کاستاریکا"),
    ("czech", "چک"), ("iran", "ایران"), ("iraq", "عراق"), ("japan", "ژاپن"), ("australia", "استرالیا"),
    ("qatar", "قطر"), ("uae", "امارات"), ("united arab emirates", "امارات"), ("uzbekistan", "ازبکستان"),
    ("jordan", "اردن"), ("kuwait", "کویت"), ("oman", "عمان"), ("bahrain", "بحرین"), ("china", "چین"),
    ("india", "هند"), ("thailand", "تایلند"), ("indonesia", "اندونزی"), ("syria", "سوریه"),
    ("spain", "اسپانیا"), ("france", "فرانسه"), ("england", "انگلیس"), ("germany", "آلمان"),
    ("italy", "ایتالیا"), ("portugal", "پرتغال"), ("netherlands", "هلند"), ("belgium", "بلژیک"),
    ("croatia", "کرواسی"), ("denmark", "دانمارک"), ("sweden", "سوئد"), ("norway", "نروژ"),
    ("switzerland", "سوئیس"), ("austria", "اتریش"), ("poland", "لهستان"), ("serbia", "صربستان"),
    ("turkey", "ترکیه"), ("turkiye", "ترکیه"), ("ukraine", "اوکراین"), ("scotland", "اسکاتلند"),
    ("wales", "ولز"), ("hungary", "مجارستان"), ("greece", "یونان"), ("romania", "رومانی"),
    ("slovakia", "اسلواکی"), ("slovenia", "اسلوونی"), ("albania", "آلبانی"), ("georgia", "گرجستان"),
    ("finland", "فنلاند"), ("iceland", "ایسلند"), ("russia", "روسیه"), ("bosnia", "بوسنی"),
    ("argentina", "آرژانتین"), ("brazil", "برزیل"), ("uruguay", "اروگوئه"), ("colombia", "کلمبیا"),
    ("mexico", "مکزیک"), ("canada", "کانادا"), ("ecuador", "اکوادور"), ("paraguay", "پاراگوئه"),
    ("chile", "شیلی"), ("peru", "پرو"), ("venezuela", "ونزوئلا"), ("bolivia", "بولیوی"),
    ("panama", "پاناما"), ("jamaica", "جامائیکا"), ("haiti", "هائیتی"), ("honduras", "هندوراس"),
    ("morocco", "مراکش"), ("senegal", "سنگال"), ("egypt", "مصر"), ("algeria", "الجزایر"),
    ("tunisia", "تونس"), ("nigeria", "نیجریه"), ("ghana", "غنا"), ("cameroon", "کامرون"),
    ("mali", "مالی"), ("cape verde", "کیپ‌ورد"), ("congo", "کنگو"),
]
_TEAM_RE = [(re.compile(r"(?<![a-z])" + re.escape(k) + r"(?![a-z])"), fa) for k, fa in TEAMS]

COMPS = {"PL": "لیگ برتر انگلیس", "ELC": "چمپیونشیپ انگلیس", "PD": "لالیگا", "SA": "سری‌آ ایتالیا",
         "BL1": "بوندسلیگا", "FL1": "لوشامپیونه فرانسه", "DED": "اردیویزی هلند", "PPL": "لیگ پرتغال",
         "CL": "لیگ قهرمانان اروپا", "EC": "یورو", "WC": "جام جهانی", "BSA": "سری‌آ برزیل",
         "CLI": "کوپا لیبرتادورس", "EL": "لیگ اروپا", "UECL": "لیگ کنفرانس اروپا", "UNL": "لیگ ملت‌های اروپا",
         "FAC": "جام حذفی انگلیس", "ELCUP": "جام اتحادیه انگلیس", "CDR": "کوپا دل ری", "CIT": "کوپا ایتالیا",
         "DFB": "جام حذفی آلمان", "CDF": "جام حذفی فرانسه", "SPL": "لیگ عربستان", "TSL": "سوپرلیگ ترکیه",
         "ACL": "لیگ قهرمانان آسیا"}
LEAGUE_IDS = {290: "لیگ برتر خلیج فارس", 291: "لیگ آزادگان", 495: "جام حذفی ایران", 905: "سوپرجام ایران"}


# محبوبیت تیم‌ها برای انتخاب ۳ بازی محبوب (اسم فارسی -> امتیاز)؛ هر دو تیم جمع می‌شوند
POP3 = ("رئال‌مادرید بارسلونا منچسترسیتی منچستریونایتد لیورپول آرسنال چلسی بایرن‌مونیخ پاری‌سن‌ژرمن یوونتوس "
        "میلان اینترمیلان برزیل آرژانتین فرانسه انگلیس آلمان اسپانیا پرتغال").split()
POP2 = ("اتلتیکو‌مادرید تاتنهام دورتموند ناپولی رم لایپزیگ لورکوزن نیوکاسل استون‌ویلا هلند ایتالیا کرواسی اروگوئه "
        "بلژیک بنفیکا پورتو آژاکس گالاتاسرای فنرباغچه").split()
POPULARITY = {**{t: 2 for t in POP2}, **{t: 3 for t in POP3}}
BIG_COMPS = {"CL": 2, "WC": 2, "EC": 2, "PL": 1, "PD": 1, "SA": 1, "BL1": 1}


def popularity(home_fa: str, away_fa: str, comp_code: str = "") -> int:
    s = POPULARITY.get(home_fa, 0) + POPULARITY.get(away_fa, 0)
    return s + BIG_COMPS.get(comp_code, 0) if s else 0


def fa_digits(x) -> str:
    return str(x).translate(_FA_DIGITS)


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s.replace("-", " ")).strip()


def team_fa(*names: str) -> str:
    """اسم فارسی تیم؛ اگر پیدا نشد همان اسم اول (لاتین)."""
    low = " " + " ".join(_norm(n) for n in names if n) + " "
    for rx, fa in _TEAM_RE:
        if rx.search(low):
            return fa
    return next((n for n in names if n), "؟")


def clock(hm: str) -> str:
    return fa_digits(hm)


def minute_text(minute, extra=None, approx: bool = False) -> str:
    if minute is None or minute == "":
        return ""
    t = f"{'≈' if approx else ''}{minute}" + (f"+{extra}" if extra else "")
    return fa_digits(t) + "'"


def button(kind: str, home: str, away: str, hg, ag, hm: str, minute: str = "", popular: bool = False) -> str:
    """متن دکمهٔ بازی: kind ∈ live | ht | ft | ns | other (رنگ سبزِ بازی محبوب در fun.py اعمال می‌شود)"""
    mark = {"live": "🔴", "ht": "⏸", "ft": "✅"}.get(kind, "🕒" if kind == "ns" else "⚠️")
    h, a = iso(home), iso(away)
    if kind in ("live", "ht", "ft") and hg is not None and ag is not None:
        tail = f"  ·  {minute}" if kind == "live" and minute else ""
        return f"{RLM}{mark} {h} {fa_digits(hg)} - {fa_digits(ag)} {a}{tail}"
    return f"{RLM}{mark} {fa_digits(hm)}  {h} - {a}"


def card(home: str, away: str, hg, ag, kind: str, hm: str, comp: str = "", minute: str = "",
         progress: int | None = None, note: str = "", foot: str = "") -> str:
    """کارت نتیجه برای پاپ‌آپ (حداکثر ۲۰۰ کاراکتر)."""
    sep = "┄┄┄┄┄┄┄┄┄┄┄┄"
    scored = hg is not None and ag is not None
    h = f"🏠 {iso(home)}" + (f"   ⚽ {fa_digits(hg)}" if scored else "")
    a = f"✈️ {iso(away)}" + (f"   ⚽ {fa_digits(ag)}" if scored else "")
    if kind == "live":
        st = "🔴 زنده" + (f" · دقیقهٔ {minute}" if minute else "")
    elif kind == "ht":
        st = "⏸ نیمه‌تایم"
    elif kind == "ft":
        st = "✅ پایان بازی" + (f" {note}" if note else "")
    elif kind == "ns":
        st = f"🕒 شروع ساعت {fa_digits(hm)} (وقت تهران)"
    else:
        st = note or "⚠️ وضعیت نامشخص"
    core = [h, a, sep, st]
    bar_line = [bar(progress, 90)] if kind == "live" and progress is not None else []
    head = [f"🏆 {comp}", sep] if comp else []
    foot_l = [foot] if foot else []
    for tries in ([head, core, bar_line, foot_l], [head, core, bar_line], [head, core], [core]):
        out = "\n".join(RLM + x for part in tries for x in part)
        if len(out) <= 200:
            return out
    return out[:200]
