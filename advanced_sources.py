import asyncio
import logging
import hashlib
from curl_cffi import requests as AsyncClient
from bs4 import BeautifulSoup
from filters import is_construction_project, is_valid_dnipro_region, extract_volume_info, get_category_tags

logging.basicConfig(level=logging.INFO)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "uk-UA,uk;q=0.9,en-US;q=0.8,en;q=0.7",
}

def generate_id(link_or_title: str) -> str:
    return hashlib.md5(link_or_title.encode('utf-8')).hexdigest()

async def fetch_openprocurement_tenders():
    """ Парсинг державних тендерів Prozorro / OpenProcurement """
    tenders = []
    url = "https://public.api.openprocurement.org/api/2.5/tenders?descending=1"
    
    try:
        response = await asyncio.to_thread(AsyncClient.get, url, headers=HEADERS, timeout=10)
        if response.status_code == 200:
            data = response.json().get('data', [])
            for item in data[:15]:
                tender_id = item.get('id')
                t_url = f"https://public.api.openprocurement.org/api/2.5/tenders/{tender_id}"
                t_res = await asyncio.to_thread(AsyncClient.get, t_url, headers=HEADERS, timeout=10)
                if t_res.status_code == 200:
                    t_data = t_res.json().get('data', {})
                    title = t_data.get('title', '')
                    desc = t_data.get('description', '')
                    
                    items_info = t_data.get('items', [])
                    address = ""
                    if items_info and 'deliveryAddress' in items_info[0]:
                        addr_obj = items_info[0]['deliveryAddress']
                        address = f"{addr_obj.get('region', '')} {addr_obj.get('locality', '')} {addr_obj.get('streetAddress', '')}"
                    
                    if is_construction_project(title, desc) and is_valid_dnipro_region(title, desc, address):
                        budget = t_data.get('value', {}).get('amount', 0)
                        procuring_entity = t_data.get('procuringEntity', {}).get('name', 'Державний замовник')
                        contact = t_data.get('procuringEntity', {}).get('contactPoint', {})
                        link = f"https://prozorro.gov.ua/tender/{t_data.get('tenderID', tender_id)}"
                        
                        tenders.append({
                            'id': generate_id(link),
                            'source': 'Prozorro / Державні закупівлі',
                            'title': title,
                            'description': desc or 'Опис відсутній у короткій картці',
                            'budget': f"{budget:,.2f} UAH" if budget else "Не вказано",
                            'address': address or "м. Дніпро / область",
                            'customer': procuring_entity,
                            'contact_person': contact.get('name', 'Відповідальна особа'),
                            'phone': contact.get('telephone', 'Не вказано'),
                            'email': contact.get('email', 'Не вказано'),
                            'link': link
                        })
    except Exception as e:
        logging.error(f"Помилка при парсингу Prozorro: {e}")
            
    return tenders


async def fetch_olx_jobs():
    """ Парсинг оголошень з OLX Дніпро """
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
                        'id': generate_id(link or title),
                        'source': 'OLX Дніпро',
                        'title': title,
                        'description': 'Замовлення з розділу Будівництво / Ремонт на OLX',
                        'budget': 'Договірна',
                        'address': 'м. Дніпро',
                        'customer': 'Приватний замовник (OLX)',
                        'contact_person': 'Дивіться в оголошенні',
                        'phone': 'Перехід на OLX',
                        'email': 'Не вказано',
                        'link': link
                    })
            logging.info(f"Успішно завантажено {len(tenders)} замовлень з OLX.")
        else:
            logging.warning(f"OLX повернув статус: {response.status_code}")
    except Exception as e:
        logging.error(f"Помилка при парсингу OLX: {e}")
            
    return tenders


async def fetch_kabanchik_jobs():
    """ Парсинг замовлень із Kabanchik Дніпро """
    tenders = []
    url = "https://kabanchik.ua/ua/dnepr/category/stroitelnye-raboty"
    
    try:
        response = await asyncio.to_thread(
            AsyncClient.get, url, headers=HEADERS, impersonate="chrome120", timeout=10, allow_redirects=True
        )
        if response.status_code == 200:
            soup = BeautifulSoup(response.text, 'html.parser')
            tasks = soup.find_all('div', class_='task-card') or soup.find_all('li', class_='kn-task-item')
            
            for task in tasks[:10]:
                title_elem = task.find('a')
                if not title_elem:
                    continue
                title = title_elem.text.strip()
                href = title_elem.get('href', '')
                link = f"https://kabanchik.ua{href}" if href.startswith('/') else href
                
                if is_construction_project(title, "") and is_valid_dnipro_region(title, "", "Дніпро"):
                    tenders.append({
                        'id': generate_id(link or title),
                        'source': 'Kabanchik Дніпро',
                        'title': title,
                        'description': 'Приватне замовлення з Кабанчика',
                        'budget': 'Вказано на сайті',
                        'address': 'м. Дніпро',
                        'customer': 'Замовник Kabanchik',
                        'contact_person': 'Вказано в картці',
                        'phone': 'Перейти за посиланням',
                        'email': 'Не вказано',
                        'link': link
                    })
    except Exception as e:
        logging.error(f"Помилка при парсингу Kabanchik: {e}")
            
    return tenders


async def get_advanced_jobs():
    """ Головна функція збору з усіх джерел """
    results = []
    
    tasks = [
        fetch_openprocurement_tenders(),
        fetch_olx_jobs(),
        fetch_kabanchik_jobs()
    ]
    
    data = await asyncio.gather(*tasks, return_exceptions=True)
    
    for res in data:
        if isinstance(res, list):
            results.extend(res)
            
    return results