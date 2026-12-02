import asyncio
import json
import logging
import os
import re
from datetime import date
from typing import Literal

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_FALLBACK_MODELS = ("gemini-2.5-flash", "gemini-2.0-flash")

MAX_PRIVATE_REPAIR_BUDGET_UAH = 5_000_000.0

CategoryType = Literal[
    "tiling",
    "painting",
    "plumbing",
    "electrical",
    "general",
    "other",
]

NON_CONSTRUCTION_WORDS = [
    "стиральн", "пральн", "холодильник", "телевизор", "телевізор",
    "ноутбук", "компьютер", "комп'ютер", "видеокарт", "відеокарт",
    "материнск", "bga", "gpu", "телефон", "смартфон", "планшет",
    "котел", "котлов", "котлів", "колонк", "печ", "печь", "генератор",
    "авто", "кузов", "рихтов", "скутер", "мото", "шиномонтаж", "сто ", " сто",
    "продам", "продаю", "покупка", "б/у", "вживаному стані", "самовивіз", "самовывоз",
    "после капитального ремонта",
    "оренда", "аренда", "здам", "сдам", "подобово", "посуточно",
    "квартира з ремонтом", "квартира с ремонтом", "помещение с ремонтом", "приміщення з ремонтом",
    "манікюр", "маникюр", "педикюр", "візаж", "бровист", "косметолог",
    "груминг", "водитель", "водій", "шаурмист", "булгаков", "разборка", "шрот",
    "комірник", "кладовщик", "комплектувальник", "комплектовщик",
    "порошков", "штампи для виготовлення",
    "військовослужбов", "военнослужащ", "омбр", "тро", "зсу", "всу", "мобілізац", "контракт",
    "завгосп", "завхоз", "електромонтер", "электромонтер", "інженер-електрик", "инженер-электрик",
    "дільниці", "черговий", "дежурный", "дизеліст", "дизелист",
    "графік роботи", "график работы", "офіційне працевлаштування", "официальное трудоустройство",
    "соцпакет", "з/п", "зарплата", "ставка +", "вакансія", "вакансия", "примем на работу",
    "операційн", "уретероскоп", "хірургічн", "медичн", "лікарнян", "лампа операційна",
    "ліфтового обладнання",
]

LARGE_INFRA_MARKERS = [
    "військова частина",
    "об'єкту спеціального призначення",
    "об’єкту спеціального призначення",
    "невибухових загороджень",
    "фортифікац",
    "автомобільна дорога",
    "магістральн",
]

SUPPLY_ONLY_MARKERS = [
    "придбання",
    "господарським способом",
    "поставка матеріалів",
    "постачання матеріалів",
    "закупівля",
    "закупка",
    "поставка товару",
    "постачання товару",
    "наборка сантехнічних",
    "набір матеріалів",
    "комплект матеріалів",
    "супутні вироби",
    "залишки після ремонту",
    "залишки гіпса",
    "маю ",
    "країною походження товару",
]

PROZORRO_WORK_MARKERS = [
    "ремонт", "будівництв", "монтаж", "демонтаж", "облаштуван",
    "улаштуван", "відновлен", "реконструкц", "заміна", "послуги з", "роботи з",
]

SELF_PROMO_MARKERS = [
    "муж на час", "чоловік на годину", "мастер на час", "майстер на годину",
    "домашний мастер", "домашній майстер", "выезд мастера", "виїзд майстра",
    "выезд на дом", "виїзд додому", "выполним", "виконаємо", "сделаем", "зробимо",
    "пропоную", "предлагаю", "опыт работы", "досвід роботи",
    "прайс", "знижки", "скидки", "недорого", "быстро и качественно",
    "швидко та якісно", "бесплатный замер", "безкоштовний замір",
    "услуги ", "послуги ", "бригада выполнит", "бригада виконає",
]

