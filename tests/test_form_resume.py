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

from app import keyboards as kb  # noqa: E402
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
    message = SimpleNamespace(
        answer=AsyncMock(return_value=SimpleNamespace(message_id=100)), chat=SimpleNamespace(id=7),
    )
    return SimpleNamespace(message=message, from_user=SimpleNamespace(id=7), answer=AsyncMock())


def resume(state, monkeypatch, latest):
    monkeypatch.setattr(repo, "latest_form", AsyncMock(return_value=latest))
    monkeypatch.setattr(repo, "get_user", AsyncMock(return_value={"username": "tester"}))
    monkeypatch.setattr(repo, "game_delivery", AsyncMock(return_value="post"))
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


# ------------------------------------------------------------------ кнопки паузи без паузи
#
# Посилання-запрошення / /start стирають стан, кнопки паузи лишаються в чаті
# (бойовий журнал 15.12.2026: cb:f:resume → unhandled).

BOT_ID = 1
USER_ID = 7


def make_stale_cb():
    message = SimpleNamespace(
        answer=AsyncMock(return_value=SimpleNamespace(message_id=100)),
        edit_reply_markup=AsyncMock(),
        from_user=SimpleNamespace(id=BOT_ID),  # повідомлення з кнопкою — від бота
        chat=SimpleNamespace(id=USER_ID),
    )
    return SimpleNamespace(
        message=message, from_user=SimpleNamespace(id=USER_ID), answer=AsyncMock()
    )


def press_stale(state, act):
    cb = make_stale_cb()
    asyncio.run(form_router.form_pause_button_stale(cb, kb.FormCb(act=act), state))
    return cb


def test_stale_resume_opens_form_for_user_not_bot(monkeypatch):
    open_games = AsyncMock(return_value=[{"game_id": 5}])
    monkeypatch.setattr(repo, "open_games_of_user", open_games)
    monkeypatch.setattr(repo, "get_form", AsyncMock(return_value=LATEST))
    monkeypatch.setattr(repo, "game_delivery", AsyncMock(return_value="post"))
    state = make_state()
    cb = press_stale(state, "resume")
    open_games.assert_awaited_once_with(USER_ID)
    assert cb.message.answer.await_args.args[0] == texts.mydata(LATEST)
    cb.message.edit_reply_markup.assert_awaited()
    cb.answer.assert_awaited()


def test_stale_abort_shows_menu(monkeypatch):
    state = make_state()
    cb = press_stale(state, "abort")
    assert cb.message.answer.await_args.args[0] == texts.CANCELLED
    assert asyncio.run(state.get_state()) is None


def test_stale_button_does_not_break_other_flow(monkeypatch):
    open_games = AsyncMock()
    monkeypatch.setattr(repo, "open_games_of_user", open_games)
    state = make_state()
    asyncio.run(state.set_state(FormFill.phone))
    asyncio.run(state.update_data(game_id=1, full_name="Тест"))
    cb = press_stale(state, "resume")
    open_games.assert_not_awaited()
    cb.message.answer.assert_not_awaited()
    cb.answer.assert_awaited_once_with(texts.FORM_PAUSE_BUTTON_STALE, show_alert=True)
    assert asyncio.run(state.get_state()) == FormFill.phone.state
    assert asyncio.run(state.get_data())["full_name"] == "Тест"


def test_live_pause_handlers_registered_before_stale():
    """Порядок важливий: на живій паузі мають спрацювати form_resume/form_abort."""
    names = [h.callback.__name__ for h in form_router.router.callback_query.handlers]
    stale = names.index("form_pause_button_stale")
    assert names.index("form_resume") < stale
    assert names.index("form_abort") < stale
