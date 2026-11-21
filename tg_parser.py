import asyncio
import logging
import httpx
from bs4 import BeautifulSoup
from filters import is_construction_project, is_valid_dnipro_region, extract_volume_info, get_category_tags

logging.basicConfig(level=logging.INFO)

# Повний набір розширених заголовків Chrome для обходу 403 Forbidden / Cloudflare на OLX
OLX_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "uk-UA,uk;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept-Encoding": "gzip, deflate, br",
    "Cache-Control": "max-age=0",
    "Sec-Ch-Ua": '"Chromium";v="122", "Not(A:Brand";v="24", "Google Chrome";v="122"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
}

async def fetch_olx_private_orders():
    """
    Парсинг приватних будівельних замовлень з OLX Дніпро з обходом блокувань
    """
    tenders = []
    url = "https://www.olx.ua/uk/uslugi/stroitelstvo-remont-uborka/dnepr/"
    
    # Використовуємо AsyncClient з увімкненим HTTP2 та переходом по редиректах
    async with httpx.AsyncClient(headers=OLX_HEADERS, timeout=12.0, follow_redirects=True, http2=True) as client:
        try:
            response = await client.get(url)
            if response.status_code == 200:
                soup = BeautifulSoup(response.text, 'html.parser')
                cards = soup.find_all('div', {'data-cy': 'l-card'})
                
                for card in cards[:15]:
                    title_elem = card.find('h6')
                    if not title_elem:
                        continue
                    title = title_elem.text.strip()
                    
                    link_elem = card.find('a', href=True)
                    link = ""
                    if link_elem:
                        href = link_elem['href']
                        link = href if href.startswith('http') else f"https://www.olx.ua{href}"
                    
                    # Застосовуємо наші оновлені фільтри по Дніпру та будівництву
                    if is_construction_project(title, "") and is_valid_dnipro_region(title, "", "Дніпро"):
                        tags = get_category_tags(title, "")
                        volumes = extract_volume_info(title)
                        
                        tenders.append({
                            'source': 'OLX Дніпро (Приватні)',
                            'title': title,
                            'description': f"Обсяг: {volumes}\nТеги: {tags}",
                            'budget': 'Договірна',
                            'address': 'м. Дніпро',
                            'customer': 'Приватне оголошення OLX',
                            'contact_person': 'Дивіться за посиланням',
                            'phone': 'Перехід на OLX',
                            'email': 'Не вказано',
                            'link': link
                        })
                logging.info(f"З OLX Дніпро успішно отримано {len(tenders)} замовлень.")
            else:
                logging.warning(f"OLX повернув статус {response.status_code}")
        except Exception as e:
            logging.error(f"Помилка при підключенні до OLX: {e}")
            
    return tenders

async def get_tg_channel_jobs():
    """ Головний викликовий метод модуля """
    return await fetch_olx_private_orders()