import os
from telethon import TelegramClient
from dotenv import load_dotenv

# Завантажуємо змінні середовища з файлу .env
load_dotenv()

# Отримуємо api_id та api_hash
api_id_raw = os.getenv("API_ID")
api_hash = os.getenv("API_HASH")

if not api_id_raw or not api_hash:
    print("❌ Помилка: У файлі .env не знайдено API_ID або API_HASH!")
    exit(1)

api_id = int(api_id_raw)
api_hash = api_hash.strip()

# Створюємо клієнт Telethon (файл сесії збережеться як session_name.session)
client = TelegramClient('session_name', api_id, api_hash)

async def main():
    me = await client.get_me()
    print(f"✅ Успішна авторизація! Вхід виконано як: {me.first_name} (ID: {me.id})")

if __name__ == "__main__":
    with client:
        client.loop.run_until_complete(main())