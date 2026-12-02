import asyncio
import hashlib
import logging
import os
import re
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F, types
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup
from dotenv import load_dotenv
from sqlalchemy import select

load_dotenv()

import config
from ai_analyzer import (
    GEMINI_MODEL,
    JobAnalysis,
    _is_obvious_spam_or_non_construction,
    analyze_job,
)
from client_orders_flow import CLIENT_ORDER_BTN_TEXT
from client_orders_flow import router as client_orders_router
from database import (
    AsyncSessionLocal,
    JobItem,
    add_user,
    cleanup_old_records,
    get_db_diagnostics,
    get_expiring_subscriptions,
    get_feedback_stats,
    get_user_access_info,
    get_user_categories,
    get_user_details,
    get_users_stats,
    get_users_with_categories,
    init_db,
    is_job_sent,
    mark_expiry_notified,
    mark_job_sent,
    record_job_feedback,
    reset_user_categories,
    save_job,
    set_user_subscription,
    toggle_user_category,
)
from sources import enrich_job_details, get_all_jobs_with_health
from support_flow import SUPPORT_BTN_TEXT
from support_flow import router as support_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

DELAY_BETWEEN_JOBS_SECONDS = 1.5
ZERO_STREAK_ALERT_THRESHOLD = 4
RETENTION_DAYS = 30
CLEANUP_INTERVAL_SECONDS = 86400
EXPIRY_CHECK_INTERVAL_SECONDS = 3600
EXPIRY_REMINDER_HOURS = 48
LAST_24H_LIMIT = 8

# М'який режим: False = доступ відкритий усім (поточний робочий режим);
# True = розсилка тільки користувачам з активним доступом / підпискою
SUBSCRIPTION_MODE = False

CATEGORY_LABELS = {
    "tiling": "Плиточні роботи",
    "painting": "Малярні та оздоблювальні роботи",
    "plumbing": "Сантехніка",
    "electrical": "Електрика",
    "general": "Загальний ремонт / будівництво",
    "other": "Інше",
}

SELECTABLE_CATEGORIES = [
    ("tiling", "Плитка / Керамограніт / Камінь"),
    ("painting", "Маляр-оздоблювальник / ГКЛ"),
    ("plumbing", "Сантехніка"),
    ("electrical", "Електрика"),
    ("general", "Загальний ремонт"),
]


def _get_admin_id() -> int | None:
    raw = os.getenv("ADMIN_ID", "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        logging.warning(f"Некоректний ADMIN_ID у .env: {raw}")
        return None


ADMIN_ID = _get_admin_id()
scan_lock = asyncio.Lock()
zero_streaks: dict[str, int] = {"prozorro": 0, "olx": 0, "kabanchik": 0}
alerted_sources: set[str] = set()
last_scan_info: dict = {
    "timestamp": None,
    "counts": {"prozorro": 0, "olx": 0, "kabanchik": 0},
    "total_collected": 0,
    "already_seen": 0,
    "filtered_pre_ai": 0,
    "filtered_ai": 0,
    "sent_in_last_run": 0,
    "sent_by_category": {},
    "gemini_calls": 0,
    "fallback_calls": 0,
}

bot = Bot(
    token=config.BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML),
)
dp = Dispatcher()
dp.include_router(client_orders_router)
dp.include_router(support_router)


def build_main_reply_keyboard(user_id: int | None = None) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=CLIENT_ORDER_BTN_TEXT)],
            [KeyboardButton(text=SUPPORT_BTN_TEXT)],
        ],
        resize_keyboard=True,
    )


async def notify_admin(text: str) -> None:
    if not ADMIN_ID:
        return
    try:
        await bot.send_message(ADMIN_ID, text)
    except Exception as e:
        logging.error(f"Не вдалося надіслати сповіщення адміну ({ADMIN_ID}): {e}")


