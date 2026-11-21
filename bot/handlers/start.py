import math
from aiogram import Router, F, Bot
from aiogram.types import Message, CallbackQuery
from aiogram.filters import CommandStart, Command
from sqlalchemy import select, func, desc
from database.connection import async_session
from database.models import User, Order
from bot.keyboards.inline import (
    get_specialization_keyboard, 
    get_districts_keyboard,
    get_feed_navigation_keyboard
)
from parser.scrapper import save_and_notify_order
from parser.web_scrapper import parse_website_orders

router = Router()

@router.message(CommandStart())
async def cmd_start(message: Message):
    user_id = message.from_user.id
    user_name = message.from_user.first_name

    async with async_session() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()

        if not user:
            new_user = User(id=user_id, name=user_name)
            session.add(new_user)
            await session.commit()

    await message.answer(
        f"Привіт, {user_name}! 🛠\n\n"
        f"Вітаю в боті **БудДніпро | Закази для майстрів**.\n"
        f"Тут ти будеш отримувати актуальні замовлення по ремонту та будівництву в Дніпрі.\n\n"
        f"**Крок 1 із 2:** Обери свою основну спеціалізацію:",
        reply_markup=get_specialization_keyboard(),
        parse_mode="Markdown"
    )

@router.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "🛠 **Довідка по боту БудДніпро:**\n\n"
        "1️⃣ **/start** — Налаштувати свій профіль (обрати спеціалізацію та район).\n"
        "2️⃣ **/feed** — 🌊 **Живий загальний потік замовлень** (усі свіжі замовлення з усіх груп та сайтів підряд).\n"
        "3️⃣ **Автоматичний збір:** Додай бота у будівельні чати — він автоматично читатиме й надсилатиме замовлення.\n"
        "4️⃣ **/test_order** — Перевірити тестову розсилку.\n"
        "5️⃣ **/test_web** — Запустити веб-парсер.",
        parse_mode="Markdown"
    )

@router.message(Command("feed"))
async def cmd_feed(message: Message):
    """Викликає загальний потік усіх замовлень"""
    await show_feed_page(message, page=1)

async def show_feed_page(event: Message | CallbackQuery, page: int = 1):
    """Відображення сторінки живого потоку замовлень з пагінацією"""
    orders_per_page = 5
    offset = (page - 1) * orders_per_page

    async with async_session() as session:
        # Отримуємо загальну кількість замовлень
        total_orders_stmt = select(func.count(Order.id))
        total_result = await session.execute(total_orders_stmt)
        total_orders = total_result.scalar() or 0

        if total_orders == 0:
            msg_text = "🌊 **Загальний потік замовлень порожній.**\n\nЗараз немає збережених замовлень у базі."
            if isinstance(event, CallbackQuery):
                try:
                    await event.message.edit_text(msg_text, parse_mode="Markdown")
                except Exception:
                    pass
            else:
                await event.answer(msg_text, parse_mode="Markdown")
            return

        total_pages = math.ceil(total_orders / orders_per_page)
        page = max(1, min(page, total_pages))

        # Запитуємо свіжі замовлення з бази
        stmt = select(Order).order_by(desc(Order.created_at)).limit(orders_per_page).offset(offset)
        result = await session.execute(stmt)
        orders = result.scalars().all()

    # Формуємо текст живого потоку
    feed_text = f"🌊 **Жива стрічка замовлень (Сторінка {page} з {total_pages})**\n"
    feed_text += "─────────────────────────\n\n"

    for order in orders:
        time_str = order.created_at.strftime("%H:%M") if order.created_at else ""
        feed_text += (
            f"🛠 **{order.specialization_tag}** | 📍 {order.district} ({time_str})\n"
            f"🌐 **Джерело:** {order.source}\n"
            f"📝 {order.raw_text}\n"
            f"📞 **Контакт:** {order.contact_info if order.contact_info else 'У тексті'}\n"
            f"─────────────────────────\n"
        )

    reply_markup = get_feed_navigation_keyboard(page, total_pages)

    if isinstance(event, CallbackQuery):
        try:
            await event.message.edit_text(feed_text, reply_markup=reply_markup, parse_mode="Markdown")
        except Exception:
            # М'яко перехоплюємо помилку Telegram "Message is not modified", якщо вміст не змінився
            pass
    else:
        await event.answer(feed_text, reply_markup=reply_markup, parse_mode="Markdown")

