import json
import logging
from datetime import datetime, timedelta, timezone
from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
    delete,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

import config

logging.basicConfig(level=logging.INFO)

DB_URL = getattr(config, "DB_URL", "sqlite+aiosqlite:///remont_dnipro.db")

engine = create_async_engine(DB_URL, echo=False)
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


def _is_postgres() -> bool:
    return engine.dialect.name == "postgresql"


def _upsert_stmt(model):
    return pg_insert(model) if _is_postgres() else sqlite_insert(model)


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    user_id = Column(BigInteger, primary_key=True)
    username = Column(String(128), nullable=True, default="")
    full_name = Column(String(256), nullable=True, default="")
    categories_json = Column(Text, nullable=False, default="[]")
    is_active = Column(Boolean, nullable=False, default=True, server_default=text("1"))
    expires_at = Column(DateTime, nullable=True, default=None)
    expiry_notified_for = Column(DateTime, nullable=True, default=None)
    created_at = Column(DateTime, server_default=func.now(), nullable=False)


class SentJob(Base):
    __tablename__ = "sent_jobs"

    job_id = Column(String(128), primary_key=True)
    sent_at = Column(DateTime, server_default=func.now(), nullable=False)


class JobItem(Base):
    __tablename__ = "jobs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    job_id = Column(String(128), unique=True, nullable=False, index=True)
    source = Column(String(128), nullable=False, default="")
    title = Column(Text, nullable=False, default="")
    description = Column(Text, nullable=False, default="")
    budget = Column(String(256), nullable=False, default="Не вказано")
    address = Column(String(256), nullable=False, default="м. Дніпро")
    customer = Column(String(256), nullable=False, default="Не вказано")
    contact_person = Column(String(256), nullable=False, default="-")
    phone = Column(String(128), nullable=False, default="-")
    link = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, server_default=func.now(), nullable=False)


class JobFeedback(Base):
    __tablename__ = "job_feedback"
    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_user_job_feedback"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    job_id = Column(String(128), nullable=False, index=True)
    action = Column(String(32), nullable=False)  # "taken" | "skip"
    updated_at = Column(DateTime, server_default=func.now(), onupdate=func.now(), nullable=False)


class ClientOrder(Base):
    __tablename__ = "client_orders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    client_tg_id = Column(BigInteger, nullable=False, index=True)
    client_username = Column(String(128), nullable=True, default="")
    category = Column(String(128), nullable=False, index=True)
    description = Column(Text, nullable=False)
    location = Column(String(256), nullable=False)
    budget = Column(String(256), nullable=False)
    contacts = Column(String(256), nullable=False)
    photo_file_id = Column(String(256), nullable=True)
    status = Column(String(32), nullable=False, default="pending", index=True)  # pending | approved | rejected
    created_at = Column(DateTime, server_default=func.now(), nullable=False)


def _parse_categories(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(x) for x in parsed if isinstance(x, str)]
    except Exception:
        pass
    return []


def _has_valid_access(is_active: bool | None, expires_at: datetime | None, now: datetime) -> bool:
    if is_active is False:
        return False
    if expires_at is not None and expires_at < now:
        return False
    return True


async def init_db() -> None:
    """Ініціалізація таблиць бази даних та безпечна міграція відсутніх колонок."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if _is_postgres():
            await conn.execute(
                text(
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS "
                    "categories_json TEXT NOT NULL DEFAULT '[]'"
                )
            )
            await conn.execute(
                text(
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS "
                    "is_active BOOLEAN NOT NULL DEFAULT TRUE"
                )
            )
            await conn.execute(
                text(
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS "
                    "expires_at TIMESTAMP NULL"
                )
            )
            await conn.execute(
                text(
                    "ALTER TABLE users ADD COLUMN IF NOT EXISTS "
                    "expiry_notified_for TIMESTAMP NULL"
                )
            )
        else:
            res = await conn.execute(text("PRAGMA table_info(users)"))
            columns = [row[1] for row in res.fetchall()]
            if "categories_json" not in columns:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN categories_json TEXT NOT NULL DEFAULT '[]'")
                )
                logging.info("Додано колонку categories_json до таблиці users.")
            if "is_active" not in columns:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN is_active BOOLEAN NOT NULL DEFAULT 1")
                )
                logging.info("Додано колонку is_active до таблиці users.")
            if "expires_at" not in columns:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN expires_at DATETIME NULL")
                )
                logging.info("Додано колонку expires_at до таблиці users.")
            if "expiry_notified_for" not in columns:
                await conn.execute(
                    text("ALTER TABLE users ADD COLUMN expiry_notified_for DATETIME NULL")
                )
                logging.info("Додано колонку expiry_notified_for до таблиці users.")
    logging.info("Базу даних успішно ініціалізовано.")


async def add_user(user_id: int, username: str = "", full_name: str = "") -> None:
    """Додавання або оновлення даних користувача."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User).where(User.user_id == user_id))
        user = result.scalar_one_or_none()

        if user is None:
            session.add(
                User(
                    user_id=user_id,
                    username=username or "",
                    full_name=full_name or "",
                    categories_json="[]",
                    is_active=True,
                    expires_at=None,
                )
            )
        else:
            user.username = username or ""
            user.full_name = full_name or ""

        await session.commit()


