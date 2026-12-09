"""سکه‌های اعضا و بازی دوز: مدل‌های دیتابیس و منطق خالص (بدون تلگرام)."""
import random
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, Text, UniqueConstraint, func, or_, select, update
from sqlalchemy.orm import Mapped, mapped_column

from app.models import Base, Member
from app.utils import utcnow

START_COINS = 10      # سکهٔ اولیهٔ هر عضو (و بعد از ریست ماهانه)
ENTRY_FEE = 1         # هزینهٔ ورود هر بازیکن
PRIZE = 2             # جایزهٔ برنده

WIN_LINES = ((0, 1, 2), (3, 4, 5), (6, 7, 8), (0, 3, 6), (1, 4, 7), (2, 5, 8), (0, 4, 8), (2, 4, 6))
ACTIVE = ("open", "wait", "play")
BOT_ID = -1           # شناسهٔ فرضی ربات به‌عنوان حریف (بازی با ربات بدون سکه است)


class Wallet(Base):
    __tablename__ = "wallets"
    __table_args__ = (UniqueConstraint("chat_id", "user_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    coins: Mapped[int] = mapped_column(Integer, default=START_COINS)
    last_daily: Mapped[str | None] = mapped_column(String(10), nullable=True)   # تاریخ آخرین سکهٔ روزانه (وقت تهران)


class CoinMonth(Base):
    """ماه شمسی که سکه‌های هر گروه برایش ریست شده؛ برای ریست ماهانه."""
    __tablename__ = "coin_months"
    chat_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    ym: Mapped[str] = mapped_column(String(7))


class MonthlyReport(Base):
    """گزارش ماهانهٔ نفر اول سکه‌ها برای ادمین؛ تا تأیید خوانده‌شدن، یادآوری می‌شود."""
    __tablename__ = "monthly_reports"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    ym: Mapped[str] = mapped_column(String(7))                  # ماهی که تمام شده، مثل 1405/08
    winner_id: Mapped[int] = mapped_column(BigInteger)
    winner_name: Mapped[str] = mapped_column(String(255), default="")
    coins: Mapped[int] = mapped_column(Integer, default=0)
    summary: Mapped[str] = mapped_column(Text, default="")      # متن آمادهٔ پیام (HTML)
    acked: Mapped[bool] = mapped_column(Boolean, default=False)
    acked_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    acked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_sent: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    sends: Mapped[int] = mapped_column(Integer, default=1)


class TttGame(Base):
    __tablename__ = "ttt_games"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    p1: Mapped[int] = mapped_column(BigInteger)
    p2: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    p1_name: Mapped[str] = mapped_column(String(255), default="")
    p2_name: Mapped[str] = mapped_column(String(255), default="")
    board: Mapped[str] = mapped_column(String(9), default="." * 9)   # '.' خالی، '1' ❌، '2' ⭕
    turn: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(8), default="open")   # open|wait|play|done|expired
    winner: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1 | 2 | 0 (مساوی)
    p1_msg: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # پیام بازی در چت خصوصی
    p2_msg: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    group_msg: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    bot_level: Mapped[str | None] = mapped_column(String(8), nullable=True)  # easy|normal|hard|iran؛ خالی یعنی بازی با کاربر
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# ---------- سکه‌ها ----------
async def get_wallet(s, chat_id: int, user_id: int) -> Wallet:
    w = await s.scalar(select(Wallet).where(Wallet.chat_id == chat_id, Wallet.user_id == user_id))
    if w is None:
        w = Wallet(chat_id=chat_id, user_id=user_id, coins=START_COINS)
        s.add(w)
        await s.flush()
    return w


async def top_members(s, chat_id: int, limit: int = 5, offset: int = 0) -> list:
    """[(Member, coins)] مرتب‌شده بر اساس سکه؛ کسی که هنوز کیف پول ندارد ۱۰ سکه حساب می‌شود."""
    coins = func.coalesce(Wallet.coins, START_COINS)
    q = (select(Member, coins)
         .outerjoin(Wallet, (Wallet.chat_id == Member.chat_id) & (Wallet.user_id == Member.user_id))
         .where(Member.chat_id == chat_id)
         .order_by(coins.desc(), Member.messages.desc(), Member.id)
         .offset(offset).limit(limit))
    return [(m, int(c)) for m, c in (await s.execute(q)).all()]


async def reset_coins(s, chat_id: int) -> None:
    await s.execute(update(Wallet).where(Wallet.chat_id == chat_id).values(coins=START_COINS))


# ---------- بازی ----------
async def active_game(s, user_id: int):
    return await s.scalar(select(TttGame).where(
        TttGame.status.in_(ACTIVE), or_(TttGame.p1 == user_id, TttGame.p2 == user_id)))


async def get_game(s, game_id: int, lock: bool = False):
    q = select(TttGame).where(TttGame.id == game_id)
    return await s.scalar(q.with_for_update() if lock else q)


def check_winner(board: str):
    """'1' یا '2' برای برنده، 'draw' برای مساوی، None یعنی بازی ادامه دارد."""
    for a, b, c in WIN_LINES:
        if board[a] != "." and board[a] == board[b] == board[c]:
            return board[a]
    return "draw" if "." not in board else None


async def finish_game(s, g: TttGame, winner: int) -> None:
    """پایان بازی و پرداخت سکه: برنده ۲ سکه؛ در مساوی هر کس سکهٔ خودش را پس می‌گیرد."""
    g.status, g.winner, g.updated_at = "done", winner, utcnow()
    if g.bot_level:  # بازی با ربات سکه ندارد
        return
    if winner == 0:
        (await get_wallet(s, g.chat_id, g.p1)).coins += ENTRY_FEE
        (await get_wallet(s, g.chat_id, g.p2)).coins += ENTRY_FEE
    else:
        (await get_wallet(s, g.chat_id, g.p1 if winner == 1 else g.p2)).coins += PRIZE


async def refund_game(s, g: TttGame) -> None:
    """بازی شروع نشده منقضی شد: سکهٔ هر دو بازیکن برمی‌گردد."""
    g.status, g.updated_at = "expired", utcnow()
    if g.bot_level:  # بازی با ربات سکه‌ای نگرفته که برگردد
        return
    if g.p2:
        (await get_wallet(s, g.chat_id, g.p1)).coins += ENTRY_FEE
        (await get_wallet(s, g.chat_id, g.p2)).coins += ENTRY_FEE


# ---------- هوش ربات در بازی دوز (ربات همیشه ⭕ = «2» است) ----------
def _put(board: str, i: int, sym: str) -> str:
    return board[:i] + sym + board[i + 1:]


def _empties(board: str) -> list:
    return [i for i, c in enumerate(board) if c == "."]


def _finishing_move(board: str, sym: str):
    """خانه‌ای که با گذاشتن sym بازی را می‌برد؛ وگرنه None"""
    for i in _empties(board):
        if check_winner(_put(board, i, sym)) == sym:
            return i
    return None


def _score(board: str, bot_turn: bool) -> int:
    r = check_winner(board)
    if r == "2":
        return 1
    if r == "1":
        return -1
    if r == "draw":
        return 0
    if bot_turn:
        return max(_score(_put(board, i, "2"), False) for i in _empties(board))
    return min(_score(_put(board, i, "1"), True) for i in _empties(board))


def _best_move(board: str) -> int:
    """حرکت بی‌نقص (مینی‌مکس)؛ بین حرکت‌های هم‌ارزش تصادفی انتخاب می‌کند."""
    scored = [(_score(_put(board, i, "2"), False), i) for i in _empties(board)]
    top = max(s for s, _ in scored)
    return random.choice([i for s, i in scored if s == top])


def _pick(board: str, level: str) -> int:
    if level == "easy":      # راحت: کاملاً تصادفی
        return random.choice(_empties(board))
    if level == "normal":    # نرمال: اگر بتواند می‌برد، خطر را می‌بندد، وگرنه تصادفی
        win = _finishing_move(board, "2")
        if win is not None:
            return win
        block = _finishing_move(board, "1")
        return block if block is not None else random.choice(_empties(board))
    return _best_move(board)  # سخت و ایران مود: بی‌نقص


def bot_play(board: str, level: str):
    """حرکت ربات -> (تختهٔ جدید، نتیجه). در «ایران مود» گاهی ربات یک حرکت اضافه هم می‌زند!"""
    board = _put(board, _pick(board, level), "2")
    res = check_winner(board)
    if res is None and level == "iran" and random.random() < 0.3:
        board = _put(board, _best_move(board), "2")
        res = check_winner(board)
    return board, res
