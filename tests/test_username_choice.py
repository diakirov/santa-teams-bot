"""Крок «показувати юзернейм?» в анкеті та ніки у списку пар."""

import asyncio
import re
import sqlite3

from aiogram import Bot

from app import runtime, texts
from app.db import core, repo
from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher
from tests.e2e_scenario import BOB, CAT, FORM, OWNER, fill_form

TEAM = "Відділ тестування"


def play(db_path, scenario):
    async def run():
        await core.connect(str(db_path))
        session = FakeSession()
        d = Driver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
        runtime.throttling_middleware.set_admins({OWNER, BOB, CAT}, 999)
        try:
            return await scenario(d)
        finally:
            await core.close()
    return asyncio.run(run())


async def make_team(d: Driver, members=(BOB, CAT)) -> None:
    await d.send(OWNER, "➕ Створити команду")
    await d.send(OWNER, TEAM)
    await d.press(OWNER, "Постійна команда")
    await d.press(OWNER, "Поштою")
    code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)
    for uid in members:
        await d.send(uid, f"/start {code}")


async def open_card(d: Driver) -> None:
    await d.send(OWNER, "🎄 Мої команди")
    await d.press(OWNER, TEAM)


async def forget_choice() -> None:
    """Анкета, збережена до появи питання."""
    await core.db().execute("UPDATE forms SET show_username=NULL, updated_at='2026-01-01T00:00:00Z'")
    await core.db().commit()


async def choice_of(uid: int, game_id: int = 1):
    return (await repo.get_form(game_id, uid))["show_username"]


def test_pairs_show_nicks_as_chain_and_giver_sees_only_allowed(tmp_path):
    async def scenario(d):
        await make_team(d)
        for uid in (OWNER, BOB, CAT):
            await d.send(uid, "📝 Моя анкета")
            await fill_form(d, uid)
        await open_card(d)
        await d.press(OWNER, "Жеребкування")
        await d.press(OWNER, "Провести")
        for act in ("pairs", "pairs2", "pairs3"):
            await d.press_raw(OWNER, f"t:{act}:1")
        pairs = {p["giver_id"]: p["receiver_id"] for p in await repo.pairs_of_game(1)}
        shown = d.last_text(OWNER)
        for uid in (OWNER, BOB, CAT):
            await d.send(uid, "🎁 Мій отримувач")
        return pairs, shown, {u: d.texts_to(u) for u in (OWNER, BOB, CAT)}

    pairs, shown, inbox = play(tmp_path / "p.db", scenario)
    short = {OWNER: "Організатор Т.", BOB: "Боб Т.", CAT: "Кіт Т."}
    giver, expected = OWNER, ["Пари 🎁", ""]
    for _ in range(3):
        r = pairs[giver]
        expected.append(f"{short[giver]} (@user{giver}) → {short[r]} (@user{r})")
        giver = r
    assert shown == "\n".join(expected)

    for uid, receiver in pairs.items():
        cards = [t for t in inbox[uid] if t.startswith("🎁 Твій отримувач")]
        assert len(cards) == 2  # розсилка і «Мій отримувач»
        for card in cards:
            assert FORM[receiver][0] in card
            assert (f"@user{receiver}" in card) == (receiver != BOB)


def test_choice_is_a_separate_step_and_needs_button(tmp_path):
    async def scenario(d):
        await make_team(d, ())
        await d.send(OWNER, "📝 Моя анкета")
        for answer in FORM[OWNER]:
            await d.send(OWNER, answer)
        assert d.last_text(OWNER) == texts.FORM_ASK_SHOW_USERNAME
        await d.send(OWNER, "так")
        assert d.last_text(OWNER) == texts.FORM_USE_BUTTONS
        # пауза на цьому кроці повертає питання разом із кнопками
        await d.send(OWNER, "🎄 Мої команди")
        await d.press(OWNER, "Продовжити")
        assert d.last_text(OWNER) == texts.FORM_ASK_SHOW_USERNAME
        await d.press(OWNER, "Ні, не показувати")
        assert "Юзернейм дарувальнику: не показувати" in d.last_text(OWNER)
        # передумати можна з підсумку
        await d.press(OWNER, "Юзернейм")
        await d.press(OWNER, "Так, показувати")
        assert "Юзернейм дарувальнику: показати" in d.last_text(OWNER)
        await d.press(OWNER, "Все вірно")
        assert await choice_of(OWNER) == 1

    play(tmp_path / "s.db", scenario)


