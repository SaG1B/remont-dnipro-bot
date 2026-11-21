import re
from sqlalchemy import select
from database.connection import async_session
from database.models import User, Order

def classify_specialization(text: str) -> str:
    """
    Інтелектуальний класифікатор тексту замовлення за ключовими словами (UA / RU).
    Розподіляє замовлення чітко за професіями майстрів.
    """
    text_lower = text.lower()

    # 1. Плиточник (кахель, плитка)
    tiler_keywords = ["плитк", "плитку", "кахель", "кафель", "мозаик", "мозаїка", "облицюван"]
    if any(kw in text_lower for kw in tiler_keywords):
        return "Плиточник"

    # 2. Електрик (проводка, розетки, світло)
    electrician_keywords = ["електрик", "электрик", "проводк", "проводку", "розетк", "розетки", "розетку", "виключател", "виключатель", "щиток", "автомат", "свет", "світло", "освітлен"]
    if any(kw in text_lower for kw in electrician_keywords):
        return "Електрик"

    # 3. Сантехнік (труби, вода, опалення, унітаз, змішувач)
    plumber_keywords = ["сантехник", "сантехнік", "труб", "вод", "отоплен", "опалення", "канализац", "каналізац", "унитаз", "унітаз", "раковина", "змішувач", "смеситель", "бойлер", "душ"]
    if any(kw in text_lower for kw in plumber_keywords):
        return "Сантехнік"

    # 4. Маляр / Штукатур (шпаклівка, штукатурка, фарбування, стіни, шпалери)
    painter_keywords = ["маляр", "штукатур", "шпаклев", "шпаклів", "штукатурк", "покраск", "фарбуван", "обои", "шпалери", "потолок", "стелю", "отделок", "оздоблен"]
    if any(kw in text_lower for kw in painter_keywords):
        return "Маляр / Штукатур"

    # 5. Загальнобудівельні (мурування, стіни, бетон, дах, фундамент, гіпсокартон)
    builder_keywords = ["будівниц", "строитель", "кладк", "муруван", "кирпич", "цег", "бетон", "фундамент", "криш", "дах", "кровл", "гипсокартон", "гіпсокартон", "фасад", "забор", "паркан"]
    if any(kw in text_lower for kw in builder_keywords):
        return "Общестроительные"

    # За замовчуванням, якщо нічого специфічного не знайті, але це робота
    return "Разнорабочий"

def extract_district(text: str) -> str:
    """Визначення району у Дніпрі за текстом замовлення"""
    text_lower = text.lower()
    
    # Правий берег та ключові житлові масиви Правого берега
    right_bank_keywords = ["правий", "правый", "победа", "перемог", "парус", "красный камень", "червоний камінь", "тополь", "тополя", "центр", "гагарина", "гагаріна", "титова", "кірова", "поля", "авиаторское", "авіаторське"]
    # Левий берег та масиви
    left_bank_keywords = ["лівий", "левый", "слобожанск", "правд", "сокол", "сокіл", "левобережн", "лівобережн", "клинч", "фрунзенск", "ломовськ", "кам'янськ", "калинов"]

    if any(kw in text_lower for kw in right_bank_keywords):
        return "Правый берег"
    elif any(kw in text_lower for kw in left_bank_keywords):
        return "Левый берег"
    
    return "Весь Днепр и пригород"

def extract_phone(text: str) -> str:
    """Витягування номера телефону з тексту"""
    # Шукаємо українські номери форматів +380..., 097..., 067... тощо
    phone_pattern = r'(\+?38)?0\d{9}'
    match = re.search(phone_pattern, text)
    if match:
        return match.group(0)
    return ""

async def save_and_notify_order(bot, raw_text: str, source: str = "Telegram"):
    """
    Зберігає замовлення в БД, класифікує його та одразу розсилає майстрам, 
    які підходять за спеціалізацією та районом.
    """
    # Визначаємо параметри за допомогою нашого класифікатора
    specialization = classify_specialization(raw_text)
    district = extract_district(raw_text)
    contact = extract_phone(raw_text)

    # 1. Зберігаємо замовлення в базу даних
    async with async_session() as session:
        new_order = Order(
            source=source,
            raw_text=raw_text,
            specialization_tag=specialization,
            district=district,
            contact_info=contact
        )
        session.add(new_order)
        await session.commit()
        await session.refresh(new_order)
        order_id = new_order.id

    print(f"📦 Замовлення #{order_id} збережено! Категорія: {specialization} | Район: {district}")

    # 2. Шукаємо майстрів у БД, які підходять за спеціалізацією
    async with async_session() as session:
        # Шукаємо активних майстрів з відповідною спеціалізацією
        stmt = select(User).where(User.is_active == 1, User.specialization == specialization)
        result = await session.execute(stmt)
        matching_users = result.scalars().all()

        print(f"👥 Знайдено підходящих майстрів у БД для категорії '{specialization}': {len(matching_users)}")

        # 3. Формуємо текст сповіщення для майстрів
        notification_text = (
            f"🔔 **Нове замовлення! (#{order_id})**\n\n"
            f"🛠 **Категорія:** {specialization}\n"
            f"📍 **Район:** {district}\n"
            f"🌐 **Джерело:** {source}\n\n"
            f"📝 **Опис:**\n{raw_text}\n\n"
            f"📞 **Контакт:** {contact if contact else 'Дивіться текст вище'}"
        )

        # 4. Розсилаємо сповіщення кожному підходящому майстру
        for user in matching_users:
            try:
                await bot.send_message(chat_id=user.id, text=notification_text, parse_mode="Markdown")
            except Exception as e:
                print(f"⚠️ Не вдалося надіслати сповіщення майстру {user.id}: {e}")

    return new_order