CLIENT_ORDER_MARKERS = [
    "нужен мастер", "нужен плиточник", "нужен маляр", "нужен штукатур",
    "нужен сантехник", "нужен электрик", "нужна бригада",
    "потрібен майстер", "потрібен плиточник", "потрібен маляр", "потрібен штукатур",
    "потрібен сантехнік", "потрібен електрик", "потрібна бригада",
    "шукаю майстра", "шукаю плиточника", "шукаю маляра", "шукаю сантехніка", "шукаю електрика",
    "ищу мастера", "ищу плиточника", "ищу маляра", "ищу сантехника", "ищу электрика",
    "требуется сделать", "нужно сделать", "потрібно зробити", "треба зробити",
    "покласти плитку", "уложить плитку", "поклеить обои", "поклеїти шпалери",
    "пошпаклевать", "пошпаклювати", "поштукатурить", "поштукатурити",
    "заменить проводку", "замінити проводку", "разводка труб", "розводка труб",
]


class JobAnalysis(BaseModel):
    is_real_order: bool = Field(
        description=(
            "True ТІЛЬКИ якщо це реальний разовий запит клієнта або будівельний тендер на конкретні ремонтні, "
            "оздоблювальні чи монтажні роботи у Дніпрі. "
            "False якщо це: 1) вакансія в штат на підприємство, склад, СТО, завгоспом чи рекрутинг у військові підрозділи; "
            "2) продаж або закупівля матеріалів/кабелю/обладнання без виконання робіт; "
            "3) реклама послуг майстрів, бригад чи 'муж на час'; "
            "4) оренда/продаж нерухомості, ремонт техніки чи спам."
        )
    )
    category: CategoryType = Field(
        description=(
            "Основна категорія робіт: "
            "tiling (плитка, керамограніт, мармур, граніт, облицювання каменем), "
            "painting (маляр-оздоблювальник: штукатурка, шпаклівка, гіпсокартон, шпалери, фарбування, відкоси), "
            "plumbing (сантехніка), "
            "electrical (електрика, проводка, освітлення, світильники, щитки, розетки), "
            "general (загальний ремонт, відновлення після пошкоджень, вікна/склопакети, покрівля, фасад, демонтаж, стяжка), "
            "other."
        )
    )
    summary: str = Field(
        description=(
            "Коротка суть замовлення (1-2 речення українською): що зробити, обсяг/деталі та формат об'єкта "
            "(наприклад: '[Термінове відновлення]', '[Під ключ]', '[Новобудова]', '[Комерція]', '[Капремонт]'), без води."
        )
    )
    confidence: int = Field(
        ge=0,
        le=100,
        description="Впевненість у класифікації від 0 до 100.",
    )
    used_fallback: bool = Field(
        default=False,
        description="Службова ознака: чи використано резервний аналіз замість Gemini.",
    )


_quota_exhausted_date: date | None = None


def _is_daily_quota_exhausted() -> bool:
    return _quota_exhausted_date == date.today()


def _mark_daily_quota_exhausted() -> None:
    global _quota_exhausted_date
    _quota_exhausted_date = date.today()


def _parse_budget_amount(budget_raw: str) -> float | None:
    if not budget_raw:
        return None
    cleaned = budget_raw.replace("\xa0", " ").replace(" ", "").replace(",", ".")
    match = re.search(r"(\d+(?:\.\d+)?)", cleaned)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _get_client() -> genai.Client | None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    return genai.Client(api_key=api_key)


