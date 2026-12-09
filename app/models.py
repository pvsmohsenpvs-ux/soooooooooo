from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.utils import utcnow


class Base(DeclarativeBase):
    pass


class Chat(Base):
    __tablename__ = "chats"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    title: Mapped[str] = mapped_column(String(255), default="")
    captcha: Mapped[bool] = mapped_column(Boolean, default=True)
    block_links: Mapped[bool] = mapped_column(Boolean, default=True)
    block_forwards: Mapped[bool] = mapped_column(Boolean, default=False)
    max_warns: Mapped[int] = mapped_column(Integer, default=3)
    mute_minutes: Mapped[int] = mapped_column(Integer, default=60)
    invite_link: Mapped[str | None] = mapped_column(String(255), nullable=True)
    rules: Mapped[str | None] = mapped_column(Text, nullable=True)
    sleep_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # ربات تا این زمان خواب است
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Member(Base):
    __tablename__ = "members"
    __table_args__ = (UniqueConstraint("chat_id", "user_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    full_name: Mapped[str] = mapped_column(String(255), default="")
    role: Mapped[str] = mapped_column(String(16), default="student")  # teacher|assistant|student
    warns: Mapped[int] = mapped_column(Integer, default=0)
    banned: Mapped[bool] = mapped_column(Boolean, default=False)
    strikes: Mapped[int] = mapped_column(Integer, default=0)  # دفعات سکوت خودکار
    title: Mapped[str | None] = mapped_column(String(40), nullable=True)  # لقب (توسط ادمین)
    muted_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # پایان سکوت
    messages: Mapped[int] = mapped_column(Integer, default=0)
    joined_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Assignment(Base):
    __tablename__ = "assignments"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    title: Mapped[str] = mapped_column(String(200))
    due_at: Mapped[datetime] = mapped_column(DateTime)
    reminded_24h: Mapped[bool] = mapped_column(Boolean, default=False)
    reminded_1h: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AuditLog(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    actor_id: Mapped[int] = mapped_column(BigInteger, default=0)
    actor_name: Mapped[str] = mapped_column(String(255), default="")
    action: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    details: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class Birthday(Base):
    __tablename__ = "birthdays"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)   # سال شمسی (اختیاری)
    month: Mapped[int] = mapped_column(Integer)
    day: Mapped[int] = mapped_column(Integer)
    last_congrats: Mapped[str] = mapped_column(String(10), default="")


class Countdown(Base):
    __tablename__ = "countdowns"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    title: Mapped[str] = mapped_column(String(200))
    due_at: Mapped[datetime] = mapped_column(DateTime)
    message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_text: Mapped[str] = mapped_column(Text, default="")
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class BdPin(Base):
    """پیام تبریک سنجاق‌شده؛ فردای آن روز برداشته می‌شود."""
    __tablename__ = "bd_pins"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    message_id: Mapped[int] = mapped_column(BigInteger)
    day: Mapped[str] = mapped_column(String(10))


class ClassSlot(Base):
    """یک درس در برنامهٔ هفتگی. weekday: ۰=شنبه ... ۶=جمعه؛ start_min / end_min = شمارهٔ اولین و آخرین زنگ."""
    __tablename__ = "class_slots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    weekday: Mapped[int] = mapped_column(Integer)
    start_min: Mapped[int] = mapped_column(Integer)
    end_min: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(120))
    place: Mapped[str | None] = mapped_column(String(80), nullable=True)
    teacher: Mapped[str | None] = mapped_column(String(80), nullable=True)
    alt: Mapped[int] = mapped_column(Integer, default=0)   # ۰=هر هفته، ۱=یک‌هفته‌درمیون (هفتهٔ مبنا)، ۲=یک‌هفته‌درمیون (هفتهٔ بعدش)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class IranMatch(Base):
    """بازی‌های ایرانی که ادمین دستی وارد و به‌روز می‌کند (سرویس‌های رایگان لیگ ایران را ندارند)."""
    __tablename__ = "iran_matches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    home: Mapped[str] = mapped_column(String(60))
    away: Mapped[str] = mapped_column(String(60))
    kickoff: Mapped[datetime] = mapped_column(DateTime, index=True)       # UTC
    home_goals: Mapped[int | None] = mapped_column(Integer, nullable=True)
    away_goals: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(10), default="scheduled")   # scheduled | live | ht | ft
    minute: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PrivateMsg(Base):
    """پیام‌های چت خصوصی کاربران عادی؛ بعد از ۱۲ ساعت خودکار پاک می‌شوند."""
    __tablename__ = "private_msgs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chat_id: Mapped[int] = mapped_column(BigInteger, index=True)
    message_id: Mapped[int] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