async def get_all_users() -> list[int]:
    """Отримання списку всіх ID користувачів для розсилки."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User.user_id))
        return list(result.scalars().all())


async def get_users_with_categories(enforce_subscription: bool = False) -> list[tuple[int, list[str]]]:
    """Повертає список кортежів (user_id, обрані_категорії) з урахуванням режиму доступу."""
    now = _utc_now_naive()
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User.user_id, User.categories_json, User.is_active, User.expires_at)
        )
        rows = result.all()

    eligible: list[tuple[int, list[str]]] = []
    for uid, cat_raw, is_active, expires_at in rows:
        if enforce_subscription and not _has_valid_access(is_active, expires_at, now):
            continue
        eligible.append((int(uid), _parse_categories(cat_raw)))
    return eligible


async def get_user_access_info(user_id: int) -> dict:
    """Повертає статус доступу конкретного користувача."""
    now = _utc_now_naive()
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User.is_active, User.expires_at).where(User.user_id == user_id)
        )
        row = result.first()

    if row is None:
        return {"is_active": True, "expires_at": None, "has_access": True}

    is_active, expires_at = row
    return {
        "is_active": bool(is_active),
        "expires_at": expires_at,
        "has_access": _has_valid_access(is_active, expires_at, now),
    }


async def get_user_details(user_id: int) -> dict | None:
    """Повертає детальну картку користувача для адміна."""
    now = _utc_now_naive()
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User).where(User.user_id == user_id))
        user = result.scalar_one_or_none()

    if user is None:
        return None

    return {
        "user_id": int(user.user_id),
        "username": user.username or "",
        "full_name": user.full_name or "",
        "categories": _parse_categories(user.categories_json),
        "is_active": bool(user.is_active),
        "expires_at": user.expires_at,
        "created_at": user.created_at,
        "has_access": _has_valid_access(user.is_active, user.expires_at, now),
    }


async def set_user_subscription(user_id: int, days: int | None = None, is_active: bool = True) -> datetime | None:
    """Встановлює статус доступу користувача. Якщо days задано — подовжує від поточної дати або від поточного expires_at."""
    now = _utc_now_naive()
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User).where(User.user_id == user_id))
        user = result.scalar_one_or_none()
        if user is None:
            user = User(user_id=user_id, username="", full_name="", categories_json="[]")
            session.add(user)

        user.is_active = is_active
        if not is_active:
            user.expires_at = now
            user.expiry_notified_for = None
        elif days is not None:
            base_dt = user.expires_at if (user.expires_at and user.expires_at > now) else now
            user.expires_at = base_dt + timedelta(days=days)
            user.expiry_notified_for = None
        else:
            user.expires_at = None
            user.expiry_notified_for = None

        await session.commit()
        return user.expires_at


async def get_expiring_subscriptions(within_hours: int = 48) -> list[dict]:
    """Повертає активних користувачів, у яких доступ закінчується в межах найближчих N годин і ще не нагадувалося."""
    now = _utc_now_naive()
    horizon = now + timedelta(hours=within_hours)

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User).where(
                User.is_active.is_(True),
                User.expires_at.is_not(None),
                User.expires_at > now,
                User.expires_at <= horizon,
            )
        )
        users = result.scalars().all()

    expiring: list[dict] = []
    for u in users:
        if u.expiry_notified_for is not None and u.expires_at is not None:
            if abs((u.expiry_notified_for - u.expires_at).total_seconds()) < 60:
                continue
        expiring.append({
            "user_id": int(u.user_id),
            "username": u.username or "",
            "full_name": u.full_name or "",
            "expires_at": u.expires_at,
        })
    return expiring


async def mark_expiry_notified(user_id: int, expires_at: datetime) -> None:
    """Фіксує, що нагадування про поточний термін expires_at уже надіслано."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User).where(User.user_id == user_id))
        user = result.scalar_one_or_none()
        if user is not None:
            user.expiry_notified_for = expires_at
            await session.commit()


