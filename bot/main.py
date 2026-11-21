import asyncio
import httpx
from aiogram import Bot, Dispatcher, types
from aiogram.filters import Command

# Импортируем наш фильтр из файла filters.py
from filters import is_construction_project

API_TOKEN = "8942982040:AAGo781dK6bUOyPDjp2vfHBJNrAcxAO-D3A"

bot = Bot(token=API_TOKEN)
dp = Dispatcher()

# Мониторинг просмотренных ID, чтобы не отправлять повторы
SEEN_TENDERS = set()


@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    await message.answer(
        "👋 Привет! Я бот для поиска строительных тендеров Prozorro.\n\n"
        "Отправь команду /search чтобы запустить поиск свежих строительных заказов!"
    )


@dp.message(Command("search"))
async def cmd_search(message: types.Message):
    await message.answer("🔍 Ищу актуальные строительные тендеры на Prozorro...")
    
    # Запрос к официальному API Prozorro
    url = "https://public.api.openprocurement.org/api/2.5/tenders?descending=1"
    
    async with httpx.AsyncClient() as client:
        try:
            response = await client.get(url, timeout=10.0)
            if response.status_code != 200:
                await message.answer("⚠️ Ошибка при запросе к сервису Prozorro.")
                return

            data = response.json().get("data", [])
            found_count = 0

            # Проверяем последние тендеры
            for item in data[:30]:
                tender_id = item.get("id")
                if tender_id in SEEN_TENDERS:
                    continue

                # Запрашиваем подробные детали тендера
                detail_url = f"https://public.api.openprocurement.org/api/2.5/tenders/{tender_id}"
                detail_res = await client.get(detail_url, timeout=5.0)
                
                if detail_res.status_code == 200:
                    tender_data = detail_res.json().get("data", {})
                    title = tender_data.get("title", "")
                    description = tender_data.get("description", "")
                    value_info = tender_data.get("value", {})
                    amount = value_info.get("amount", "Не указана")
                    currency = value_info.get("currency", "UAH")

                    # ПРИМЕНЯЕМ НАШ ФИЛЬТР
                    if is_construction_project(title, description):
                        SEEN_TENDERS.add(tender_id)
                        found_count += 1

                        text = (
                            f"📌 **{title}**\n\n"
                            f"💰 **Бюджет:** {amount} {currency}\n"
                            f"🔗 [Ссылка на тендер](https://prozorro.gov.ua/tender/{tender_data.get('tenderID')})"
                        )
                        await message.answer(text, parse_mode="Markdown")

            if found_count == 0:
                await message.answer("👌 Новых строительных тендеров пока не найдено. Попробуйте позже.")

        except Exception as e:
            await message.answer(f"❌ Произошла ошибка при поиске: {e}")


async def main():
    print("Запущен целевой строительный бот Prozorro...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())