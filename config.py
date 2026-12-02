import os
from dotenv import load_dotenv

load_dotenv(override=True)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise RuntimeError(
        "Не задан BOT_TOKEN! Добавьте BOT_TOKEN=... в файл .env в корне проекта."
    )

DB_URL = os.getenv("DB_URL", "sqlite+aiosqlite:///remont_dnipro.db").strip()