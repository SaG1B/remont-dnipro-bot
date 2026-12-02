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

router = Router()

SUPPORT_BTN_TEXT = "🛠 Технічне питання"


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


ADMIN_ID = _get_admin_id()
MODERATION_CHAT_ID = _get_moderation_chat_id()


def _is_admin(user_id: int | None) -> bool:
    return user_id is not None and ADMIN_ID is not None and user_id == ADMIN_ID


class SupportForm(StatesGroup):
    question_text = State()
    admin_reply = State()


def cancel_support_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="❌ Скасувати")]],
        resize_keyboard=True,
    )


def support_admin_keyboard(target_user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="✉️ Відповісти користувачу",
                    callback_data=f"sup_reply:{target_user_id}",
                ),
                InlineKeyboardButton(
                    text="✅ Закрити питання",
                    callback_data="sup_done",
                ),
            ]
        ]
    )


@router.message(Command("support"))
@router.message(F.text == SUPPORT_BTN_TEXT)
async def start_support_flow(message: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(SupportForm.question_text)
    await message.answer(
        "<b>🛠 Технічне питання / Звернення до адміністратора</b>\n\n"
        "Опишіть ваше питання одним повідомленням — адміністратор розгляне його та відповість вам прямо тут у боті:",
        reply_markup=cancel_support_keyboard(),
    )


@router.message(SupportForm.question_text, F.text == "❌ Скасувати")
@router.message(SupportForm.admin_reply, F.text == "❌ Скасувати")
async def cancel_support_flow(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer("Дію скасовано.", reply_markup=ReplyKeyboardRemove())


@router.message(SupportForm.question_text)
async def process_question_text(message: Message, state: FSMContext, bot: Bot) -> None:
    text = (message.text or "").strip()
    if len(text) < 4:
        await message.answer(
            "Напишіть питання трохи детальніше, щоб адміністратор міг допомогти:",
            reply_markup=cancel_support_keyboard(),
        )
        return

    await state.clear()

    if not message.from_user:
        return

    user = message.from_user
    user_tag = f"@{user.username}" if user.username else "без @username"
    full_name = user.full_name or "—"

    await message.answer(
        "✅ <b>Ваше технічне питання передано адміністратору!</b>\n"
        "Очікуйте відповідь у цьому чаті.",
        reply_markup=ReplyKeyboardRemove(),
    )

    target_chat = MODERATION_CHAT_ID
    if not target_chat:
        return

    admin_card = (
        f"🛠 <b>Технічне питання від користувача</b>\n"
        f"• <b>Відправник:</b> {full_name} ({user_tag}, ID: <code>{user.id}</code>)\n\n"
        f"<b>Питання:</b>\n{text}"
    )
    try:
        await bot.send_message(
            chat_id=target_chat,
            text=admin_card,
            reply_markup=support_admin_keyboard(user.id),
        )
    except Exception as e:
        logging.error(f"Не вдалося надіслати питання користувача {user.id} у {target_chat}: {e}")
        if ADMIN_ID and str(target_chat) != str(ADMIN_ID):
            try:
                await bot.send_message(
                    chat_id=ADMIN_ID,
                    text=admin_card,
                    reply_markup=support_admin_keyboard(user.id),
                )
            except Exception as fallback_err:
                logging.error(f"Резервна відправка адміну {ADMIN_ID} не вдалася: {fallback_err}")


@router.callback_query(F.data.startswith("sup_reply:"))
async def on_support_reply_click(callback: CallbackQuery, state: FSMContext) -> None:
    if not callback.from_user or not callback.data:
        return
    if not _is_admin(callback.from_user.id):
        await callback.answer("Недостатньо прав", show_alert=True)
        return

    try:
        target_user_id = int(callback.data.split(":", maxsplit=1)[1])
    except ValueError:
        await callback.answer("Некоректний ID користувача", show_alert=True)
        return

    await state.clear()
    await state.set_state(SupportForm.admin_reply)
    await state.update_data(reply_target_user_id=target_user_id)
    await callback.answer()

    if callback.message:
        await callback.message.reply(
            f"✍️ Напишіть відповідь для користувача <code>{target_user_id}</code> (або натисніть «❌ Скасувати»):",
            reply_markup=cancel_support_keyboard(),
        )


@router.message(SupportForm.admin_reply)
async def send_admin_support_reply(message: Message, state: FSMContext, bot: Bot) -> None:
    if not message.from_user or not _is_admin(message.from_user.id):
        return

    reply_text = (message.text or "").strip()
    if not reply_text:
        await message.answer("Введіть текст відповіді.", reply_markup=cancel_support_keyboard())
        return

    data = await state.get_data()
    target_user_id = data.get("reply_target_user_id")
    await state.clear()

    if not target_user_id:
        await message.answer("Не знайдено отримувача відповіді.", reply_markup=ReplyKeyboardRemove())
        return

    try:
        await bot.send_message(
            chat_id=int(target_user_id),
            text=(
                "💬 <b>Відповідь адміністратора «БудДніпро»:</b>\n\n"
                f"{reply_text}"
            ),
        )
        await message.answer(
            f"✅ Відповідь надіслано користувачу <code>{target_user_id}</code>.",
            reply_markup=ReplyKeyboardRemove(),
        )
    except Exception as e:
        logging.error(f"Помилка відправки відповіді користувачу {target_user_id}: {e}")
        await message.answer(
            f"⚠️ Не вдалося надіслати відповідь користувачу <code>{target_user_id}</code>: <code>{e}</code>",
            reply_markup=ReplyKeyboardRemove(),
        )


@router.callback_query(F.data == "sup_done")
async def on_support_done(callback: CallbackQuery) -> None:
    if not callback.from_user:
        return
    if not _is_admin(callback.from_user.id):
        await callback.answer("Недостатньо прав", show_alert=True)
        return

    await callback.answer("Питання закрито")
    if callback.message:
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass