"""Останній роутер: усе, що ніхто не впіймав."""

from aiogram import Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app import texts
from app.states import form_in_progress

router = Router(name="fallback")


@router.message()
async def unknown(message: Message) -> None:
    await message.answer(texts.UNKNOWN)


@router.callback_query()
async def stale_button(cb: CallbackQuery, state: FSMContext) -> None:
    """Кнопка, яку вже ніхто не обробляє (стан змінився, повідомлення старе).
    Без відповіді Telegram крутить годинник, а людина думає, що бот зламався.
    Кнопки анкети — помітно: якщо анкета ще в роботі, кажемо продовжувати з
    поточного кроку; якщо закрита — що нічого не збережено."""
    if not (cb.data or "").startswith("f:"):
        await cb.answer(texts.STALE_BUTTON)
    elif await form_in_progress(state):
        await cb.answer(texts.FORM_PAUSE_BUTTON_STALE, show_alert=True)
    else:
        await cb.answer(texts.STALE_FORM_BUTTON, show_alert=True)