def _is_obvious_spam_or_non_construction(job: dict) -> bool:
    title = str(job.get("title", ""))
    desc = str(job.get("description", ""))
    customer = str(job.get("customer", ""))
    budget = str(job.get("budget", ""))
    source = str(job.get("source", "")).lower()
    link = str(job.get("link", "")).lower()
    text_lower = f"{title} {desc} {customer}".lower()

    if "/rabota/" in link:
        return True

    if any(w in text_lower for w in NON_CONSTRUCTION_WORDS):
        return True

    if any(m in text_lower for m in LARGE_INFRA_MARKERS):
        return True

    amount = _parse_budget_amount(budget)
    if amount is not None and amount > MAX_PRIVATE_REPAIR_BUDGET_UAH:
        return True

    if any(s in text_lower for s in SUPPLY_ONLY_MARKERS):
        return True

    if "prozorro" in source:
        if not any(w in f"{title} {desc}".lower() for w in PROZORRO_WORK_MARKERS):
            return True

    if any(m in text_lower for m in SELF_PROMO_MARKERS):
        return True

    if re.search(r"\b(от|від)\s+\d{2,4}\b", text_lower):
        return True

    if "olx" in source and desc.strip():
        if len(desc.strip()) < 25:
            return True
        if not any(c in text_lower for c in CLIENT_ORDER_MARKERS):
            return True

    return False


def _detect_scale_tag(text_lower: str) -> str:
    if any(
        k in text_lower
        for k in [
            "відновлення після", "восстановление после", "пошкоджен", "поврежден",
            "вибухов", "взрывн", "прильот", "прилет", "аварійн", "аварийн",
        ]
    ):
        return "[Термінове відновлення]"
    if any(k in text_lower for k in ["офіс", "офис", "приміщен", "помещен", "комерц", "магазин", "склад", "цех", "кафе"]):
        return "[Комерція / промзона]"
    if any(k in text_lower for k in ["новобудов", "новостройк", "жк "]):
        return "[Новобудова]"
    if any(k in text_lower for k in ["під ключ", "под ключ", "капітальн", "капитальн"]):
        return "[Комплекс / під ключ]"
    return ""


def _fallback_analysis(job: dict, used_fallback: bool = True) -> JobAnalysis:
    """Резервна оцінка, якщо GEMINI_API_KEY не задано або API тимчасово недоступне."""
    title = str(job.get("title", "")).strip()
    desc = str(job.get("description", "")).strip()
    text_lower = f"{title} {desc}".lower()

    if _is_obvious_spam_or_non_construction(job):
        return JobAnalysis(
            is_real_order=False,
            category="other",
            summary=title[:200],
            confidence=90,
            used_fallback=used_fallback,
        )

    if any(
        k in text_lower
        for k in [
            "плит", "керамограніт", "керамогранит", "кафель", "мозаїк", "мозаик",
            "мрамор", "мармур", "граніт", "гранит", "облицюв", "облицов",
        ]
    ):
        category: CategoryType = "tiling"
    elif any(
        k in text_lower
        for k in [
            "маляр", "оздоблювальн", "отделочн", "шпаклів", "шпатлев", "шпаклюв",
            "штукатур", "гіпсокартон", "гипсокартон", "шпалер", "обои",
            "фарбув", "покраск", "відкос", "откос", "багет",
        ]
    ):
        category = "painting"
    elif any(
        k in text_lower
        for k in ["сантех", "труб", "каналіз", "канализац", "змішувач", "унітаз", "унитаз"]
    ):
        category = "plumbing"
    elif any(
        k in text_lower
        for k in [
            "електри", "электри", "проводк", "кабель", "розетк", "автомат",
            "щиток", "освітлен", "освещен", "світильник", "светильник", "світлодіодн", "led",
        ]
    ):
        category = "electrical"
    elif any(
        k in text_lower
        for k in [
            "ремонт", "будівн", "строительств", "демонтаж", "стяжк", "покрівл", "кровл",
            "фасад", "відновлен", "восстановлен", "вікн", "окн", "склопакет", "стеклопакет",
        ]
    ):
        category = "general"
    else:
        category = "other"

    short_desc = (
        desc
        if desc and desc.lower() not in ("olx dnipro", "kabanchik dnipro", "prozorro")
        else ""
    )
    base_summary = f"{title}. {short_desc}".strip()[:260] if short_desc else title[:260]
    scale_tag = _detect_scale_tag(text_lower)
    summary = f"{scale_tag} {base_summary}".strip()[:300]

    return JobAnalysis(
        is_real_order=category != "other",
        category=category,
        summary=summary or "Замовлення потребує уточнення деталей за посиланням.",
        confidence=65,
        used_fallback=used_fallback,
    )