async def record_job_feedback(user_id: int, job_id: str, action: str) -> dict:
    """Зберігає реакцію користувача ('taken' або 'skip') та повертає інформацію про замовлення."""
    now = _utc_now_naive()
    async with AsyncSessionLocal() as session:
        res_fb = await session.execute(
            select(JobFeedback).where(
                JobFeedback.user_id == user_id,
                JobFeedback.job_id == job_id,
            )
        )
        fb = res_fb.scalar_one_or_none()
        if fb is None:
            session.add(
                JobFeedback(
                    user_id=user_id,
                    job_id=job_id,
                    action=action,
                    updated_at=now,
                )
            )
        else:
            fb.action = action
            fb.updated_at = now

        res_job = await session.execute(select(JobItem).where(JobItem.job_id == job_id))
        job = res_job.scalar_one_or_none()
        await session.commit()

    return {
        "title": job.title if job else "Замовлення",
        "source": job.source if job else "",
        "link": job.link if job else "",
    }


async def get_feedback_stats() -> dict[str, int]:
    """Повертає загальну кількість реакцій користувачів на заявки."""
    async with AsyncSessionLocal() as session:
        taken = await session.scalar(
            select(func.count()).select_from(JobFeedback).where(JobFeedback.action == "taken")
        )
        skip = await session.scalar(
            select(func.count()).select_from(JobFeedback).where(JobFeedback.action == "skip")
        )
    return {
        "taken": int(taken or 0),
        "skip": int(skip or 0),
    }


async def get_users_stats() -> dict:
    """Повертає статистику користувачів, підписок та фільтрів категорій."""
    now = _utc_now_naive()
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User.categories_json, User.is_active, User.expires_at)
        )
        rows = result.all()

    total = len(rows)
    active_access = 0
    all_cats_users = 0
    filtered_users = 0
    by_category: dict[str, int] = {}

    for raw, is_active, expires_at in rows:
        if _has_valid_access(is_active, expires_at, now):
            active_access += 1
        cats = _parse_categories(raw)
        if not cats:
            all_cats_users += 1
        else:
            filtered_users += 1
            for cat in cats:
                by_category[cat] = by_category.get(cat, 0) + 1

    return {
        "total": total,
        "active_access": active_access,
        "all_cats_users": all_cats_users,
        "filtered_users": filtered_users,
        "by_category": by_category,
    }


async def get_db_diagnostics() -> dict:
    """Повертає технічну діагностику БД: діалект та кількість записів у таблицях."""
    async with AsyncSessionLocal() as session:
        users_count = await session.scalar(select(func.count()).select_from(User))
        jobs_count = await session.scalar(select(func.count()).select_from(JobItem))
        sent_count = await session.scalar(select(func.count()).select_from(SentJob))
        client_orders_pending = await session.scalar(
            select(func.count()).select_from(ClientOrder).where(ClientOrder.status == "pending")
        )

    return {
        "dialect": "PostgreSQL" if _is_postgres() else "SQLite",
        "users_count": int(users_count or 0),
        "jobs_count": int(jobs_count or 0),
        "sent_count": int(sent_count or 0),
        "client_orders_pending": int(client_orders_pending or 0),
    }


async def cleanup_old_records(days: int = 30) -> dict[str, int]:
    """Видаляє записи старше N днів із sent_jobs та jobs."""
    cutoff = _utc_now_naive() - timedelta(days=days)
    async with AsyncSessionLocal() as session:
        res_sent = await session.execute(delete(SentJob).where(SentJob.sent_at < cutoff))
        res_jobs = await session.execute(delete(JobItem).where(JobItem.created_at < cutoff))
        await session.commit()

    deleted_sent = int(res_sent.rowcount or 0)
    deleted_jobs = int(res_jobs.rowcount or 0)
    if deleted_sent or deleted_jobs:
        logging.info(
            f"Очищення БД (>{days} днів): видалено sent_jobs={deleted_sent}, jobs={deleted_jobs}."
        )
    return {"deleted_sent": deleted_sent, "deleted_jobs": deleted_jobs}


