"""Список учасників: хто без анкети — не серед тих, хто в грі."""

import asyncio
import re

from aiogram import Bot

from app import runtime, texts
from app.db import core
from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher
from tests.e2e_scenario import BOB, CAT, OWNER, fill_form


async def _run(db_path: str) -> dict[str, str]:
    await core.connect(db_path)
    session = FakeSession()
    d = Driver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
    runtime.throttling_middleware.set_admins({OWNER, BOB, CAT}, 999)
    seen = {}

    async def members() -> str:
        await d.send(OWNER, "🎄 Мої команди")
        await d.press(OWNER, "Відділ тестування")
        await d.press(OWNER, "Учасники")
        return d.last_text(OWNER)

    try:
        await d.send(OWNER, "➕ Створити команду")
        await d.send(OWNER, "Відділ тестування")
        await d.press(OWNER, "Постійна команда")
        await d.press(OWNER, "Поштою")
        code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)
        for uid in (BOB, CAT):
            await d.send(uid, f"/start {code}")
        for uid in (OWNER, BOB):
            await d.send(uid, "📝 Моя анкета")
            await fill_form(d, uid)
        seen["registration"] = await members()
        await d.send(OWNER, "🎄 Мої команди")
        await d.press(OWNER, "Відділ тестування")
        await d.press(OWNER, "Жеребкування")
        await d.press(OWNER, "Провести")
        seen["drawn"] = await members()
    finally:
        await core.close()
    return seen


def test_person_without_form_is_listed_separately(tmp_path):
    seen = asyncio.run(_run(str(tmp_path / "m.db")))
    assert seen["registration"] == (
        "✅ З анкетою (2):\n• @user100 👑\n• @user200\n\n"
        "⏳ Ще без анкети (1):\n• @user300"
    )
    assert seen["drawn"] == (
        "🎁 У грі (2):\n• @user100 👑\n• @user200\n\n"
        "💤 Не в цій грі (1):\n• @user300"
    )


def test_groups_without_active_game_and_blocked():
    assert texts.members_list(None, [], [], ["@a 👑", "@b"], ["@c"]).as_kwargs()["text"] == (
        "👥 У команді (2):\n• @a 👑\n• @b\n\n🚫 Заблоковані (1):\n• @c"
    )


def test_skipped_player_is_not_among_those_without_form():
    assert texts.members_list("registration", ["@a"], [], ["@b"], []).as_kwargs()["text"] == (
        "✅ З анкетою (1):\n• @a\n\n💤 Не в цій грі (1):\n• @b"
    )