async def analyze_job(job: dict) -> JobAnalysis:
    """Аналізує замовлення через попередній фільтр + Gemini зі схемою Pydantic."""
    if _is_obvious_spam_or_non_construction(job):
        return JobAnalysis(
            is_real_order=False,
            category="other",
            summary=str(job.get("title", ""))[:200],
            confidence=95,
            used_fallback=False,
        )

    if _is_daily_quota_exhausted():
        return _fallback_analysis(job, used_fallback=True)

    client = _get_client()
    if client is None:
        return _fallback_analysis(job, used_fallback=True)

    prompt = (
        "Ти суворий модератор біржі будівельних замовлень у Дніпрі.\n"
        "Визнач, чи є це оголошення РЕАЛЬНИМ ЗАМОВЛЕННЯМ на разові ремонтні, оздоблювальні чи монтажні роботи "
        "(або будівельним тендером) у Дніпрі.\n"
        "Обов'язково став is_real_order = false, якщо:\n"
        "- це вакансія в штат (завгосп, електромонтер на завод, інженер, черговий, графік Пн-Пт, соцпакет) або рекрутинг у військові частини;\n"
        "- це надвеликий інфраструктурний проєкт або тендер із бюджетом понад 5 млн грн;\n"
        "- це продаж або закупівля матеріалів, кабелю, проводу, медобладнання, гіпсокартону, клею чи інструменту без робіт;\n"
        "- майстер або бригада рекламує свої послуги ('муж на час', 'виконаємо ремонт', прайс-лист);\n"
        "- йдеться про ремонт побутової техніки, комп'ютерів, котлів, колонок чи авто або оренду/продаж нерухомості.\n\n"
        "Категорії:\n"
        "- tiling: плитка, керамограніт, мармур, граніт, облицювання каменем;\n"
        "- painting: маляр-оздоблювальник (штукатурка, шпаклівка, гіпсокартон, шпалери, фарбування, відкоси);\n"
        "- plumbing: сантехніка;\n"
        "- electrical: електрика (проводка, кабель, щитки, розетки, світильники, світлодіодні панелі, освітлення);\n"
        "- general: загальний ремонт, відновлення після пошкоджень, вікна/склопакети, покрівля, фасад, демонтаж, стяжка.\n\n"
        "У summary напиши 1-2 повних речення українською: суть робіт, деталі та формат об'єкта "
        "([Термінове відновлення], [Під ключ], [Новобудова], [Комерція], [Капремонт]), без обривання слів і без води.\n\n"
        f"Джерело: {job.get('source', '')}\n"
        f"Заголовок: {job.get('title', '')}\n"
        f"Опис: {job.get('description', '')}\n"
        f"Бюджет: {job.get('budget', '')}\n"
        f"Адреса: {job.get('address', '')}\n"
    )

    models_to_try = [GEMINI_MODEL] + [m for m in GEMINI_FALLBACK_MODELS if m != GEMINI_MODEL]
    for model_name in models_to_try:
        try:
            response = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=JobAnalysis,
                        temperature=0.1,
                    ),
                ),
                timeout=12.0,
            )
            raw_text = response.text or ""
            data = json.loads(raw_text)
            data["used_fallback"] = False
            return JobAnalysis.model_validate(data)
        except Exception as e:
            err_str = str(e)
            if "429" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                _mark_daily_quota_exhausted()
                logger.warning("Gemini daily quota exhausted (429) — switching to fallback for today.")
                return _fallback_analysis(job, used_fallback=True)
            if "404" in err_str or "NOT_FOUND" in err_str:
                logger.warning(f"Gemini model '{model_name}' not found, trying next fallback model.")
                continue
            logger.warning(f"Gemini analyze_job fallback ({job.get('id')}, model={model_name}): {e}")
            return _fallback_analysis(job, used_fallback=True)

    return _fallback_analysis(job, used_fallback=True)