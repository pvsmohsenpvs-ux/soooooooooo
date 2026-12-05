# ربات مدیریت گروه کلاسی

aiogram 3 + SQLAlchemy (async) + PostgreSQL + APScheduler

## راه‌اندازی روی Railway
1. کد را در یک ریپوی GitHub بگذارید و در Railway گزینهٔ Deploy from GitHub را بزنید.
2. در همان پروژه **PostgreSQL** اضافه کنید.
3. در Variables سرویس ربات:
   - `BOT_TOKEN` = توکن BotFather
   - `ADMIN_IDS` = آیدی عددی شما (از @userinfobot)
   - `DATABASE_URL` = ارجاع به `DATABASE_URL` سرویس Postgres
4. تعداد replica را روی ۱ نگه دارید.

## تنظیم در تلگرام
- BotFather → `/setprivacy` → Disable (یا ربات را ادمین کنید)
- ربات را ادمین گروه کنید: حذف پیام، محدودکردن کاربران، پین‌کردن پیام
- در گروه `/sync` بزنید، سپس در چت خصوصی با ربات `/panel`

## اجرای محلی
```
pip install -r requirements.txt
cp .env.example .env   # مقادیر را پر کنید
export $(cat .env | xargs) && python -m app.main
```


## متغیرهای اختیاری
| نام | کاربرد |
|---|---|
| `ANTHROPIC_API_KEY` | کلید API برای پاسخ هوش مصنوعی (دستور «ai سوالت» در گروه). بدون آن، فقط منو و تست‌ها کار می‌کنند |
| `AI_MODEL` | نام مدل (پیش‌فرض `claude-haiku-5-5`) |
| `OWNER_BIRTHDAY` | تولد شمسی مالک (اولین آیدی در `ADMIN_IDS`)، پیش‌فرض `1389/07/16` |

## استفادهٔ بچه‌ها در گروه
بنویسید `ai` تا منو باز شود، یا `ai سوالتان` برای پرسش مستقیم.
