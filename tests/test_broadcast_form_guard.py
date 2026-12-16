"""Майстер розсилки й анкета адміна: одне не затирає інше, меню закриває майстер."""

import asyncio
import json
import os
import re

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from aiogram import Bot  # noqa: E402

from app import runtime, texts  # noqa: E402
from app.db import core  # noqa: E402
from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher  # noqa: E402

OWNER, ADMIN = 100, 999


async def _driver(db_path: str) -> Driver:
    await core.connect(db_path)
    session = FakeSession()
    d = Driver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
    runtime.throttling_middleware.set_admins({OWNER, ADMIN}, ADMIN)
    return d


async def _state(uid: int):
    cur = await core.db().execute(
        "SELECT state, data FROM fsm_state WHERE key=?", (f"42:{uid}:{uid}",)
    )
    row = await cur.fetchone()
    return (row[0], json.loads(row[1])) if row else (None, {})


def test_menu_button_closes_broadcast_wizard(tmp_path):
    async def run():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await d.send(ADMIN, "/start")
            await d.send(ADMIN, "/broadcast")
            assert (await _state(ADMIN))[0] == "Broadcast:text"
            await d.send(ADMIN, "🎄 Мої команди")
            assert (await _state(ADMIN))[0] is None  # майстер закрито
            assert "Ось так це побачать люди" not in "\n".join(d.texts_to(ADMIN)[-2:])
            await d.send(ADMIN, "дякую")  # випадковий текст — не прев'ю розсилки
            assert all("Ось так це побачать люди" not in t for t in d.texts_to(ADMIN))
        finally:
            await core.close()

    asyncio.run(run())


def test_broadcast_does_not_drop_admins_form_draft(tmp_path):
    async def run():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await d.send(ADMIN, "/start")
            await d.send(ADMIN, "/admin")  # панель з кнопкою «📣 Розсилка»
            await d.send(OWNER, "/start")
            await d.send(OWNER, "➕ Створити команду")
            await d.send(OWNER, "Офіс")
            await d.press(OWNER, "Постійна команда")
            await d.press(OWNER, "Поштою")
            code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)
            await d.send(ADMIN, f"/start {code}")
            await d.send(ADMIN, "📝 Моя анкета")
            await d.send(ADMIN, "Тест Тестенко")
            await d.send(ADMIN, "0501112233")
            assert (await _state(ADMIN))[0] == "FormFill:address"

            await d.press(ADMIN, "Розсилка")  # кнопка зі старої панелі
            assert (await _state(ADMIN))[0] == "FormFill:address"  # чернетка ціла
            answers = [p for n, p in d.session.calls if n == "AnswerCallbackQuery"]
            assert answers[-1].get("text") == texts.BROADCAST_FORM_BUSY

            await d.send(ADMIN, "Київ, відділення 1")  # анкета йде далі
            assert (await _state(ADMIN))[0] == "FormFill:allergies"
        finally:
            await core.close()

    asyncio.run(run())
