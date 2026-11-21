from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

def get_specialization_keyboard() -> InlineKeyboardMarkup:
    """Клавіатура вибору спеціалізації майстра"""
    buttons = [
        [InlineKeyboardButton(text="🖌 Маляр / Штукатур", callback_data="spec_painter")],
        [InlineKeyboardButton(text="🧱 Плиточник / Кахель", callback_data="spec_tiler")],
        [InlineKeyboardButton(text="⚡️ Електрик", callback_data="spec_electrician")],
        [InlineKeyboardButton(text="🚰 Сантехнік", callback_data="spec_plumber")],
        [InlineKeyboardButton(text="🏗 Общестроительные", callback_data="spec_builder")],
        [InlineKeyboardButton(text="🧹 Разнорабочий", callback_data="spec_handyman")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_districts_keyboard() -> InlineKeyboardMarkup:
    """Клавіатура вибору району роботи"""
    buttons = [
        [InlineKeyboardButton(text="🏙 Правый берег", callback_data="dist_right")],
        [InlineKeyboardButton(text="🌊 Левый берег", callback_data="dist_left")],
        [InlineKeyboardButton(text="📍 Весь Днепр и пригород", callback_data="dist_all")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_feed_navigation_keyboard(page: int, total_pages: int) -> InlineKeyboardMarkup:
    """Клавіатура для гортання живого потоку замовлень (пагінація)"""
    buttons = []
    nav_row = []
    
    # Кнопка "Назад", якщо ми не на першій сторінці
    if page > 1:
        nav_row.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"feed_page_{page - 1}"))
    
    # Індикатор поточної сторінки
    nav_row.append(InlineKeyboardButton(text=f"📄 {page}/{total_pages}", callback_data="feed_ignore"))
    
    # Кнопка "Вперед", якщо є наступні сторінки
    if page < total_pages:
        nav_row.append(InlineKeyboardButton(text="Вперед ➡️", callback_data=f"feed_page_{page + 1}"))
        
    buttons.append(nav_row)
    # Кнопка для швидкого оновлення стрічки
    buttons.append([InlineKeyboardButton(text="🔄 Оновити стрічку", callback_data="feed_page_1")])
    
    return InlineKeyboardMarkup(inline_keyboard=buttons)