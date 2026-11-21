import os
from telethon import TelegramClient, events
from dotenv import load_dotenv
from parser.scrapper import save_and_notify_order

load_dotenv()
API_ID = os.getenv("TELEGRAM_API_ID")
API_HASH = os.getenv("TELEGRAM_API_HASH")

# Имя сессии для сохранения авторизации
SESSION_NAME = "dnipro_builder_session"

async def start_telegram_listener(bot):
    """
    Фоновый слушатель Telegram-чатов и групп с заказами.
    Перехватывает новые сообщения в реальном времени и отправляет мастерам.
    """
    if not API_ID or not API_HASH:
        print("⚠️ TELEGRAM_API_ID или TELEGRAM_API_HASH не заданы в .env. Телеграм-парсер пропущен.")
        return

    client = TelegramClient(SESSION_NAME, int(API_ID), API_HASH)
    
    @client.on(events.NewMessage(incoming=True))
    async def handler(event):
        # Проверяем, что сообщение из группы или канала
        if event.is_group or event.is_channel:
            text = event.raw_text
            if text and len(text) > 20: # Фильтруем короткие сообщения
                # Ключевые слова для фильтрации строительного мусора
                keywords = ["ремонт", "буді", "буд", "квартир", "плит", "електрик", "сантех", "маляр", "штукатур", "кафель", "робот", "дн"]
                if any(kw in text.lower() for kw in keywords):
                    print(f"💬 Перехвачено сообщение из Telegram-группы: {text[:50]}...")
                    await save_and_notify_order(bot, text, source="Telegram Group")

    print("🚀 Запуск Telethon-клиента для мониторинга групп...")
    await client.start()
    print("✅ Telethon успешно подключен и слушает чаты в реальном времени!")
    
    # Держим клиент запущенным в фоне
    await client.run_until_disconnected()