def test_old_form_asks_once_before_saving(tmp_path):
    async def scenario(d):
        await make_team(d, ())
        await d.send(OWNER, "📝 Моя анкета")
        await fill_form(d, OWNER)
        await forget_choice()

        # редагування старої анкети
        await d.send(OWNER, "📝 Моя анкета")
        assert "Юзернейм" not in d.last_text(OWNER)
        await d.press(OWNER, "Змінити анкету")
        await d.press(OWNER, "Все вірно")
        assert d.last_text(OWNER) == texts.FORM_ASK_SHOW_USERNAME
        await d.press(OWNER, "Ні, не показувати")
        await d.press(OWNER, "Все вірно")
        assert await choice_of(OWNER) == 0

        # «Так, актуально» в новій грі: стару відповідь не вигадуємо, а питаємо
        await forget_choice()
        await d.send(OWNER, "➕ Створити команду")
        await d.send(OWNER, "Друга")
        await d.press(OWNER, "Постійна команда")
        await d.press(OWNER, "Поштою")
        await d.press_raw(OWNER, "f:pickgame:2")
        await d.press(OWNER, "Так, актуально")
        assert d.last_text(OWNER) == texts.FORM_ASK_SHOW_USERNAME
        assert await repo.get_form(2, OWNER) is None
        await d.press(OWNER, "Так, показувати")
        await d.press(OWNER, "Все вірно")
        assert await choice_of(OWNER, 2) == 1

        # а коли відповідь уже є — «Так, актуально» знову в одне натискання
        await d.send(OWNER, "➕ Створити команду")
        await d.send(OWNER, "Третя")
        await d.press(OWNER, "Постійна команда")
        await d.press(OWNER, "Поштою")
        await d.press_raw(OWNER, "f:pickgame:3")
        await d.press(OWNER, "Так, актуально")
        assert d.last_text(OWNER) == texts.FORM_SAVED
        assert (await repo.get_form(3, OWNER))["show_username"] is not None

    play(tmp_path / "o.db", scenario)


def test_person_without_username_is_not_asked(tmp_path, monkeypatch):
    monkeypatch.setattr(Driver, "_user", staticmethod(
        lambda uid, username=None: {"id": uid, "is_bot": False, "first_name": "U"}))

    async def scenario(d):
        await make_team(d, ())
        await d.send(OWNER, "📝 Моя анкета")
        for answer in FORM[OWNER]:
            await d.send(OWNER, answer)
        assert "Перевір, будь ласка" in d.last_text(OWNER)
        assert "👁 Юзернейм: у тебе його немає" in d.last_text(OWNER)
        buttons = [b["text"] for row in d.session.calls[-1][1]["reply_markup"]["inline_keyboard"]
                   for b in row]
        assert "✏️ Юзернейм" not in buttons
        await d.press(OWNER, "Все вірно")
        assert d.last_text(OWNER) == texts.FORM_SAVED
        assert await choice_of(OWNER) is None

    play(tmp_path / "n.db", scenario)


def test_migration_keeps_old_forms_unasked(tmp_path):
    path = tmp_path / "old.db"

    async def scenario(d):
        await make_team(d, ())
        await d.send(OWNER, "📝 Моя анкета")
        await fill_form(d, OWNER)

    play(path, scenario)
    with sqlite3.connect(path) as raw:
        raw.execute("ALTER TABLE forms DROP COLUMN show_username")

    async def after(d):
        form = await repo.get_form(1, OWNER)
        return form["full_name"], form["show_username"]

    assert play(path, after) == (FORM[OWNER][0], None)


def test_long_pairs_list_is_split_without_losing_lines():
    lines = [f"Прізвище{i} І. (@user_name_{i}) → Прізвище{i + 1} І. (@user_name_{i + 1})"
             for i in range(150)]
    parts = texts.pairs_list(lines)
    assert len(parts) > 1 and all(len(p) <= 3800 for p in parts)
    assert "\n".join(parts) == "Пари 🎁\n\n" + "\n".join(lines)
