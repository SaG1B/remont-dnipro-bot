from sqlalchemy import Column, Integer, BigInteger, String, Text, DateTime, Boolean
from datetime import datetime
from database.connection import Base

class User(Base):
    __tablename__ = "users"

    id = Column(BigInteger, primary_key=True, index=True) # Telegram ID пользователя
    name = Column(String(100), nullable=True)
    phone = Column(String(20), nullable=True)
    specialization = Column(String(100), nullable=True) # Например: маляр, плиточник, электрик
    district = Column(String(100), nullable=True)         # Например: Победа, Тополь, Центр
    is_active = Column(Boolean, default=True)            # Статус подписки/активности
    created_at = Column(DateTime, default=datetime.utcnow)

class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    source = Column(String(100), nullable=True)          # Откуда заказ (название канала или OLX)
    raw_text = Column(Text, nullable=False)              # Текст объявления
    specialization_tag = Column(String(100), nullable=True) # Категория работы
    district = Column(String(100), nullable=True)         # Район Днепра
    price = Column(String(50), nullable=True)            # Бюджет / цена
    contact_info = Column(String(100), nullable=True)     # Телефон или ссылка на связь
    created_at = Column(DateTime, default=datetime.utcnow)