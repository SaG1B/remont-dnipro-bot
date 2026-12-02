import asyncio
import hashlib
import logging
import re
from urllib.parse import quote

from bs4 import BeautifulSoup
from curl_cffi import requests as AsyncClient

from filters import is_valid_dnipro_region

logging.basicConfig(level=logging.INFO)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept-Language": "uk-UA,uk;q=0.9,ru;q=0.8,en;q=0.7",
}

PROZORRO_WORK_CPV_PREFIXES = ("45", "507", "508")


def generate_id(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def clean_url(url: str) -> str:
    return url.split("?")[0].strip()


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _is_prozorro_construction_cpv(t_data: dict) -> bool:
    cpv_id = str(
        (t_data.get("classification") or {}).get("id", "")
    ).strip()
    if cpv_id.startswith(PROZORRO_WORK_CPV_PREFIXES):
        return True

    for item in t_data.get("items") or []:
        item_cpv = str(
            (item.get("classification") or {}).get("id", "")
        ).strip()
        if item_cpv.startswith(PROZORRO_WORK_CPV_PREFIXES):
            return True

    return False


async def _fetch_single_prozorro_tender(
    base: str,
    tid: str,
    sem: asyncio.Semaphore,
) -> dict | None:
    async with sem:
        t_url = f"{base}/api/2.5/tenders/{tid}"
        t_res = await asyncio.to_thread(
            AsyncClient.get, t_url, headers=HEADERS, timeout=12
        )
        if t_res.status_code != 200:
            return None

        t_data = t_res.json().get("data", {})
        title = _clean_text(t_data.get("title", ""))
        desc = _clean_text(t_data.get("description", ""))
        info = t_data.get("items", [])
        addr = ""
        if info and "deliveryAddress" in info[0]:
            a = info[0]["deliveryAddress"]
            addr = _clean_text(f"{a.get('region', '')} {a.get('locality', '')}")

        if not is_valid_dnipro_region(title, desc, addr):
            return None

        if not _is_prozorro_construction_cpv(t_data):
            return None

        val = t_data.get("value", {}).get("amount", 0)
        ent = t_data.get("procuringEntity", {})
        cust = _clean_text(ent.get("name", "Prozorro"))
        cnt = ent.get("contactPoint", {})
        t_code = t_data.get("tenderID", tid)
        link = clean_url(f"https://prozorro.gov.ua/tender/{t_code}")
        bud = f"{val:,.2f} UAH" if val else "Не вказано"

        return {
            "id": generate_id(link),
            "source": "Prozorro",
            "title": title,
            "description": desc or "Тендер Prozorro",
            "budget": bud,
            "address": addr or "м. Дніпро",
            "customer": cust,
            "contact_person": cnt.get("name", "-"),
            "phone": cnt.get("telephone", "-"),
            "email": cnt.get("email", "-"),
            "link": link,
        }


async def fetch_prozorro() -> list[dict]:
    tenders: list[dict] = []
    base = "https://public.api.openprocurement.org"
    url = f"{base}/api/2.5/tenders?descending=1&limit=100"
    try:
        res = await asyncio.to_thread(
            AsyncClient.get, url, headers=HEADERS, timeout=12
        )
        if res.status_code == 200:
            items = res.json().get("data", [])
            sem = asyncio.Semaphore(8)
            coros = [
                _fetch_single_prozorro_tender(base, item["id"], sem)
                for item in items[:100]
                if item.get("id")
            ]
            fetched = await asyncio.gather(*coros, return_exceptions=True)
            for entry in fetched:
                if isinstance(entry, dict):
                    tenders.append(entry)
            logging.info(f"Prozorro: {len(tenders)}")
    except Exception as e:
        logging.error(f"Prozorro error: {e}")
    return tenders


async def fetch_olx() -> list[dict]:
    """Збирає замовлення на ремонтні та оздоблювальні роботи в Дніпрі за назвами задач."""
    tenders = []
    seen = set()
    queries = [
        "потрібен плиточник",
        "шукаю плиточника",
        "покласти плитку",
        "укладка плитки",
        "ремонт санвузла",
        "ремонт санузла",
        "потрібен маляр",
        "шукаю маляра",
        "штукатурка стін",
        "шпаклівка стін",
        "гіпсокартон",
        "поклейка шпалер",
        "відкоси",
        "потрібен сантехнік",
        "шукаю сантехніка",
        "розводка труб",
        "встановлення бойлера",
        "потрібен електрик",
        "шукаю електрика",
        "заміна проводки",
        "стяжка підлоги",
        "стяжка пола",
        "утеплення фасаду",
        "демонтаж",
    ]
    try:
        for q in queries:
            slug = quote(q)
            url = f"https://www.olx.ua/uk/dnepr/q-{slug}/"
            res = await asyncio.to_thread(
                AsyncClient.get, url, headers=HEADERS, impersonate="chrome120", timeout=12
            )
            if res.status_code != 200:
                await asyncio.sleep(0.7)
                continue
            soup = BeautifulSoup(res.text, "html.parser")
            for card in soup.find_all("div", {"data-cy": "l-card"}):
                a = card.find("a", href=True)
                if not a:
                    continue
                href = a["href"]
                raw_link = href if href.startswith("http") else f"https://www.olx.ua{href}"
                link = clean_url(raw_link)

                if "/obyavlenie/" not in link or "/rabota/" in link:
                    continue

                t_el = card.find("h6") or card.find("h4") or a
                title = _clean_text(t_el.text)

                price_el = card.find("p", {"data-testid": "ad-price"})
                price_text = _clean_text(price_el.text) if price_el else "Договірна"

                loc_el = card.find("p", {"data-testid": "location-date"})
                loc_text = _clean_text(loc_el.text).split("-")[0].strip() if loc_el else "м. Дніпро"

                if len(title) <= 8 or link in seen:
                    continue
                if is_valid_dnipro_region(title, "", loc_text or "Дніпро"):
                    seen.add(link)
                    tenders.append({
                        "id": generate_id(link),
                        "source": "OLX Дніпро",
                        "title": title,
                        "description": "",
                        "budget": price_text or "Договірна",
                        "address": loc_text or "м. Дніпро",
                        "customer": "Замовник OLX",
                        "contact_person": "-",
                        "phone": "Перехід на OLX",
                        "email": "-",
                        "link": link,
                    })
            await asyncio.sleep(0.7)
        logging.info(f"OLX: {len(tenders)}")
    except Exception as e:
        logging.error(f"OLX error: {e}")
    return tenders


async def fetch_kabanchik() -> list[dict]:
    tenders = []
    seen = set()
    base = "https://kabanchik.ua"
    category_paths = [
        "/ua/dnepr/category/remont-kvartir",
        "/ua/dnepr/category/otdelochnye-raboty",
        "/ua/dnepr/category/stroitelnye-raboty",
        "/ua/dnepr/category/santehnicheskie-raboty",
        "/ua/dnepr/category/elektromontazhnye-raboty",
        "/ua/dnepr/category/plitochnye-raboty",
        "/ua/dnepr/category/ustanovka-dverey",
        "/ua/dnepr/category/natyazhnye-potolki",
        "/ua/dnepr/category/fasadnye-raboty",
        "/ua/dnepr/category/krovelnye-raboty",
        "/ua/dnepr/category/svarochnye-raboty",
        "/ua/dnepr/category/raznorabochie",
    ]
    try:
        for path in category_paths:
            url = f"{base}{path}"
            res = await asyncio.to_thread(
                AsyncClient.get, url, headers=HEADERS, impersonate="chrome120", timeout=10
            )
            if res.status_code != 200:
                await asyncio.sleep(0.7)
                continue
            soup = BeautifulSoup(res.text, "html.parser")
            cat_count = 0
            for a in soup.find_all("a", href=True):
                href = a["href"]
                title = _clean_text(a.text)
                if "/task/" not in href and "/task-id" not in href:
                    continue
                if len(title) <= 8:
                    continue
                raw_link = href if href.startswith("http") else f"{base}{href}"
                link = clean_url(raw_link)
                if link in seen:
                    continue
                if is_valid_dnipro_region(title, "", "Дніпро"):
                    seen.add(link)
                    tenders.append({
                        "id": generate_id(link),
                        "source": "Kabanchik Дніпро",
                        "title": title,
                        "description": "",
                        "budget": "На сайті",
                        "address": "м. Дніпро",
                        "customer": "Замовник Kabanchik",
                        "contact_person": "-",
                        "phone": "Перехід на Kabanchik",
                        "email": "-",
                        "link": link,
                    })
                    cat_count += 1
                if cat_count >= 25:
                    break
            await asyncio.sleep(0.7)
        logging.info(f"Kabanchik: {len(tenders)}")
    except Exception as e:
        logging.error(f"Kabanchik error: {e}")
    return tenders


async def _enrich_kabanchik(job: dict) -> dict:
    link = job.get("link", "")
    if not link:
        return job
    try:
        res = await asyncio.to_thread(
            AsyncClient.get, link, headers=HEADERS, impersonate="chrome120", timeout=12
        )
        if res.status_code != 200:
            return job

        soup = BeautifulSoup(res.text, "html.parser")

        desc_candidates = [
            soup.find(attrs={"data-testid": re.compile(r"description", re.I)}),
            soup.find(class_=re.compile(r"task[-_]?description|description[-_]?text", re.I)),
            soup.find("meta", {"name": "description"}),
        ]
        description = ""
        for cand in desc_candidates:
            if not cand:
                continue
            if cand.name == "meta":
                description = _clean_text(cand.get("content", ""))
            else:
                description = _clean_text(cand.get_text(" ", strip=True))
            if len(description) > 20:
                break

        if description:
            job["description"] = description[:1200]

        page_text = soup.get_text(" ", strip=True)
        price_match = re.search(r"(\d[\d\s]{1,8})\s*(?:грн|₴|UAH)", page_text, re.I)
        if price_match:
            amount = re.sub(r"\s+", " ", price_match.group(1)).strip()
            job["budget"] = f"{amount} грн"

        loc_el = soup.find(class_=re.compile(r"address|location|district", re.I))
        if loc_el:
            loc_text = _clean_text(loc_el.get_text(" ", strip=True))
            if 3 < len(loc_text) < 120:
                job["address"] = loc_text

    except Exception as e:
        logging.warning(f"Не вдалося дозавантажити Kabanchik ({link}): {e}")
    return job


async def _enrich_olx(job: dict) -> dict:
    link = job.get("link", "")
    if not link:
        return job
    try:
        res = await asyncio.to_thread(
            AsyncClient.get, link, headers=HEADERS, impersonate="chrome120", timeout=12
        )
        if res.status_code != 200:
            return job

        soup = BeautifulSoup(res.text, "html.parser")

        desc_block = soup.find("div", {"data-cy": "ad_description"})
        if desc_block:
            for h in desc_block.find_all(["h2", "h3"]):
                h.decompose()
            desc_text = _clean_text(desc_block.get_text(" ", strip=True))
            if desc_text:
                job["description"] = desc_text[:1200]

        price_block = soup.find("div", {"data-testid": "ad-price-container"})
        if price_block:
            price_text = _clean_text(price_block.get_text(" ", strip=True))
            if price_text:
                job["budget"] = price_text

        user_el = soup.find("h4", {"data-testid": "user-profile-user-name"})
        if user_el:
            user_name = _clean_text(user_el.get_text(" ", strip=True))
            if user_name:
                job["customer"] = user_name

    except Exception as e:
        logging.warning(f"Не вдалося дозавантажити OLX ({link}): {e}")
    return job


async def enrich_job_details(job: dict) -> dict:
    """Дозавантажує повний опис, бюджет та деталі зі сторінки конкретного замовлення."""
    source = job.get("source", "").lower()
    if "kabanchik" in source:
        return await _enrich_kabanchik(job)
    if "olx" in source:
        return await _enrich_olx(job)
    return job


async def get_all_jobs_with_health() -> tuple[list[dict], dict[str, int]]:
    """Збирає замовлення та повертає (список_замовлень, лічильники_по_джерелах)."""
    results: list[dict] = []
    counts: dict[str, int] = {
        "prozorro": 0,
        "olx": 0,
        "kabanchik": 0,
    }
    tasks = [
        ("prozorro", fetch_prozorro()),
        ("olx", fetch_olx()),
        ("kabanchik", fetch_kabanchik()),
    ]
    gathered = await asyncio.gather(
        *(coro for _, coro in tasks),
        return_exceptions=True,
    )
    for (key, _), res in zip(tasks, gathered):
        if isinstance(res, list):
            counts[key] = len(res)
            results.extend(res)
        else:
            logging.error(f"Джерело {key} завершилося з винятком: {res}")
    return results, counts


async def get_all_jobs() -> list[dict]:
    results, _ = await get_all_jobs_with_health()
    return results