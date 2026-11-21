import httpx
from bs4 import BeautifulSoup
from parser.scrapper import save_and_notify_order

# Настройки заголовков для имитации обычного браузера
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept-Language": "uk-UA,uk;q=0.9,en-US;q=0.8,en;q=0.7",
}

async def parse_olx_orders(client, bot) -> int:
    """Парсинг свежих объявлений с OLX Днепр"""
    url = "https://www.olx.ua/d/uk/uslugi/stroitelstvo-remont/dnepr/"
    count = 0
    try:
        response = await client.get(url)
        if response.status_code == 200:
            soup = BeautifulSoup(response.text, "html.parser")
            listings = soup.select("div[data-cy='l-card']")
            for item in listings[:3]:
                title_elem = item.find("h6")
                link_elem = item.find("a")
                if title_elem:
                    text = title_elem.get_text(strip=True)
                    if link_elem and link_elem.get("href"):
                        href = link_elem.get("href")
                        full_link = href if href.startswith("http") else f"https://www.olx.ua{href}"
                        text += f" | Джерело OLX: {full_link}"
                    await save_and_notify_order(bot, text, source="Web OLX")
                    count += 1
    except Exception as e:
        print(f"⚠️ Ошибка парсинга OLX: {e}")
    return count

async def parse_kabanchik_orders(client, bot) -> int:
    """Парсинг заказов по строительству с Kabanchik Днепр"""
    url = "https://kabanchik.ua/ua/dnepr/category/stroitelnye-raboty"
    count = 0
    try:
        response = await client.get(url)
        if response.status_code == 200:
            soup = BeautifulSoup(response.text, "html.parser")
            # Поиск карточек заказов на Кабанчике
            tasks = soup.select("div.task-card, div.kn-task-card")
            for task in tasks[:3]:
                title = task.select_one(".task-card__title, .kn-task-card__title")
                if title:
                    text = title.get_text(strip=True)
                    await save_and_notify_order(bot, text, source="Web Kabanchik")
                    count += 1
    except Exception as e:
        print(f"⚠️ Ошибка парсинга Kabanchik: {e}")
    return count

async def parse_website_orders(bot):
    """Единая функция-хаб для запуска парсинга всех сайтов подряд"""
    print("🌐 Запуск мульти-сайтового веб-парсера (OLX, Kabanchik)...")
    
    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, timeout=12.0) as client:
        olx_count = await parse_olx_orders(client, bot)
        kabanchik_count = await parse_kabanchik_orders(client, bot)
        
        total = olx_count + kabanchik_count
        print(f"✅ Мульти-парсер завершил работу. Всего обработано заказов: {total}")
        return total