async def _track_sources_health(counts: dict[str, int]) -> None:
    down_now: list[str] = []
    recovered_now: list[str] = []

    for source_key, count in counts.items():
        if count == 0:
            zero_streaks[source_key] = zero_streaks.get(source_key, 0) + 1
            if (
                zero_streaks[source_key] >= ZERO_STREAK_ALERT_THRESHOLD
                and source_key not in alerted_sources
            ):
                alerted_sources.add(source_key)
                down_now.append(f"{source_key} ({zero_streaks[source_key]} цикли поспіль по 0)")
        else:
            zero_streaks[source_key] = 0
            if source_key in alerted_sources:
                alerted_sources.remove(source_key)
                recovered_now.append(f"{source_key} (знайдено {count})")

    if down_now:
        msg = (
            "🚨 <b>Увага: підозра на збій парсера!</b>\n\n"
            + "\n".join(f"• {item}" for item in down_now)
            + "\n\nПеревірте доступність сайтів або зміну верстки."
        )
        logging.warning(f"Parser health alert: {', '.join(down_now)}")
        await notify_admin(msg)

    if recovered_now:
        msg = (
            "✅ <b>Роботу джерел відновлено:</b>\n\n"
            + "\n".join(f"• {item}" for item in recovered_now)
        )
        logging.info(f"Parser recovered: {', '.join(recovered_now)}")
        await notify_admin(msg)


def generate_fallback_id(job: dict) -> str:
    base_str = str(job.get("link") or job.get("title") or job.get("description", ""))
    return hashlib.md5(base_str.encode("utf-8")).hexdigest()


def generate_content_dedup_id(job: dict) -> str:
    """Нормалізований ключ за джерелом та очищеним заголовком для відсікання дублів."""
    source = re.sub(r"\s+", " ", str(job.get("source", "")).lower()).strip()
    title = re.sub(r"[^\w\s]", " ", str(job.get("title", "")).lower())
    norm_title = re.sub(r"\s+", " ", title).strip()
    return hashlib.md5(f"norm:{source}:{norm_title}".encode("utf-8")).hexdigest()


def format_completeness_badge(job: dict) -> str:
    """Коротка оцінка повноти заявки: опис, бюджет та локація."""
    desc = str(job.get("description", "")).strip()
    budget = str(job.get("budget", "")).strip().lower()
    address = str(job.get("address", "")).strip()

    has_desc = len(desc) >= 35 and desc.lower() not in ("olx dnipro", "kabanchik dnipro", "prozorro")
    has_budget = bool(budget) and budget not in ("договірна", "на сайті", "не вказано", "-")
    has_addr = bool(address) and address.lower() not in ("м. дніпро", "дніпро", "-")

    parts = []
    parts.append("опис є" if has_desc else "короткий опис")
    parts.append("бюджет вказано" if has_budget else "бюджет не вказано")
    if has_addr:
        parts.append("локація уточнена")
    return " / ".join(parts)


def build_job_feedback_keyboard(job_id: str, selected_action: str | None = None) -> InlineKeyboardMarkup:
    taken_label = "✅ Взято в роботу" if selected_action == "taken" else "✅ Взяв у роботу"
    skip_label = "👎 Відхилено" if selected_action == "skip" else "👎 Не моє"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=taken_label, callback_data=f"fb:taken:{job_id}"),
                InlineKeyboardButton(text=skip_label, callback_data=f"fb:skip:{job_id}"),
            ]
        ]
    )


