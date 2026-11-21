import sqlite3
import logging

DB_NAME = "bot_data.db"

def get_connection():
    return sqlite3.connect(DB_NAME)

def init_db():
    """ Ініціалізація таблиць бази даних """
    with get_connection() as conn:
        cursor = conn.cursor()
        
        # Таблиця користувачів бота
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Таблиця історії надісланих замовлень для запобігання дублюванню
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS sent_jobs (
                job_id TEXT PRIMARY KEY,
                sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        conn.commit()
    logging.info("База даних успішно ініціалізована.")

def add_user(user_id: int, username: str = "", full_name: str = ""):
    """ Додавання або оновлення даних користувача """
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO users (user_id, username, full_name)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username=excluded.username,
                full_name=excluded.full_name
        """, (user_id, username, full_name))
        conn.commit()

def get_all_users() -> list:
    """ Отримання списку всіх ID користувачів для розсилки """
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT user_id FROM users")
        rows = cursor.fetchall()
        return [r[0] for r in rows]

def is_job_sent(job_id: str) -> bool:
    """ Перевірка, чи відправлялося вже це замовлення """
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT 1 FROM sent_jobs WHERE job_id = ?", (job_id,))
        return cursor.fetchone() is not None

def mark_job_sent(job_id: str):
    """ Позначення замовлення як надісланого """
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("INSERT OR IGNORE INTO sent_jobs (job_id) VALUES (?)", (job_id,))
        conn.commit()