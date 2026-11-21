import os
from dotenv import load_dotenv
from telethon import TelegramClient

load_dotenv()

API_ID = int(os.getenv("TELEGRAM_API_ID", 0))
API_HASH = os.getenv("TELEGRAM_API_HASH", "")

client = TelegramClient('builder_parser_session', API_ID, API_HASH)

async def main():
    print("Авторизация в Telegram...")
    await client.start()
    print("Успешно авторизовано! Сессия сохранена.")

if __name__ == '__main__':
    import asyncio
    asyncio.run(main())