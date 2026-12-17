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


def _last_message(d, uid):
    for name, p in reversed(d.session.calls):
        if name in ("SendMessage", "EditMessageText") and p.get("chat_id") == uid:
            return p
    return {}


def _mentions(params) -> dict[str, int]:
    """{підпис: id} для text_mention у повідомленні (зсуви — UTF-16)."""
    raw = params["text"].encode("utf-16-le")
    found = {}
    for e in params.get("entities") or []:
        e = e if isinstance(e, dict) else e.model_dump()
        if e["type"] == "text_mention":
            label = raw[e["offset"] * 2:(e["offset"] + e["length"]) * 2].decode("utf-16-le")
            found[label] = e["user"]["id"]
    return found


def test_member_without_nick_is_always_clickable(tmp_path):
    """Без @ніка — посилання на профіль: «id123», доки немає анкети,
    і скорочене ПІБ, щойно вона є; клікабельність лишається в обох випадках."""
    async def run():
        d = await _driver(str(tmp_path / "db.sqlite"), no_nick=(CAT,))
        try:
            await _team(d, members=(BOB, CAT))
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await d.press(OWNER, "Учасники")
            msg = _last_message(d, OWNER)
            assert _mentions(msg) == {f"id{CAT}": CAT}
            assert msg["link_preview_options"]["is_disabled"] is True
            await d.press(OWNER, "Хто без анкети")
            assert _mentions(_last_message(d, OWNER)) == {f"id{CAT}": CAT}

            await _fill_hand(d, CAT, "Кіт Тестовий")
            await d.press(OWNER, "Учасники")
            msg = _last_message(d, OWNER)
            assert _mentions(msg) == {"Кіт Т.": CAT}
            assert "@user" + str(BOB) in msg["text"]  # з ніком — як було
        finally:
            await core.close()

    asyncio.run(run())


def test_people_list_falls_back_to_plain_text_if_telegram_rejects_mentions():
    """Якщо Telegram відхилить посилання на профіль (людина недоступна),
    організатор однаково отримує список — простим текстом."""
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from aiogram.exceptions import TelegramBadRequest
    from aiogram.methods import SendMessage

    from app.routers import teams as teams_router

    rejected = TelegramBadRequest(SendMessage(chat_id=1, text="x"), "Bad Request: USER_ID_INVALID")
    answer = AsyncMock(side_effect=[rejected, None])
    cb = SimpleNamespace(message=SimpleNamespace(answer=answer))
    text = texts.members_list("registration", [texts.person_label(7, None, None)], [], [], [])
    asyncio.run(teams_router._send_people(cb, text))
    assert answer.await_count == 2
    first, second = answer.await_args_list
    assert first.kwargs.get("entities")  # спершу з посиланням на профіль
    assert second.args == ("✅ З анкетою (1):\n• id7",) and "entities" not in second.kwargs
    assert second.kwargs["link_preview_options"].is_disabled is True
