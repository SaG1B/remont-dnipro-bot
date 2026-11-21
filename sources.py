import asyncio
import logging
import hashlib
from urllib.parse import quote
from curl_cffi import requests as AsyncClient
from bs4 import BeautifulSoup
from filters import (
    is_construction_project,
    is_valid_dnipro_region,
)

logging.basicConfig(level=logging.INFO)

HEADERS = {
    "User-Agent": "Mozilla/5.0 Chrome/122.0.0.0",
    "Accept-Language": "uk-UA,uk;q=0.9,en;q=0.8",
}

def generate_id(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()

async def fetch_prozorro():
    tenders = []
    base = "https://public.api.openprocurement.org"
    url = f"{base}/api/2.5/tenders?descending=1"
    try:
        res = await asyncio.to_thread(
            AsyncClient.get, url, headers=HEADERS, timeout=10
        )
        if res.status_code == 200:
            items = res.json().get("data", [])
            for item in items[:30]:
                tid = item.get("id")
                t_url = f"{base}/api/2.5/tenders/{tid}"
                t_res = await asyncio.to_thread(
                    AsyncClient.get, t_url, headers=HEADERS, timeout=10
                )
                if t_res.status_code != 200:
                    continue
                t_data = t_res.json().get("data", {})
                title = t_data.get("title", "")
                desc = t_data.get("description", "")
                info = t_data.get("items", [])
                addr = ""
                if info and "deliveryAddress" in info[0]:
                    a = info[0]["deliveryAddress"]
                    addr = f"{a.get('region', '')} {a.get('locality', '')}"

                if is_construction_project(title, desc, source="Prozorro") and is_valid_dnipro_region(title, desc, addr):
                    val = t_data.get("value", {}).get("amount", 0)
                    ent = t_data.get("procuringEntity", {})
                    cust = ent.get("name", "Prozorro")
                    cnt = ent.get("contactPoint", {})
                    t_code = t_data.get("tenderID", tid)
                    link = f"https://prozorro.gov.ua/tender/{t_code}"
                    bud = f"{val:,.2f} UAH" if val else "Не вказано"

                    tenders.append({
                        "id": generate_id(link),
                        "source": "Prozorro",
                        "title": title,
                        "description": desc or "Prozorro",
                        "budget": bud,
                        "address": addr or "м. Дніпро",
                        "customer": cust,
                        "contact_person": cnt.get("name", "-"),
                        "phone": cnt.get("telephone", "-"),
                        "email": cnt.get("email", "-"),
                        "link": link,
                    })
            logging.info(f"Prozorro: {len(tenders)}")
    except Exception as e:
        logging.error(f"Prozorro error: {e}")
    return tenders

async def fetch_olx():
    tenders = []
    seen = set()
    queries = [
        "шукаю майстра дніпро",
        "ищу мастера днепр",
        "потрібен плиточник дніпро",
    ]
    try:
        for q in queries:
            slug = quote(q.replace(" ", "-"))
            url = f"https://www.olx.ua/uk/list/q-{slug}/"
            res = await asyncio.to_thread(
                AsyncClient.get, url, headers=HEADERS, impersonate="chrome120", timeout=12
            )
            if res.status_code != 200:
                continue
            soup = BeautifulSoup(res.text, "html.parser")
            for card in soup.find_all("div", {"data-cy": "l-card"}):
                a = card.find("a", href=True)
                if not a:
                    continue
                href = a["href"]
                link = href if href.startswith("http") else f"https://www.olx.ua{href}"
                t_el = card.find("h6") or card.find("h4") or a
                title = t_el.text.strip()

                if len(title) <= 8 or link in seen:
                    continue
                if is_construction_project(title, "", source="OLX") and is_valid_dnipro_region(title, "", "Дніпро"):
                    seen.add(link)
                    tenders.append({
                        "id": generate_id(link),
                        "source": "OLX Дніпро",
                        "title": title,
                        "description": "OLX Dnipro",
                        "budget": "Договірна",
                        "address": "м. Дніпро",
                        "customer": "Замовник OLX",
                        "contact_person": "-",
                        "phone": "Перехід на OLX",
                        "email": "-",
                        "link": link,
                    })
            await asyncio.sleep(1)
        logging.info(f"OLX: {len(tenders)}")
    except Exception as e:
        logging.error(f"OLX error: {e}")
    return tenders

async def fetch_kabanchik():
    tenders = []
    seen = set()
    base = "https://kabanchik.ua"
    url = f"{base}/ua/dnepr/category/remont-kvartir"
    try:
        res = await asyncio.to_thread(
            AsyncClient.get, url, headers=HEADERS, impersonate="chrome120", timeout=10
        )
        if res.status_code == 200:
            soup = BeautifulSoup(res.text, "html.parser")
            for a in soup.find_all("a", href=True):
                href = a["href"]
                title = a.text.strip()
                if "/task/" not in href and "/task-id" not in href:
                    continue
                if len(title) <= 8:
                    continue
                link = href if href.startswith("http") else f"{base}{href}"
                if link in seen:
                    continue
                if is_construction_project(title, "", source="Kabanchik") and is_valid_dnipro_region(title, "", "Дніпро"):
                    seen.add(link)
                    tenders.append({
                        "id": generate_id(link),
                        "source": "Kabanchik Дніпро",
                        "title": title,
                        "description": "Kabanchik Dnipro",
                        "budget": "На сайті",
                        "address": "м. Дніпро",
                        "customer": "Замовник Kabanchik",
                        "contact_person": "-",
                        "phone": "Перехід на Kabanchik",
                        "email": "-",
                        "link": link,
                    })
                if len(tenders) >= 15:
                    break
        logging.info(f"Kabanchik: {len(tenders)}")
    except Exception as e:
        logging.error(f"Kabanchik error: {e}")
    return tenders

async def get_all_jobs():
    results = []
    data = await asyncio.gather(
        fetch_prozorro(),
        fetch_olx(),
        fetch_kabanchik(),
        return_exceptions=True,
    )
    for res in data:
        if isinstance(res, list):
            results.extend(res)
    return results