async def get_user_categories(user_id: int) -> list[str]:
    """Повертає список обраних категорій користувача ([] = усі категорії)."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User.categories_json).where(User.user_id == user_id)
        )
        raw = result.scalar_one_or_none()
        return _parse_categories(raw)


async def toggle_user_category(user_id: int, category: str) -> list[str]:
    """Вмикає або вимикає категорію для користувача та повертає актуальний список."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User).where(User.user_id == user_id))
        user = result.scalar_one_or_none()
        if user is None:
            user = User(user_id=user_id, username="", full_name="", categories_json="[]")
            session.add(user)

        cats = _parse_categories(user.categories_json)
        if category in cats:
            cats.remove(category)
        else:
            cats.append(category)

        user.categories_json = json.dumps(cats, ensure_ascii=False)
        await session.commit()
        return cats


async def reset_user_categories(user_id: int) -> list[str]:
    """Скидає фільтр категорій (повертає до режиму 'Усі категорії')."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User).where(User.user_id == user_id))
        user = result.scalar_one_or_none()
        if user is None:
            user = User(user_id=user_id, username="", full_name="", categories_json="[]")
            session.add(user)
        else:
            user.categories_json = "[]"

        await session.commit()
        return []


async def save_job(job: dict) -> bool:
    """Зберігає замовлення. Повертає True, якщо воно нове, False — якщо вже було."""
    job_id = str(job.get("id", "")).strip()
    if not job_id:
        return False

    async with AsyncSessionLocal() as session:
        stmt = (
            _upsert_stmt(JobItem)
            .values(
                job_id=job_id,
                source=str(job.get("source", "")),
                title=str(job.get("title", "")),
                description=str(job.get("description", "")),
                budget=str(job.get("budget", "Не вказано")),
                address=str(job.get("address", "м. Дніпро")),
                customer=str(job.get("customer", "Не вказано")),
                contact_person=str(job.get("contact_person", "-")),
                phone=str(job.get("phone", "-")),
                link=str(job.get("link", "")),
            )
            .on_conflict_do_nothing(index_elements=["job_id"])
        )
        res = await session.execute(stmt)
        await session.commit()
        return bool(res.rowcount and res.rowcount > 0)


async def is_job_sent(job_id: str) -> bool:
    """Перевірка, чи відправлялося вже це замовлення."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(SentJob.job_id).where(SentJob.job_id == job_id)
        )
        return result.scalar_one_or_none() is not None


async def mark_job_sent(job_id: str) -> None:
    """Позначення замовлення як надісланого."""
    async with AsyncSessionLocal() as session:
        stmt = (
            _upsert_stmt(SentJob)
            .values(job_id=job_id)
            .on_conflict_do_nothing(index_elements=["job_id"])
        )
        await session.execute(stmt)
        await session.commit()


async def create_client_order(
    client_tg_id: int,
    client_username: str | None,
    category: str,
    description: str,
    location: str,
    budget: str,
    contacts: str,
    photo_file_id: str | None = None,
) -> ClientOrder:
    """Створює нову заявку від клієнта у статусі 'pending'."""
    async with AsyncSessionLocal() as session:
        order = ClientOrder(
            client_tg_id=client_tg_id,
            client_username=client_username or "",
            category=category,
            description=description,
            location=location,
            budget=budget,
            contacts=contacts,
            photo_file_id=photo_file_id,
            status="pending",
        )
        session.add(order)
        await session.commit()
        await session.refresh(order)
        return order


async def get_client_order(order_id: int) -> ClientOrder | None:
    """Повертає заявку клієнта за ID."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(ClientOrder).where(ClientOrder.id == order_id))
        return result.scalar_one_or_none()


async def set_client_order_status(order_id: int, status: str) -> None:
    """Оновлює статус заявки клієнта ('pending' | 'approved' | 'rejected')."""
    async with AsyncSessionLocal() as session:
        await session.execute(
            update(ClientOrder).where(ClientOrder.id == order_id).values(status=status)
        )
        await session.commit()