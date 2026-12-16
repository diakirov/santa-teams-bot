"""Знахідки перевірки перед релізом: чужа гра, спойлер-попередження, тексти."""

import asyncio
import os
import re

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from aiogram import Bot  # noqa: E402

from app import runtime, texts  # noqa: E402
from app.db import core, repo  # noqa: E402
from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher  # noqa: E402

OWNER, BOB, CAT, EVE = 100, 200, 300, 500


class NoNickDriver(Driver):
    """Драйвер, де в частини людей немає @ніка."""
    no_nick: set[int] = set()

    def _user(self, uid, username=None):
        user = super()._user(uid, username)
        if uid in self.no_nick:
            user.pop("username", None)
        return user


async def _driver(db_path: str, no_nick=()) -> NoNickDriver:
    await core.connect(db_path)
    session = FakeSession()
    d = NoNickDriver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
    d.no_nick = set(no_nick)
    runtime.throttling_middleware.set_admins({OWNER, BOB, CAT, EVE}, 999)
    return d


async def _team(d: Driver, how: str = "Особисто", members=(BOB, CAT)) -> None:
    await d.send(OWNER, "/start")
    await d.send(OWNER, "➕ Створити команду")
    await d.send(OWNER, "Офіс")
    await d.press(OWNER, "Постійна команда")
    await d.press(OWNER, how)
    code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)
    for uid in members:
        await d.send(uid, f"/start {code}")


async def _fill_hand(d: Driver, uid: int, name: str) -> None:
    await d.send(uid, "📝 Моя анкета")
    await d.send(uid, name)
    await d.press(uid, "Немає")
    await d.send(uid, "Чай")
    if "Показувати твій справжній юзернейм" in d.last_text(uid):
        await d.press(uid, "Ні, не показувати")
    await d.press(uid, "Все вірно")


def test_outsider_cannot_fill_form_in_foreign_game(tmp_path):
    async def run():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _team(d, members=(BOB,))
            await d.send(EVE, "/start")
            await d.press_raw(EVE, "f:pickgame:1")  # підроблена кнопка вибору гри
            answers = [p for n, p in d.session.calls if n == "AnswerCallbackQuery"]
            assert answers[-1].get("text") == "Ти не в цій грі 🤔"
            await d.send(EVE, "Єва")
            assert await repo.get_form(1, EVE) is None
        finally:
            await core.close()

    asyncio.run(run())


def test_organizer_outside_pairs_sees_them_without_spoiler_warning(tmp_path):
    async def run():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _team(d, members=(BOB, CAT))
            for uid, name in ((BOB, "Боб"), (CAT, "Кіт")):
                await _fill_hand(d, uid, name)
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await d.press(OWNER, "Жеребкування")
            await d.press(OWNER, "Провести")
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await d.press(OWNER, "Показати пари")
            shown = d.last_text(OWNER)
            assert shown.startswith("Пари 🎁") and texts.PAIRS_WARNING not in d.texts_to(OWNER)
        finally:
            await core.close()

    asyncio.run(run())


def test_wishes_are_last_question_without_nick(tmp_path):
    async def run():
        d = await _driver(str(tmp_path / "db.sqlite"), no_nick=(CAT,))
        try:
            await _team(d, members=(BOB, CAT))
            for uid in (BOB, CAT):
                await d.send(uid, "📝 Моя анкета")
                await d.send(uid, "Тест")
                await d.press(uid, "Немає")
            assert d.last_text(BOB) == texts.FORM_ASK_WISHES  # далі ще питання про @нік
            assert d.last_text(CAT) == texts.FORM_ASK_WISHES_LAST
        finally:
            await core.close()

    asyncio.run(run())


def test_member_without_nick_is_labelled_by_id(tmp_path):
    async def run():
        d = await _driver(str(tmp_path / "db.sqlite"), no_nick=(CAT,))
        try:
            await _team(d, members=(BOB, CAT))
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await d.press(OWNER, "Учасники")
            assert f"• id {CAT}" in d.last_text(OWNER)
        finally:
            await core.close()

    asyncio.run(run())
