import asyncio
import logging
from curl_cffi import requests as AsyncClient
from bs4 import BeautifulSoup
from filters import is_construction_project, is_valid_dnipro_region

logging.basicConfig(level=logging.INFO)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "uk-UA,uk;q=0.9,en-US;q=0.8,en;q=0.7",
}

async def get_commercial_jobs():
    """ Парсинг комерційних оголошень OLX Дніпро """
    tenders = []
    url = "https://www.olx.ua/uk/poslugi/dnepr/"
    
    try:
        response = await asyncio.to_thread(
            AsyncClient.get, url, headers=HEADERS, impersonate="chrome120", timeout=12, allow_redirects=True
        )
        if response.status_code == 200:
            soup = BeautifulSoup(response.text, 'html.parser')
            cards = soup.find_all('div', {'data-cy': 'l-card'})
            
            for card in cards[:10]:
                title_elem = card.find('h6')
                if not title_elem:
                    continue
                title = title_elem.text.strip()
                
                link_elem = card.find('a', href=True)
                link = ""
                if link_elem:
                    href = link_elem['href']
                    link = href if href.startswith('http') else f"https://www.olx.ua{href}"
                
                if is_construction_project(title, "") and is_valid_dnipro_region(title, "", "Дніпро"):
                    tenders.append({
                        'source': 'OLX Дніпро (Комерційні)',
                        'title': title,
                        'description': 'Оголошення з OLX Дніпро',
                        'budget': 'Договірна',
                        'address': 'м. Дніпро',
                        'customer': 'Замовник OLX',
                        'contact_person': 'Дивіться в оголошенні',
                        'phone': 'Перехід на OLX',
                        'email': 'Не вказано',
                        'link': link
                    })
            logging.info(f"Успішно завантажено {len(tenders)} замовлень з commercial_parser.")
        else:
            logging.warning(f"Commercial OLX повернув статус: {response.status_code}")
    except Exception as e:
        logging.error(f"Помилка при парсингу commercial_parser: {e}")
            
    return tenders