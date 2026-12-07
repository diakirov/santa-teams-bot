"""Продовження анкети після паузи (регресія KeyError 'full_name', 06.12.2026).

Пауза на пропозиції «взяти минулу анкету» лишала стан confirm без полів
анкети; «Продовжити» намагалося показати підсумок і падало.
"""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import AsyncMock

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from aiogram.fsm.context import FSMContext  # noqa: E402
from aiogram.fsm.storage.base import StorageKey  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402

from app import texts  # noqa: E402
from app.db import repo  # noqa: E402
from app.routers import form as form_router  # noqa: E402
from app.states import FormFill  # noqa: E402

LATEST = {
    "full_name": "Тест Тестенко", "phone": "+380500000000", "address": "Київ, відділення 1",
    "allergies": "-", "wishes": "-",
}


def make_state() -> FSMContext:
    return FSMContext(MemoryStorage(), StorageKey(bot_id=1, chat_id=7, user_id=7))


def make_cb():
    message = SimpleNamespace(answer=AsyncMock(return_value=SimpleNamespace(message_id=100)))
    return SimpleNamespace(message=message, from_user=SimpleNamespace(id=7), answer=AsyncMock())


def resume(state, monkeypatch, latest):
    monkeypatch.setattr(repo, "latest_form", AsyncMock(return_value=latest))
    cb = make_cb()
    asyncio.run(form_router.form_resume(cb, state))
    return cb


def test_resume_on_reuse_offer_repeats_offer(monkeypatch):
    state = make_state()
    asyncio.run(state.set_state(FormFill.paused))
    asyncio.run(state.update_data(
        game_id=1, reuse_offer=True, paused_from=FormFill.confirm.state,
    ))
    cb = resume(state, monkeypatch, LATEST)
    text = cb.message.answer.await_args.args[0]
    assert text == texts.form_reuse_offer(LATEST)
    assert asyncio.run(state.get_state()) == FormFill.confirm.state
    cb.answer.assert_awaited()


def test_resume_on_reuse_offer_without_latest_restarts_fill(monkeypatch):
    state = make_state()
    asyncio.run(state.set_state(FormFill.paused))
    asyncio.run(state.update_data(game_id=1, paused_from=FormFill.confirm.state))
    cb = resume(state, monkeypatch, None)
    assert cb.message.answer.await_args.args[0] == texts.FORM_START
    assert asyncio.run(state.get_state()) == FormFill.full_name.state


def test_resume_on_filled_summary_shows_summary(monkeypatch):
    state = make_state()
    asyncio.run(state.set_state(FormFill.paused))
    asyncio.run(state.update_data(game_id=1, paused_from=FormFill.confirm.state, **LATEST))
    cb = resume(state, monkeypatch, None)
    assert cb.message.answer.await_args.args[0] == texts.form_summary(
        asyncio.run(state.get_data())
    )
