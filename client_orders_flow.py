import asyncio
import logging
import os

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)
from sqlalchemy import select

from database import (
    AsyncSessionLocal,
    ClientOrder,
    create_client_order,
    get_client_order,
    get_users_with_categories,
    mark_job_sent,
    save_job,
    set_client_order_status,
)

router = Router()

CLIENT_ORDER_BTN_TEXT = "➕ Подати заявку на ремонт"
ADMIN_ORDERS_BTN_TEXT = "📥 Заявки клієнтів (Адмін)"

CLIENT_CATEGORIES: dict[str, str] = {
    "Електрика": "electrical",
    "Сантехніка": "plumbing",
    "Оздоблення та ремонт": "painting",
    "Плиточні роботи": "tiling",
    "Загальні будівельні / демонтаж": "general",
    "Інші роботи": "other",
}

STATUS_LABELS: dict[str, str] = {
    "pending": "⏳ На перевірці",
    "approved": "✅ Опубліковано",
    "rejected": "❌ Відхилено",
}


def _get_admin_id() -> int | None:
    raw = os.getenv("ADMIN_ID", "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _get_moderation_chat_id() -> int | str | None:
    raw = os.getenv("MODERATION_CHANNEL_ID", "").strip()
    if raw:
        try:
            return int(raw)
        except ValueError:
            return raw
    return _get_admin_id()


def _is_subscription_mode() -> bool:
    raw = os.getenv("SUBSCRIPTION_MODE", "false").strip().lower()
    return raw in ("1", "true", "yes", "on")


ADMIN_ID = _get_admin_id()
MODERATION_CHAT_ID = _get_moderation_chat_id()


def _is_admin(user_id: int | None) -> bool:
    return user_id is not None and ADMIN_ID is not None and user_id == ADMIN_ID


class ClientOrderForm(StatesGroup):
    category = State()
    description = State()
    location = State()
    budget = State()
    contacts = State()
    photo = State()


def client_categories_keyboard() -> ReplyKeyboardMarkup:
    names = list(CLIENT_CATEGORIES.keys())
    rows = [
        [KeyboardButton(text=names[0]), KeyboardButton(text=names[1])],
        [KeyboardButton(text=names[2]), KeyboardButton(text=names[3])],
        [KeyboardButton(text=names[4]), KeyboardButton(text=names[5])],
        [KeyboardButton(text="❌ Скасувати")],
    ]
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def step_reply_keyboard(
    include_no_budget: bool = False,
    include_contact: bool = False,
    include_skip_photo: bool = False,
) -> ReplyKeyboardMarkup:
    rows: list[list[KeyboardButton]] = []
    if include_no_budget:
        rows.append([KeyboardButton(text="За домовленістю")])
    if include_contact:
        rows.append([KeyboardButton(text="📱 Поділитися номером", request_contact=True)])
    if include_skip_photo:
        rows.append([KeyboardButton(text="Пропустити без фото")])
    rows.append([KeyboardButton(text="❌ Скасувати")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def moderation_keyboard(order_id: int, status: str = "pending") -> InlineKeyboardMarkup:
    buttons: list[list[InlineKeyboardButton]] = []
    if status == "pending":
        buttons.append([
            InlineKeyboardButton(
                text="✅ Опублікувати майстрам",
                callback_data=f"mod_ok:{order_id}",
            ),
            InlineKeyboardButton(
                text="❌ Відхилити",
                callback_data=f"mod_no:{order_id}",
            ),
        ])
    buttons.append([
        InlineKeyboardButton(
            text="👁 Показати публікацію як для майстрів",
            callback_data=f"mod_preview:{order_id}",
        )
    ])
    buttons.append([
        InlineKeyboardButton(
            text="📋 Список заявок",
            callback_data="mod_list",
        )
    ])
    return InlineKeyboardMarkup(inline_keyboard=buttons)


def format_master_post_text(order: ClientOrder) -> str:
    return (
        f"🔥 <b>Прямий замовник (Перевірено)</b>\n"
        f"🏷 <b>Категорія:</b> {order.category}\n"
        f"📌 <b>Локація:</b> {order.location}\n"
        f"💰 <b>Бюджет:</b> {order.budget}\n"
        f"📞 <b>Контакти:</b> {order.contacts}\n\n"
        f"📝 <b>Опис робіт:</b>\n{order.description}"
    )


def format_admin_card_text(order: ClientOrder) -> str:
    status_text = STATUS_LABELS.get(order.status, order.status)
    client_tag = (
        f"@{order.client_username}"
        if order.client_username
        else "без @username"
    )
    return (
        f"📋 <b>Заявка клієнта №{order.id}</b> — <b>{status_text}</b>\n"
        f"• <b>Акаунт клієнта:</b> {client_tag} (ID: <code>{order.client_tg_id}</code>)\n"
        f"• <b>Номер / контакти:</b> {order.contacts}\n"
        f"• <b>Категорія:</b> {order.category}\n"
        f"• <b>Локація:</b> {order.location}\n"
        f"• <b>Бюджет:</b> {order.budget}\n\n"
        f"<b>Опис робіт:</b>\n{order.description}"
    )


async def _send_order_card_to_chat(bot: Bot, chat_id: int | str, order: ClientOrder) -> None:
    card_text = format_admin_card_text(order)
    kb = moderation_keyboard(order.id, status=order.status)
    if order.photo_file_id:
        await bot.send_photo(
            chat_id=chat_id,
            photo=order.photo_file_id,
            caption=card_text,
            reply_markup=kb,
        )
    else:
        await bot.send_message(
            chat_id=chat_id,
            text=card_text,
            reply_markup=kb,
        )


async def _fetch_recent_client_orders(limit: int = 12) -> list[ClientOrder]:
    async with AsyncSessionLocal() as session:
        stmt = (
            select(ClientOrder)
            .order_by(ClientOrder.id.desc())
            .limit(limit)
        )
        res = await session.execute(stmt)
        return list(res.scalars().all())


async def _send_orders_list(chat_id: int | str, bot: Bot) -> None:
    orders = await _fetch_recent_client_orders(limit=12)
    if not orders:
        await bot.send_message(chat_id, "📭 Заявок від клієнтів поки немає.")
        return

    rows: list[list[InlineKeyboardButton]] = []
    for o in orders:
        st = STATUS_LABELS.get(o.status, o.status)
        short_loc = o.location[:20] + ("…" if len(o.location) > 20 else "")
        rows.append([
            InlineKeyboardButton(
                text=f"№{o.id} | {st} | {short_loc}",
                callback_data=f"mod_open:{o.id}",
            )
        ])

    await bot.send_message(
        chat_id,
        "<b>📥 Заявки клієнтів (останні 12)</b>\n"
        "Оберіть заявку зі списку, щоб відкрити повну картку клієнта, фото та публікацію:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.message(Command("orders"))
@router.message(F.text == ADMIN_ORDERS_BTN_TEXT)
async def cmd_admin_orders(message: Message, bot: Bot) -> None:
    if not message.from_user or not _is_admin(message.from_user.id):
        return
    target_chat = MODERATION_CHAT_ID or message.chat.id
    await _send_orders_list(target_chat, bot)


@router.callback_query(F.data == "mod_list")
async def on_mod_list_callback(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not callback.message:
        return
    if not _is_admin(callback.from_user.id):
        await callback.answer("Недостатньо прав", show_alert=True)
        return
    await callback.answer()
    await _send_orders_list(callback.message.chat.id, bot)


@router.callback_query(F.data.startswith("mod_open:"))
async def on_mod_open_order(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    if not _is_admin(callback.from_user.id):
        await callback.answer("Недостатньо прав", show_alert=True)
        return

    try:
        order_id = int(callback.data.split(":", maxsplit=1)[1])
    except ValueError:
        await callback.answer("Некоректний ID", show_alert=True)
        return

    order = await get_client_order(order_id)
    if order is None:
        await callback.answer("Заявку не знайдено", show_alert=True)
        return

    await callback.answer()
    await _send_order_card_to_chat(bot, callback.message.chat.id, order)


@router.callback_query(F.data.startswith("mod_preview:"))
async def on_mod_preview_order(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not callback.data or not callback.message:
        return
    if not _is_admin(callback.from_user.id):
        await callback.answer("Недостатньо прав", show_alert=True)
        return

    try:
        order_id = int(callback.data.split(":", maxsplit=1)[1])
    except ValueError:
        await callback.answer("Некоректний ID", show_alert=True)
        return

    order = await get_client_order(order_id)
    if order is None:
        await callback.answer("Заявку не знайдено", show_alert=True)
        return

    await callback.answer("Ось як заявка виглядає для майстрів")
    post_text = format_master_post_text(order)
    header = f"👁 <b>Попередній перегляд публікації (Заявка №{order.id})</b>:\n\n{post_text}"
    if order.photo_file_id:
        await bot.send_photo(
            chat_id=callback.message.chat.id,
            photo=order.photo_file_id,
            caption=header,
        )
    else:
        await bot.send_message(
            chat_id=callback.message.chat.id,
            text=header,
        )


@router.message(F.text == CLIENT_ORDER_BTN_TEXT)
async def start_client_order(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(ClientOrderForm.category)
    await message.answer(
        "<b>Створення заявки на пошук майстра (Дніпро)</b>\n\n"
        "Крок 1/6. Оберіть категорію робіт:",
        reply_markup=client_categories_keyboard(),
    )


@router.message(ClientOrderForm.category, F.text == "❌ Скасувати")
@router.message(ClientOrderForm.description, F.text == "❌ Скасувати")
@router.message(ClientOrderForm.location, F.text == "❌ Скасувати")
@router.message(ClientOrderForm.budget, F.text == "❌ Скасувати")
@router.message(ClientOrderForm.contacts, F.text == "❌ Скасувати")
@router.message(ClientOrderForm.photo, F.text == "❌ Скасувати")
async def cancel_client_order(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Створення заявки скасовано.", reply_markup=ReplyKeyboardRemove())


@router.message(ClientOrderForm.category)
async def process_category(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if text not in CLIENT_CATEGORIES:
        await message.answer(
            "Будь ласка, оберіть категорію з кнопок нижче:",
            reply_markup=client_categories_keyboard(),
        )
        return

    await state.update_data(category_label=text, category_code=CLIENT_CATEGORIES[text])
    await state.set_state(ClientOrderForm.description)
    await message.answer(
        "Крок 2/6. Опишіть детально, що потрібно зробити, обсяг та бажані терміни:",
        reply_markup=step_reply_keyboard(),
    )


@router.message(ClientOrderForm.description)
async def process_description(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if len(text) < 5:
        await message.answer(
            "Опис занадто короткий. Напишіть детальніше, які роботи потрібні:",
            reply_markup=step_reply_keyboard(),
        )
        return

    await state.update_data(description=text)
    await state.set_state(ClientOrderForm.location)
    await message.answer(
        "Крок 3/6. Вкажіть місце виконання робіт у Дніпрі (район, ж/м, вулиця або орієнтир):",
        reply_markup=step_reply_keyboard(),
    )


@router.message(ClientOrderForm.location)
async def process_location(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if len(text) < 3:
        await message.answer(
            "Вкажіть район або адресу у Дніпрі:",
            reply_markup=step_reply_keyboard(),
        )
        return

    await state.update_data(location=text)
    await state.set_state(ClientOrderForm.budget)
    await message.answer(
        "Крок 4/6. Який бюджет плануєте (наприклад, <code>5000 грн</code>) або натисніть «За домовленістю»:",
        reply_markup=step_reply_keyboard(include_no_budget=True),
    )


@router.message(ClientOrderForm.budget)
async def process_budget(message: Message, state: FSMContext) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer(
            "Вкажіть бюджет або натисніть «За домовленістю»:",
            reply_markup=step_reply_keyboard(include_no_budget=True),
        )
        return

    await state.update_data(budget=text)
    await state.set_state(ClientOrderForm.contacts)
    await message.answer(
        "Крок 5/6. Вкажіть телефон або <code>@username</code> для зв'язку з вами (або поділіться номером кнопкою):",
        reply_markup=step_reply_keyboard(include_contact=True),
    )


@router.message(ClientOrderForm.contacts)
async def process_contacts(message: Message, state: FSMContext) -> None:
    if message.contact and message.contact.phone_number:
        contacts = message.contact.phone_number.strip()
    else:
        contacts = (message.text or "").strip()

    if len(contacts) < 4:
        await message.answer(
            "Вкажіть коректний телефон або <code>@username</code>, щоб майстри могли зв'язатися:",
            reply_markup=step_reply_keyboard(include_contact=True),
        )
        return

    await state.update_data(contacts=contacts)
    await state.set_state(ClientOrderForm.photo)
    await message.answer(
        "Крок 6/6. Надішліть фото об'єкта/роботи або натисніть «Пропустити без фото»:",
        reply_markup=step_reply_keyboard(include_skip_photo=True),
    )


@router.message(ClientOrderForm.photo)
async def process_photo(message: Message, state: FSMContext, bot: Bot) -> None:
    photo_id: str | None = None
    if message.text and message.text.strip() == "Пропустити без фото":
        photo_id = None
    elif message.photo:
        photo_id = message.photo[-1].file_id
    else:
        await message.answer(
            "Надішліть фото або натисніть «Пропустити без фото»:",
            reply_markup=step_reply_keyboard(include_skip_photo=True),
        )
        return

    data = await state.get_data()
    await state.clear()

    if not message.from_user:
        return

    order = await create_client_order(
        client_tg_id=message.from_user.id,
        client_username=message.from_user.username or "",
        category=data["category_label"],
        description=data["description"],
        location=data["location"],
        budget=data["budget"],
        contacts=data["contacts"],
        photo_file_id=photo_id,
    )

    await message.answer(
        f"✅ <b>Заявку №{order.id} прийнято!</b>\n"
        "Вона передана на перевірку. Після схвалення заявка з'явиться для майстрів.",
        reply_markup=ReplyKeyboardRemove(),
    )

    target_mod_chat = MODERATION_CHAT_ID
    if target_mod_chat:
        try:
            await _send_order_card_to_chat(bot, target_mod_chat, order)
        except Exception as e:
            logging.error(f"Не вдалося надіслати заявку №{order.id} у чат модерації {target_mod_chat}: {e}")
            if ADMIN_ID and str(target_mod_chat) != str(ADMIN_ID):
                try:
                    await _send_order_card_to_chat(bot, ADMIN_ID, order)
                except Exception as fallback_err:
                    logging.error(f"Резервна відправка адміну {ADMIN_ID} також не вдалася: {fallback_err}")


@router.callback_query(F.data.startswith("mod_ok:"))
async def on_approve_client_order(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not callback.data:
        return

    if not _is_admin(callback.from_user.id):
        await callback.answer("Недостатньо прав", show_alert=True)
        return

    try:
        order_id = int(callback.data.split(":", maxsplit=1)[1])
    except ValueError:
        await callback.answer("Некоректний ID заявки", show_alert=True)
        return

    order = await get_client_order(order_id)
    if order is None:
        await callback.answer("Заявку не знайдено", show_alert=True)
        return

    if order.status == "approved":
        await callback.answer("Заявка вже опублікована", show_alert=True)
        return

    await set_client_order_status(order_id, "approved")
    updated_order = await get_client_order(order_id) or order

    cat_code = CLIENT_CATEGORIES.get(order.category, "other")
    job_key = f"client_order_{order.id}"

    await save_job(
        {
            "id": job_key,
            "source": "Прямий замовник (Бот)",
            "title": f"{order.category} — {order.location}",
            "description": order.description,
            "budget": order.budget,
            "address": order.location,
            "customer": f"@{order.client_username}" if order.client_username else "Приватний замовник",
            "contact_person": order.contacts,
            "phone": order.contacts,
            "link": "",
        }
    )
    await mark_job_sent(job_key)

    users = await get_users_with_categories(enforce_subscription=_is_subscription_mode())
    recipients = [
        uid for uid, cats in users
        if not cats or cat_code in cats or cat_code == "other"
    ]

    post_text = format_master_post_text(order)

    sent_count = 0
    for user_id in recipients:
        try:
            if order.photo_file_id:
                await bot.send_photo(
                    chat_id=user_id,
                    photo=order.photo_file_id,
                    caption=post_text,
                )
            else:
                await bot.send_message(
                    chat_id=user_id,
                    text=post_text,
                )
            sent_count += 1
            await asyncio.sleep(0.05)
        except Exception as e:
            logging.error(f"Помилка розсилки заявки клієнта №{order.id} користувачу {user_id}: {e}")

    try:
        await bot.send_message(
            chat_id=order.client_tg_id,
            text=(
                f"✅ <b>Вашу заявку №{order.id} схвалено та опубліковано!</b>\n"
                f"Її отримали <b>{sent_count}</b> майстрів за відповідною категорією."
            ),
        )
    except Exception:
        pass

    await callback.answer(f"Опубліковано ({sent_count})")

    if callback.message:
        try:
            updated_card_text = format_admin_card_text(updated_order)
            if updated_order.photo_file_id:
                await callback.message.edit_caption(
                    caption=updated_card_text,
                    reply_markup=moderation_keyboard(order.id, status="approved"),
                )
            else:
                await callback.message.edit_text(
                    text=updated_card_text,
                    reply_markup=moderation_keyboard(order.id, status="approved"),
                )
        except Exception:
            try:
                await callback.message.edit_reply_markup(
                    reply_markup=moderation_keyboard(order.id, status="approved")
                )
            except Exception:
                pass

        confirm_msg = (
            f"✅ <b>Опубліковано! Заявку №{order.id} надіслано {sent_count} майстрам.</b>\n"
            f"Статус у базі: <b>✅ Опубліковано</b>\n\n"
            f"<b>Опублікований пост:</b>\n{post_text}"
        )
        if order.photo_file_id:
            await bot.send_photo(
                chat_id=callback.message.chat.id,
                photo=order.photo_file_id,
                caption=confirm_msg,
            )
        else:
            await bot.send_message(
                chat_id=callback.message.chat.id,
                text=confirm_msg,
            )


@router.callback_query(F.data.startswith("mod_no:"))
async def on_reject_client_order(callback: CallbackQuery, bot: Bot) -> None:
    if not callback.from_user or not callback.data:
        return

    if not _is_admin(callback.from_user.id):
        await callback.answer("Недостатньо прав", show_alert=True)
        return

    try:
        order_id = int(callback.data.split(":", maxsplit=1)[1])
    except ValueError:
        await callback.answer("Некоректний ID заявки", show_alert=True)
        return

    order = await get_client_order(order_id)
    if order is None:
        await callback.answer("Заявку не знайдено", show_alert=True)
        return

    await set_client_order_status(order_id, "rejected")
    updated_order = await get_client_order(order_id) or order

    try:
        await bot.send_message(
            chat_id=order.client_tg_id,
            text=(
                f"❌ <b>Заявку №{order.id} відхилено модератором.</b>\n"
                "Перевірте повноту опису, локацію або умови та спробуйте надіслати ще раз."
            ),
        )
    except Exception:
        pass

    await callback.answer("Відхилено")
    if callback.message:
        try:
            updated_card_text = format_admin_card_text(updated_order)
            if updated_order.photo_file_id:
                await callback.message.edit_caption(
                    caption=updated_card_text,
                    reply_markup=moderation_keyboard(order.id, status="rejected"),
                )
            else:
                await callback.message.edit_text(
                    text=updated_card_text,
                    reply_markup=moderation_keyboard(order.id, status="rejected"),
                )
        except Exception:
            try:
                await callback.message.edit_reply_markup(
                    reply_markup=moderation_keyboard(order.id, status="rejected")
                )
            except Exception:
                pass

        await bot.send_message(
            chat_id=callback.message.chat.id,
            text=f"❌ Заявку №{order.id} відхилено (статус: <b>❌ Відхилено</b>).",
        )