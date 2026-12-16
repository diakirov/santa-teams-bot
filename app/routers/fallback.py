"""Останній роутер: усе, що ніхто не впіймав."""

from aiogram import Router
from aiogram.types import CallbackQuery, Message

from app import texts

router = Router(name="fallback")


@router.message()
async def unknown(message: Message) -> None:
    await message.answer(texts.UNKNOWN)


@router.callback_query()
async def stale_button(cb: CallbackQuery) -> None:
    """Кнопка, яку вже ніхто не обробляє (стан змінився, повідомлення старе).
    Без відповіді Telegram крутить годинник, а людина думає, що бот зламався.
    Кнопки анкети — окремо й помітно: людина має знати, що нічого не збережено."""
    if (cb.data or "").startswith("f:"):
        await cb.answer(texts.STALE_FORM_BUTTON, show_alert=True)
    else:
        await cb.answer(texts.STALE_BUTTON)