@router.callback_query(F.data.startswith("feed_page_"))
async def process_feed_page(callback: CallbackQuery):
    page = int(callback.data.split("_")[-1])
    
    # Виводимо коротке спливаюче сповіщення
    await callback.answer("🔄 Оновлення стрічки...", show_alert=False)
    
    # Перемальовуємо сторінку
    await show_feed_page(callback, page=page)

@router.callback_query(F.data == "feed_ignore")
async def process_feed_ignore(callback: CallbackQuery):
    await callback.answer()

@router.callback_query(F.data.startswith("spec_"))
async def process_specialization(callback: CallbackQuery):
    user_id = callback.from_user.id
    spec_map = {
        "spec_painter": "Маляр / Штукатур",
        "spec_tiler": "Плиточник",
        "spec_electrician": "Електрик",
        "spec_plumber": "Сантехнік",
        "spec_builder": "Общестроительные",
        "spec_handyman": "Разнорабочий"
    }
    selected_spec = spec_map.get(callback.data, "Невідомо")

    async with async_session() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if user:
            user.specialization = selected_spec
            await session.commit()

    await callback.answer()
    await callback.message.edit_text(
        f"✅ Спеціалізація: **{selected_spec}** збережена!\n\n"
        f"**Крок 2 із 2:** Тепер обери район, де тобі зручно працювати:",
        reply_markup=get_districts_keyboard(),
        parse_mode="Markdown"
    )

@router.callback_query(F.data.startswith("dist_"))
async def process_district(callback: CallbackQuery):
    user_id = callback.from_user.id
    dist_map = {
        "dist_right": "Правый берег",
        "dist_left": "Левый берег",
        "dist_all": "Весь Днепр и пригород"
    }
    selected_dist = dist_map.get(callback.data, "Весь Днепр")

    async with async_session() as session:
        result = await session.execute(select(User).where(User.id == user_id))
        user = result.scalar_one_or_none()
        if user:
            user.district = selected_dist
            await session.commit()

    await callback.answer()
    await callback.message.edit_text(
        f"🎉 **Профіль успішно налаштовано!**\n\n"
        f"👷 Спеціалізація: **{user.specialization if user else 'Обрано'}**\n"
        f"📍 Район: **{selected_dist}**\n\n"
        f"Бот готовий! Окрім особистих сповіщень, ти можеш у будь-який момент відкрити загальний потік за допомогою команди **/feed**.",
        parse_mode="Markdown"
    )

@router.message(F.text.startswith("/test_order"))
async def cmd_test_order(message: Message, bot: Bot):
    sample_text = "Потрібно покласти кахель та плитку у ванній на Перемозі (Правий берег). Обсяг 25 м2. Тел: 0671234567"
    order = await save_and_notify_order(bot, sample_text, source="Тест OLX")
    await message.answer("⚙️ **Тестове замовлення оброблено та додано в базу!**", parse_mode="Markdown")

@router.message(F.text.startswith("/test_web"))
async def cmd_test_web(message: Message, bot: Bot):
    await message.answer("🌐 Запускаю парсинг... Чекай результат!")
    try:
        await parse_website_orders(bot)
        await message.answer("✅ Парсинг завершено!")
    except Exception as e:
        await message.answer(f"❌ Помилка парсингу: {e}")

@router.message(F.text & ~F.text.startswith("/"))
async def handle_incoming_order_text(message: Message, bot: Bot):
    raw_text = message.text
    chat_type = message.chat.type
    
    if chat_type in ["group", "supergroup"]:
        construction_keywords = [
            "ремонт", "буді", "буд", "квартир", "плит", "електрик", "сантех", 
            "маляр", "штукатур", "кафель", "розетк", "проводк", "труб", "отоплен", 
            "стяжк", "фасад", "дах", "крівл", "бетон", "дн", "днепр", "дніпр", "заказ", "замовлен"
        ]
        text_lower = raw_text.lower()
        if not any(kw in text_lower for kw in construction_keywords) or len(raw_text) < 25:
            return
        
        source_name = f"Telegram Чат ({message.chat.title or 'Група'})"
    else:
        source_name = "Адмін (Особисті)"

    order = await save_and_notify_order(bot, raw_text, source=source_name)
    
    if chat_type == "private":
        await message.answer(
            f"✅ **Замовлення успішно опрацьовано та додано в загальний потік!**\n\n"
            f"🛠 Спеціалізація: **{order.specialization_tag}**\n"
            f"📍 Район: **{order.district}**\n"
            f"📞 Телефон: **{order.contact_info if order.contact_info else 'Не знайдено'}**",
            parse_mode="Markdown"
        )