def build_categories_keyboard(selected: list[str]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    for code, title in SELECTABLE_CATEGORIES:
        checked = "✅ " if code in selected else "⬜ "
        rows.append([
            InlineKeyboardButton(
                text=f"{checked}{title}",
                callback_data=f"cat_toggle:{code}",
            )
        ])
    rows.append([
        InlineKeyboardButton(
            text="📋 Останні замовлення за 24 год",
            callback_data="last_24h",
        )
    ])
    rows.append([
        InlineKeyboardButton(
            text="🔄 Усі категорії (скинути фільтр)",
            callback_data="cat_reset",
        )
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def format_categories_status(selected: list[str]) -> str:
    if not selected:
        return "Зараз обрано: <b>Усі будівельні категорії</b>"
    names = [CATEGORY_LABELS.get(code, code) for code in selected]
    return "Зараз обрано:\n• " + "\n• ".join(names)


def format_access_status(access: dict) -> str:
    if not SUBSCRIPTION_MODE:
        return "Доступ: <b>Відкритий тестовий режим</b>"
    if not access["has_access"]:
        return "Доступ: <b>⛔ Неактивний / термін дії вичерпано</b>"
    exp = access.get("expires_at")
    if exp is None:
        return "Доступ: <b>✅ Активний (безстроково)</b>"
    return f"Доступ: <b>✅ Активний до {exp.strftime('%d.%m.%Y %H:%M')}</b>"


async def get_recent_jobs_24h(limit: int = LAST_24H_LIMIT) -> tuple[list[JobItem], str]:
    """Повертає свіжі замовлення за 24 год; якщо їх мало — добирає останні збережені з БД."""
    cutoff = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=24)
    async with AsyncSessionLocal() as session:
        stmt_24h = (
            select(JobItem)
            .where(JobItem.created_at >= cutoff)
            .order_by(JobItem.created_at.desc(), JobItem.id.desc())
            .limit(limit)
        )
        res_24h = await session.execute(stmt_24h)
        items_24h = list(res_24h.scalars().all())
        if items_24h:
            return items_24h, "за останні 24 години"

        stmt_latest = (
            select(JobItem)
            .order_by(JobItem.id.desc())
            .limit(limit)
        )
        res_latest = await session.execute(stmt_latest)
        items_latest = list(res_latest.scalars().all())
        return items_latest, "останні збережені у базі"


async def send_last_24h_to_chat(chat_id: int, user_id: int) -> None:
    if SUBSCRIPTION_MODE and user_id != ADMIN_ID:
        access = await get_user_access_info(user_id)
        if not access["has_access"]:
            await bot.send_message(
                chat_id,
                "⛔ Доступ до стрічки замовлень завершено. Зверніться до адміністратора для продовження підписки.",
            )
            return

    recent, period_label = await get_recent_jobs_24h(limit=LAST_24H_LIMIT)
    if not recent:
        await bot.send_message(
            chat_id,
            "У базі ще немає збережених замовлень. Спробуйте пізніше або запустіть /scan_now.",
        )
        return

    await bot.send_message(
        chat_id,
        f"📋 <b>Замовлення ({period_label})</b> — показано {len(recent)}:",
    )
    for item in recent:
        job_dict = {
            "id": item.job_id,
            "source": item.source,
            "title": item.title,
            "description": item.description,
            "budget": item.budget,
            "address": item.address,
            "customer": item.customer,
            "contact_person": item.contact_person,
            "phone": item.phone,
            "link": item.link,
        }
        dummy_analysis = JobAnalysis(
            is_real_order=True,
            category="general",
            summary=item.description or item.title,
            confidence=80,
            used_fallback=True,
        )
        text = format_job_message(job_dict, dummy_analysis)
        await bot.send_message(
            chat_id,
            text,
            reply_markup=build_job_feedback_keyboard(item.job_id),
        )
        await asyncio.sleep(0.1)


@dp.message(CommandStart())
async def cmd_start(message: types.Message) -> None:
    if not message.from_user:
        return

    user_id = message.from_user.id
    username = message.from_user.username or ""
    full_name = message.from_user.full_name or ""

    logging.info(f"Отримано /start від user_id={user_id} (@{username})")
    await add_user(user_id, username, full_name)
    selected = await get_user_categories(user_id)

    welcome_text = (
        "<b>Вітаємо у «БудДніпро» — сучасній AI-платформі будівельних замовлень!</b>\n\n"
        "Ми розробили цей сервіс на базі штучного інтелекту, щоб пошук роботи та майстрів у Дніпрі "
        "був швидким, чесним і зручним.\n\n"
        "👷 <b>Майстрам:</b> AI постійно збирає свіжі заявки з Prozorro, OLX та Kabanchik, "
        "очищує їх від реклами й передає вам за обраною спеціалізацією — зв’язуйтесь із замовником напряму.\n"
        "🏠 <b>Замовникам:</b> натисніть <b>«➕ Подати заявку на ремонт»</b>, вкажіть завдання, "
        "бюджет і додайте фото — ми перевіримо заявку та передамо її майстрам.\n"
        "🛠 <b>Є питання?</b> Натисніть <b>«🛠 Технічне питання»</b> — адміністратор відповість вам у боті.\n\n"
        "<i>Створено для вашого комфорту та економії часу!</i>"
    )
    await message.answer(welcome_text, reply_markup=build_main_reply_keyboard(user_id))
    await message.answer("👇 Оберіть ваші напрямки робіт:", reply_markup=build_categories_keyboard(selected))
    logging.info(f"Відповідь на /start надіслано user_id={user_id}")


@dp.message(Command("last24"))
async def cmd_last24(message: types.Message) -> None:
    if not message.from_user:
        return
    await send_last_24h_to_chat(message.chat.id, message.from_user.id)


@dp.callback_query(F.data == "last_24h")
async def on_last_24h_callback(callback: types.CallbackQuery) -> None:
    if not callback.from_user or not callback.message:
        return
    await callback.answer("Завантажую заявки за 24 год...")
    await send_last_24h_to_chat(callback.message.chat.id, callback.from_user.id)


@dp.message(Command("categories"))
async def cmd_categories(message: types.Message) -> None:
    if not message.from_user:
        return

    user_id = message.from_user.id
    await add_user(
        user_id,
        message.from_user.username or "",
        message.from_user.full_name or "",
    )
    selected = await get_user_categories(user_id)
    text = (
        "<b>Налаштування категорій замовлень</b>\n\n"
        f"{format_categories_status(selected)}\n\n"
        "Натисніть на категорію, щоб увімкнути або вимкнути її."
    )
    await message.answer(text, reply_markup=build_categories_keyboard(selected))


@dp.message(Command("stats"))
async def cmd_stats(message: types.Message) -> None:
    if not message.from_user:
        return

    if ADMIN_ID is None or message.from_user.id != ADMIN_ID:
        return

    stats = await get_users_stats()
    fb_stats = await get_feedback_stats()
    by_cat_lines = []
    for code, title in SELECTABLE_CATEGORIES:
        count = stats["by_category"].get(code, 0)
        by_cat_lines.append(f"• {title}: <b>{count}</b>")

    mode_label = "Платний (за підпискою)" if SUBSCRIPTION_MODE else "Відкритий (усім користувачам)"

    text = (
        "<b>📊 Статистика аудиторії БудДніпро</b>\n\n"
        f"🔐 Режим доступу: <b>{mode_label}</b>\n"
        f"👥 Усього користувачів у базі: <b>{stats['total']}</b> "
        f"(з активним доступом: <b>{stats['active_access']}</b>)\n"
        f"🌐 Отримують усі категорії: <b>{stats['all_cats_users']}</b>\n"
        f"🎯 Налаштували свій фільтр: <b>{stats['filtered_users']}</b>\n"
        f"👍 Реакції майстрів: взято в роботу — <b>{fb_stats['taken']}</b>, не моє — <b>{fb_stats['skip']}</b>\n\n"
        "<b>Підписки за категоріями:</b>\n"
        + "\n".join(by_cat_lines)
    )
    await message.answer(text)


@dp.message(Command("status"))
async def cmd_status(message: types.Message) -> None:
    if not message.from_user:
        return

    if ADMIN_ID is None or message.from_user.id != ADMIN_ID:
        return

    diag = await get_db_diagnostics()
    has_gemini_key = bool(os.getenv("GEMINI_API_KEY", "").strip())
    ai_status = f"✅ Підключено ({GEMINI_MODEL})" if has_gemini_key else "⚠️ Не задано ключ (fallback)"
    mode_label = "Підписка (SUBSCRIPTION_MODE=True)" if SUBSCRIPTION_MODE else "Відкритий (SUBSCRIPTION_MODE=False)"

    scan_ts = last_scan_info["timestamp"] or "Ще не завершено перший цикл"
    counts = last_scan_info["counts"]

    def _src_line(key: str, label: str) -> str:
        c = counts.get(key, 0)
        streak = zero_streaks.get(key, 0)
        icon = "🟢" if c > 0 else ("🔴" if streak >= ZERO_STREAK_ALERT_THRESHOLD else "🟡")
        return f"{icon} {label}: <b>{c}</b> (нулів поспіль: {streak})"

    sent_by_cat: dict[str, int] = last_scan_info.get("sent_by_category", {})
    if sent_by_cat:
        cat_sent_str = ", ".join(
            f"{CATEGORY_LABELS.get(k, k)}: {v}" for k, v in sent_by_cat.items()
        )
    else:
        cat_sent_str = "немає"

    text = (
        "<b>🩺 Стан системи БудДніпро</b>\n\n"
        f"🗄 <b>База даних:</b> {diag['dialect']} | <b>Доступ:</b> {mode_label}\n"
        f"👥 Користувачів: <b>{diag['users_count']}</b> | "
        f"Збережено заявок: <b>{diag['jobs_count']}</b> | "
        f"Оброблено ID: <b>{diag['sent_count']}</b> | "
        f"На модерації клієнтів: <b>{diag['client_orders_pending']}</b>\n"
        f"🤖 <b>AI-аналізатор:</b> {ai_status} "
        f"(Gemini: <b>{last_scan_info['gemini_calls']}</b> / fallback: <b>{last_scan_info['fallback_calls']}</b>)\n\n"
        f"⏱ <b>Останній цикл сканування:</b> {scan_ts}\n"
        f"{_src_line('prozorro', 'Prozorro')}\n"
        f"{_src_line('olx', 'OLX Дніпро')}\n"
        f"{_src_line('kabanchik', 'Kabanchik Дніпро')}\n\n"
        "<b>Розбивка останнього циклу:</b>\n"
        f"• Зібрано всього: <b>{last_scan_info['total_collected']}</b>\n"
        f"• Вже були раніше: <b>{last_scan_info['already_seen']}</b>\n"
        f"• Відсіяно фільтром (спам/закупівля/масштаб): <b>{last_scan_info['filtered_pre_ai']}</b>\n"
        f"• Відсіяно AI або без підписників: <b>{last_scan_info['filtered_ai']}</b>\n"
        f"• Надіслано в чат: <b>{last_scan_info['sent_in_last_run']}</b> ({cat_sent_str})"
    )
    await message.answer(text)


@dp.message(Command("user"))
async def cmd_user(message: types.Message) -> None:
    """Адмін-команда: /user <user_id> — перегляд профілю, категорій та доступу."""
    if not message.from_user or ADMIN_ID is None or message.from_user.id != ADMIN_ID:
        return

    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer("Формат: <code>/user user_id</code>")
        return

    try:
        target_id = int(parts[1])
    except ValueError:
        await message.answer("Помилка: user_id має бути числом.")
        return

    info = await get_user_details(target_id)
    if info is None:
        await message.answer(f"Користувача <code>{target_id}</code> не знайдено в базі.")
        return

    uname = f"@{info['username']}" if info["username"] else "—"
    fname = info["full_name"] or "—"
    created = info["created_at"].strftime("%d.%m.%Y %H:%M") if info.get("created_at") else "—"
    exp_str = info["expires_at"].strftime("%d.%m.%Y %H:%M") if info.get("expires_at") else "безстроково"
    active_str = "✅ активний" if info["is_active"] else "⛔ вимкнений"
    access_str = "✅ так" if info["has_access"] else "❌ ні"

    if info["categories"]:
        cats_str = ", ".join(CATEGORY_LABELS.get(c, c) for c in info["categories"])
    else:
        cats_str = "Усі категорії"

    text = (
        f"<b>👤 Профіль користувача <code>{info['user_id']}</code></b>\n\n"
        f"• Ім'я: <b>{fname}</b> ({uname})\n"
        f"• Зареєстрований: <b>{created}</b>\n"
        f"• Статус у БД: <b>{active_str}</b> (доступ зараз: <b>{access_str}</b>)\n"
        f"• Термін дії: <b>{exp_str}</b>\n"
        f"• Категорії: <b>{cats_str}</b>"
    )
    await message.answer(text)


@dp.message(Command("scan_now"))
async def cmd_scan_now(message: types.Message) -> None:
    """Адмін-команда: /scan_now — позачерговий запуск сканування джерел."""
    if not message.from_user or ADMIN_ID is None or message.from_user.id != ADMIN_ID:
        return

    if scan_lock.locked():
        await message.answer("⏳ Сканування вже виконується. Зачекайте завершення та натисніть /status.")
        return

    await message.answer("🔄 Запускаю позачергове сканування джерел...")
    await check_all_sources()
    await message.answer(
        f"✅ Готово. Надіслано нових заявок: <b>{last_scan_info['sent_in_last_run']}</b>. "
        "Деталі — у /status."
    )


@dp.message(Command("grant"))
async def cmd_grant(message: types.Message) -> None:
    """Адмін-команда: /grant <user_id> [днів] — активує або подовжує доступ майстру."""
    if not message.from_user or ADMIN_ID is None or message.from_user.id != ADMIN_ID:
        return

    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer("Формат: <code>/grant user_id [днів]</code>\nПриклад: <code>/grant 123456789 30</code>")
        return

    try:
        target_id = int(parts[1])
        days = int(parts[2]) if len(parts) >= 3 else 30
    except ValueError:
        await message.answer("Помилка: user_id та кількість днів мають бути числами.")
        return

    expires_at = await set_user_subscription(target_id, days=days, is_active=True)
    exp_text = expires_at.strftime("%d.%m.%Y %H:%M") if expires_at else "безстроково"
    await message.answer(f"✅ Доступ для <code>{target_id}</code> активовано до <b>{exp_text}</b>.")


@dp.message(Command("revoke"))
async def cmd_revoke(message: types.Message) -> None:
    """Адмін-команда: /revoke <user_id> — вимикає доступ майстру."""
    if not message.from_user or ADMIN_ID is None or message.from_user.id != ADMIN_ID:
        return

    parts = (message.text or "").split()
    if len(parts) < 2:
        await message.answer("Формат: <code>/revoke user_id</code>")
        return

    try:
        target_id = int(parts[1])
    except ValueError:
        await message.answer("Помилка: user_id має бути числом.")
        return

    await set_user_subscription(target_id, days=None, is_active=False)
    await message.answer(f"⛔ Доступ для <code>{target_id}</code> вимкнено.")


@dp.callback_query(F.data.startswith("fb:"))
async def on_job_feedback(callback: types.CallbackQuery) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return

    parts = callback.data.split(":", maxsplit=2)
    if len(parts) < 3:
        return

    _, action, job_id = parts
    if action not in ("taken", "skip"):
        return

    job_meta = await record_job_feedback(callback.from_user.id, job_id, action)
    try:
        await callback.message.edit_reply_markup(
            reply_markup=build_job_feedback_keyboard(job_id, selected_action=action)
        )
    except Exception:
        pass

    if action == "taken":
        await callback.answer("Зафіксовано: взято в роботу")
        who = (
            f"@{callback.from_user.username}"
            if callback.from_user.username
            else (callback.from_user.full_name or str(callback.from_user.id))
        )
        await notify_admin(
            f"✅ <b>Майстер взяв заявку в роботу</b>\n"
            f"• Користувач: {who} (<code>{callback.from_user.id}</code>)\n"
            f"• Заявка: <b>{job_meta.get('title', 'Замовлення')}</b>\n"
            f"• Джерело: {job_meta.get('source', '-')}"
        )
    else:
        await callback.answer("Позначено як «Не моє»")


@dp.callback_query(F.data.startswith("cat_toggle:"))
async def on_category_toggle(callback: types.CallbackQuery) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return

    code = callback.data.split(":", maxsplit=1)[1]
    selected = await toggle_user_category(callback.from_user.id, code)

    text = (
        "<b>Налаштування категорій замовлень</b>\n\n"
        f"{format_categories_status(selected)}\n\n"
        "Натисніть на категорію, щоб увімкнути або вимкнути її."
    )
    await callback.message.edit_text(text, reply_markup=build_categories_keyboard(selected))
    await callback.answer("Збережено")


@dp.callback_query(F.data == "cat_reset")
async def on_category_reset(callback: types.CallbackQuery) -> None:
    if not callback.from_user or not callback.message:
        return

    selected = await reset_user_categories(callback.from_user.id)
    text = (
        "<b>Налаштування категорій замовлень</b>\n\n"
        f"{format_categories_status(selected)}\n\n"
        "Натисніть на категорію, щоб увімкнути або вимкнути її."
    )
    await callback.message.edit_text(text, reply_markup=build_categories_keyboard(selected))
    await callback.answer("Фільтр скинуто: усі категорії")


def format_job_message(job: dict, analysis: JobAnalysis) -> str:
    source = job.get("source", "Невідоме джерело")
    title = job.get("title", "Без назви")
    budget = job.get("budget", "Не вказано")
    address = job.get("address", "м. Дніпро")
    customer = job.get("customer", "Не вказано")
    contact_person = job.get("contact_person", "-")
    phone = job.get("phone", "-")
    link = job.get("link", "")
    category_title = CATEGORY_LABELS.get(analysis.category, analysis.category)
    completeness = format_completeness_badge(job)

    msg = (
        f"🏗️ <b>{title}</b>\n"
        f"🏷 <b>Категорія:</b> {category_title}\n"
        f"📋 <b>Дані заявки:</b> {completeness}\n\n"
        f"📌 <b>Локація:</b> {address}\n"
        f"💰 <b>Бюджет:</b> {budget}\n"
        f"🏢 <b>Замовник:</b> {customer}\n"
        f"👤 <b>Контакт:</b> {contact_person} ({phone})\n"
        f"ℹ️ <b>Джерело:</b> {source}\n\n"
        f"📝 <b>Суть:</b> {analysis.summary}\n\n"
        f"🔗 <a href='{link}'>Переглянути замовлення</a>"
    )
    return msg


async def check_all_sources() -> None:
    async with scan_lock:
        users = await get_users_with_categories(enforce_subscription=SUBSCRIPTION_MODE)
        if not users:
            logging.info("Немає активних користувачів для розсилки.")
            return

        collected_jobs, counts = await get_all_jobs_with_health()
        await _track_sources_health(counts)
        logging.info(f"Зібрано {len(collected_jobs)} замовлень для перевірки.")

        already_seen = 0
        filtered_pre_ai = 0
        filtered_ai = 0
        sent_this_run = 0
        sent_by_category: dict[str, int] = {}
        gemini_calls = 0
        fallback_calls = 0

        for job in collected_jobs:
            job_id = str(job.get("id") or generate_fallback_id(job))
            job["id"] = job_id
            dedup_id = generate_content_dedup_id(job)

            if await is_job_sent(job_id) or await is_job_sent(dedup_id):
                already_seen += 1
                continue

            if _is_obvious_spam_or_non_construction(job):
                filtered_pre_ai += 1
                logging.info(f"Пропущено спам до завантаження ({job_id}): {job.get('title', '')[:60]}")
                await mark_job_sent(job_id)
                await mark_job_sent(dedup_id)
                continue

            job = await enrich_job_details(job)
            await asyncio.sleep(0.7)

            if _is_obvious_spam_or_non_construction(job):
                filtered_pre_ai += 1
                logging.info(f"Пропущено спам після опису ({job_id}): {job.get('title', '')[:60]}")
                await mark_job_sent(job_id)
                await mark_job_sent(dedup_id)
                continue

            await save_job(job)

            analysis = await analyze_job(job)
            if analysis.used_fallback:
                fallback_calls += 1
            else:
                gemini_calls += 1

            if not analysis.is_real_order:
                filtered_ai += 1
                logging.info(f"Пропущено нерелевантне оголошення ({job_id}): {job.get('title', '')[:60]}")
                await mark_job_sent(job_id)
                await mark_job_sent(dedup_id)
                continue

            recipients = [
                uid for uid, cats in users
                if not cats or analysis.category in cats
            ]
            if not recipients:
                filtered_ai += 1
                logging.info(
                    f"Немає підписників під категорію '{analysis.category}' ({job_id}): {job.get('title', '')[:60]}"
                )
                await mark_job_sent(job_id)
                await mark_job_sent(dedup_id)
                continue

            text = format_job_message(job, analysis)
            feedback_kb = build_job_feedback_keyboard(job_id)
            sent_any = False

            for user_id in recipients:
                try:
                    await bot.send_message(user_id, text, reply_markup=feedback_kb)
                    sent_any = True
                    await asyncio.sleep(0.05)
                except Exception as e:
                    logging.error(f"Помилка надсилання користувачу {user_id}: {e}")

            if sent_any:
                sent_this_run += 1
                sent_by_category[analysis.category] = sent_by_category.get(analysis.category, 0) + 1
                await mark_job_sent(job_id)
                await mark_job_sent(dedup_id)
                await asyncio.sleep(DELAY_BETWEEN_JOBS_SECONDS)

        last_scan_info["timestamp"] = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
        last_scan_info["counts"] = dict(counts)
        last_scan_info["total_collected"] = len(collected_jobs)
        last_scan_info["already_seen"] = already_seen
        last_scan_info["filtered_pre_ai"] = filtered_pre_ai
        last_scan_info["filtered_ai"] = filtered_ai
        last_scan_info["sent_in_last_run"] = sent_this_run
        last_scan_info["sent_by_category"] = sent_by_category
        last_scan_info["gemini_calls"] = gemini_calls
        last_scan_info["fallback_calls"] = fallback_calls

        logging.info(
            f"Підсумок циклу: зібрано={len(collected_jobs)}, вже_було={already_seen}, "
            f"фільтр={filtered_pre_ai}, ai_та_категорії={filtered_ai}, "
            f"надіслано={sent_this_run} ({sent_by_category}), "
            f"gemini={gemini_calls}, fallback={fallback_calls}."
        )


async def scheduled_expiry_reminders() -> None:
    """Нагадує користувачам про закінчення доступу в найближчі 48 годин (коли SUBSCRIPTION_MODE=True)."""
    while True:
        await asyncio.sleep(EXPIRY_CHECK_INTERVAL_SECONDS)
        if not SUBSCRIPTION_MODE:
            continue
        try:
            expiring = await get_expiring_subscriptions(within_hours=EXPIRY_REMINDER_HOURS)
            for item in expiring:
                uid = item["user_id"]
                exp_dt: datetime = item["expires_at"]
                exp_str = exp_dt.strftime("%d.%m.%Y %H:%M")
                try:
                    await bot.send_message(
                        uid,
                        "⏳ <b>Нагадування про доступ до БудДніпро</b>\n\n"
                        f"Ваш активний доступ до стрічки замовлень закінчується <b>{exp_str}</b>. "
                        "Щоб не втратити свіжі заявки, зверніться до адміністратора для подовження.",
                    )
                    await mark_expiry_notified(uid, exp_dt)
                    await asyncio.sleep(0.1)
                except Exception as e:
                    logging.warning(f"Не вдалося надіслати нагадування {uid}: {e}")
        except Exception as e:
            logging.error(f"Помилка під час перевірки терміну підписок: {e}")


async def scheduled_scanner() -> None:
    while True:
        try:
            logging.info("Запуск сканування джерел за розкладом...")
            await check_all_sources()
        except Exception as e:
            logging.error(f"Помилка під час сканування: {e}")
            await notify_admin(f"⚠️ <b>Помилка сканування БудДніпро:</b>\n<code>{e}</code>")

        await asyncio.sleep(300)


async def scheduled_cleanup() -> None:
    while True:
        await asyncio.sleep(CLEANUP_INTERVAL_SECONDS)
        try:
            await cleanup_old_records(days=RETENTION_DAYS)
        except Exception as e:
            logging.error(f"Помилка під час очищення старих записів: {e}")


async def main() -> None:
    await init_db()
    logging.info("Базу даних ініціалізовано.")
    logging.info("🚀 Автономний будівельний моніторинг запущено!")

    asyncio.create_task(scheduled_scanner())
    asyncio.create_task(scheduled_expiry_reminders())
    asyncio.create_task(scheduled_cleanup())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())