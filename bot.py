import asyncio
import logging
import hashlib
from aiogram import Bot, Dispatcher, types
from aiogram.filters import CommandStart
from aiogram.enums import ParseMode
from aiogram.client.default import DefaultBotProperties

import config
from database import init_db, add_user, get_all_users, is_job_sent, mark_job_sent
from filters import is_construction_project, is_valid_dnipro_region
from sources import get_all_jobs

logging.basicConfig(level=logging.INFO)

bot = Bot(
    token=config.BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher()


def generate_fallback_id(job: dict) -> str:
    base_str = str(job.get("link") or job.get("title") or job.get("description", ""))
    return hashlib.md5(base_str.encode("utf-8")).hexdigest()


@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    user_id = message.from_user.id
    username = message.from_user.username or ""
    full_name = message.from_user.full_name or ""

    add_user(user_id, username, full_name)

    welcome_text = (
        "<b>Вітаємо у моніторингу будівельних замовлень Дніпра!</b>\n\n"
        "Бот працює в автономному режимі та збирає замовлення з державних тендерів "
        "(Prozorro), комерційних майданчиків та приватних оголошень (OLX, Kabanchik).\n\n"
        "Усі нові замовлення по Дніпру надходитимуть сюди автоматично."
    )
    await message.answer(welcome_text)


def format_job_message(job: dict) -> str:
    source = job.get("source", "Невідоме джерело")
    title = job.get("title", "Без назви")
    desc = job.get("description", "Опис відсутній")
    budget = job.get("budget", "Не вказано")
    address = job.get("address", "м. Дніпро")
    customer = job.get("customer", "Не вказано")
    contact_person = job.get("contact_person", "Дивіться на сайті")
    phone = job.get("phone", "Не вказано")
    link = job.get("link", "")

    msg = (
        f"🏗 <b>{title}</b>\n\n"
        f"📍 <b>Локація:</b> {address}\n"
        f"💰 <b>Бюджет:</b> {budget}\n"
        f"🏢 <b>Замовник:</b> {customer}\n"
        f"👤 <b>Контакт:</b> {contact_person} ({phone})\n"
        f"ℹ️ <b>Джерело:</b> {source}\n\n"
        f"📝 <b>Опис:</b> {desc[:300]}...\n\n"
        f"🔗 <a href='{link}'>Переглянути замовлення</a>"
    )
    return msg


async def check_all_sources():
    users = get_all_users()
    if not users:
        logging.info("Немає зареєстрованих користувачів для розсилки.")
        return

    collected_jobs = await get_all_jobs()
    logging.info(f"Зібрано {len(collected_jobs)} замовлень для перевірки.")

    for job in collected_jobs:
        job_id = str(job.get("id") or generate_fallback_id(job))

        if is_job_sent(job_id):
            continue

        title = job.get("title", "")
        desc = job.get("description", "")
        address = job.get("address", "")

        if not is_construction_project(title, desc) or not is_valid_dnipro_region(title, desc, address):
            continue

        text = format_job_message(job)

        for user_id in users:
            try:
                await bot.send_message(user_id, text)
                await asyncio.sleep(0.05)
            except Exception as e:
                logging.error(f"Помилка надсилання користувачу {user_id}: {e}")

        mark_job_sent(job_id)


async def scheduled_scanner():
    while True:
        try:
            logging.info("Запуск сканування джерел за розкладом...")
            await check_all_sources()
        except Exception as e:
            logging.error(f"Помилка під час сканування: {e}")
        
        await asyncio.sleep(300)


async def main():
    init_db()
    logging.info("Базу даних ініціалізовано.")
    logging.info("🚀 Автономний будівельний моніторинг з обліком користувачів запущено!")
    
    asyncio.create_task(scheduled_scanner())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())