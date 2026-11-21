import os
from dotenv import load_dotenv
from telethon import TelegramClient, events
from parser.scrapper import save_and_notify_order

load_dotenv()

API_ID = int(os.getenv("TELEGRAM_API_ID", 0))
API_HASH = os.getenv("TELEGRAM_API_HASH", "")

# Публичные каналы или чаты Днепра для мониторинга заказов
TARGET_CHANNELS = [
    "rabota_dnepr",          # Пример канала с работой
    "remont_dnipro_chat"     # Пример чата по ремонту
]

client = TelegramClient('builder_parser_session', API_ID, API_HASH)

async def start_telegram_parser(bot):
    @client.on(events.NewMessage(chats=TARGET_CHANNELS))
    async def handler(event):
        raw_text = event.message.message
        if raw_text and len(raw_text) > 10:
            print(f"📥 Новое сообщение из канала: {raw_text[:50]}...")
            await save_and_notify_order(bot, raw_text, source="Telegram Channel")

    print("🚀 Автоматический парсер Telegram запущен!")
    await client.start()