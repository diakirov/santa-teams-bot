"""Команда «особисто»: анкета без телефону й адреси, перемикання режиму."""

import asyncio
import os
import re

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from aiogram import Bot  # noqa: E402

from app import runtime, texts  # noqa: E402
from app.db import core, repo  # noqa: E402
from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher  # noqa: E402

OWNER, BOB, CAT = 100, 200, 300


async def _driver(db_path: str) -> Driver:
    await core.connect(db_path)
    session = FakeSession()
    d = Driver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
    runtime.throttling_middleware.set_admins({OWNER, BOB, CAT}, 999)
    return d


async def _create_team(d: Driver, how: str) -> str:
    await d.send(OWNER, "/start")
    await d.send(OWNER, "➕ Створити команду")
    await d.send(OWNER, "Офіс")
    await d.press(OWNER, "Постійна команда")
    assert "Як Санта передасть подарунок" in d.last_text(OWNER)
    await d.press(OWNER, how)
    code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)
    for uid in (BOB, CAT):
        await d.send(uid, f"/start {code}")
    return code


async def _open_more_and_press(d: Driver, label: str, act: str) -> None:
    """«⚙️ Ще…» міняє лише клавіатуру (EditMessageReplyMarkup), яку драйвер
    не бачить як повідомлення: перевіряємо кнопку там і тиснемо її callback."""
    await d.press(OWNER, "Ще")
    name, params = d.session.calls[-2] if d.session.calls[-1][0] == "AnswerCallbackQuery" \
        else d.session.calls[-1]
    assert name == "EditMessageReplyMarkup"
    buttons = [b for row in params["reply_markup"]["inline_keyboard"] for b in row]
    (button,) = [b for b in buttons if label in b["text"]]
    assert button["callback_data"] == f"t:{act}:1"
    await d.press_raw(OWNER, button["callback_data"])


async def _save(d: Driver, uid: int) -> None:
    """«Все вірно»; якщо бот спершу питає про показ @ніка — відповідаємо «ні»."""
    for _ in range(3):
        if "Показувати твій справжній юзернейм" in d.last_text(uid):
            await d.press(uid, "Ні, не показувати")
            continue
        await d.press(uid, "Все вірно")
        if "Показувати твій справжній юзернейм" not in d.last_text(uid):
            return
    raise AssertionError("анкету не вдалося зберегти")


async def _fill_hand(d: Driver, uid: int, name: str) -> None:
    await d.send(uid, "📝 Моя анкета")
    await d.send(uid, name)
    await d.press(uid, "Немає")
    await d.send(uid, "Чай")
    await _save(d, uid)


def test_hand_team_skips_phone_and_address(tmp_path):
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            for uid, name in ((OWNER, "Оля"), (BOB, "Боб"), (CAT, "Кіт")):
                await _fill_hand(d, uid, name)
                # жодного питання про телефон чи адресу, підсумок без них
                asked = "\n".join(d.texts_to(uid))
                assert "номер телефону" not in asked and "Нової Пошти" not in asked
                summary = [t for t in d.texts_to(uid) if "Перевір, будь ласка" in t][-1]
                assert "📞" not in summary and "📍" not in summary
                form = await repo.get_form(1, uid)
                assert form["phone"] == "" and form["address"] == ""

            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            assert "анкет 3/3" in d.last_text(OWNER)
            assert "🤝 особисто" in d.last_text(OWNER)
            await d.press(OWNER, "Жеребкування")
            assert "Всі анкети на місці" in d.last_text(OWNER)
            await d.press(OWNER, "Провести")
            for uid in (OWNER, BOB, CAT):
                got = [t for t in d.texts_to(uid) if t.startswith("🎁 Твій отримувач")]
                assert got and "📞" not in got[0] and "📍" not in got[0]
                assert "вручаєте особисто" in got[0]
        finally:
            await core.close()

    asyncio.run(scenario())


def test_switch_hand_to_post_asks_for_missing(tmp_path):
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            await _fill_hand(d, BOB, "Боб")

            # організатор перемикає на «поштою»: підтвердження, бо є неповна анкета
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await _open_more_and_press(d, "Дарувати поштою", "dpost")
            assert "Анкет без телефону й даних Нової пошти: 1" in d.last_text(OWNER)
            await d.press(OWNER, "Так")
            assert "📦 поштою" in d.last_text(OWNER)
            assert "анкет 0/3" in d.last_text(OWNER)  # неповна не рахується

            # Бобу прийшло прохання; доповнює лише телефон і адресу
            assert "тепер дарує подарунки поштою" in d.last_text(BOB)
            await d.press(BOB, "Змінити анкету")
            assert "бракує телефону й даних Нової пошти" in d.last_text(BOB)
            await d.send(BOB, "0502223344")
            await d.send(BOB, "Київ, відділення 5")
            summary = d.last_text(BOB)
            assert "Перевір, будь ласка" in summary
            assert "380 50 222 33 44" in summary and "Київ, відділення 5" in summary
            assert "👤 ПІБ: Боб" in summary and "Чай" in summary
            await _save(d, BOB)
            form = await repo.get_form(1, BOB)
            assert form["phone"] == "380502223344" and form["address"] == "Київ, відділення 5"
            assert [p["user_id"] for p in await repo.users_without_form(1)] == [OWNER, CAT]

            # назад на «особисто» — без підтвердження; дані не стираються, але
            # не показуються, а при збереженні анкети вже не пишуться
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await _open_more_and_press(d, "Дарувати особисто", "dhand")
            assert "🤝 особисто" in d.last_text(OWNER)
            assert "анкет 1/3" in d.last_text(OWNER)
            await d.send(BOB, "📝 Моя анкета")
            assert "📞" not in d.last_text(BOB)
            await d.press(BOB, "Змінити анкету")
            assert "✏️ Телефон" not in str(d.session.calls[-1])
            await _save(d, BOB)
            form = await repo.get_form(1, BOB)
            assert form["phone"] == "" and form["address"] == ""
        finally:
            await core.close()

    asyncio.run(scenario())


def test_reuse_hand_form_in_post_team_asks_phone(tmp_path):
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            await _fill_hand(d, BOB, "Боб")

            # друга команда — поштою; Боб бере минулу анкету
            await d.send(OWNER, "➕ Створити команду")
            await d.send(OWNER, "Друзі")
            await d.press(OWNER, "Постійна команда")
            await d.press(OWNER, "Поштою")
            code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)
            await d.send(BOB, f"/start {code}")
            await d.send(BOB, "📝 Моя анкета")
            await d.press(BOB, "Друзі")  # Боб у двох іграх — бот питає, для якої
            offer = d.last_text(BOB)
            assert "минула анкета" in offer and "📞 —" in offer
            await d.press(BOB, "Так")
            assert "бракує телефону й даних Нової пошти" in d.last_text(BOB)
            await d.send(BOB, "0502223344")
            await d.send(BOB, "Львів, відділення 2")
            await _save(d, BOB)
            games = {g["team_name"]: g["game_id"] for g in await repo.open_games_of_user(BOB)}
            form = await repo.get_form(games["Друзі"], BOB)
            assert form["full_name"] == "Боб" and form["address"] == "Львів, відділення 2"
        finally:
            await core.close()

    asyncio.run(scenario())


def test_organizer_sees_missing_and_incomplete_apart(tmp_path):
    """Без анкети й неповна анкета — окремі групи й окремі нагадування."""
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            await _fill_hand(d, BOB, "Боб")
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await _open_more_and_press(d, "Дарувати поштою", "dpost")
            await d.press(OWNER, "Так")

            await d.press(OWNER, "Хто без анкети")
            listing = d.last_text(OWNER)
            assert "Без анкети (2):\n• @user100\n• @user300" in listing
            assert "Анкета неповна — бракує телефону чи даних Нової пошти (1):\n• @user200" in listing

            await d.press(OWNER, "Учасники")
            assert "@user200 ⚠️ анкета неповна" in d.last_text(OWNER)

            await d.press(OWNER, "Нагадати")
            alert = [p["text"] for n, p in d.session.calls if n == "AnswerCallbackQuery"
                     and p.get("text", "").startswith("Нагадування надіслано")][-1]
            assert alert == "Нагадування надіслано ✅\nБез анкети: 2/2\nНеповні анкети: 1/1"
            assert d.last_text(CAT) == texts.REMIND_TEXT
            assert d.last_text(BOB) == texts.remind_incomplete_text("Офіс")
            # у неповної — кнопка, що веде просто до відсутніх полів
            await d.press(BOB, "Змінити анкету")
            assert "бракує телефону й даних Нової пошти" in d.last_text(BOB)
            await d.send(BOB, "/cancel")

            # Кіт заповнює повну анкету — жеребкування бачить обидві групи окремо
            await d.send(CAT, "📝 Моя анкета")
            for answer in ("Кіт", "0503334455", "Одеса, відділення 3"):
                await d.send(CAT, answer)
            await d.press(CAT, "Немає")
            await d.press(CAT, "Немає")
            await _save(d, CAT)
            await d.send(OWNER, "📝 Моя анкета")
            for answer in ("Оля", "0501112233", "Київ, відділення 1", "-", "Книжку"):
                await d.send(OWNER, answer)
            await _save(d, OWNER)
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await d.press(OWNER, "Жеребкування")
            confirm = d.last_text(OWNER)
            assert "Без анкети" not in confirm
            assert "Анкета неповна (бракує телефону чи даних Нової пошти) — 1 учасн.:\n• @user200" in confirm
            assert "для 2 учасників із повними анкетами" in confirm
        finally:
            await core.close()

    asyncio.run(scenario())


def test_hand_team_with_username_choice(tmp_path):
    """«Особисто» + показ @ніка: питання без «посилки», кнопка «✏️ Юзернейм»,
    «Ім'я» замість «ПІБ», а дарувальник бачить @нік, лише якщо дозволили."""
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            for uid, name, show in ((OWNER, "Оля", True), (BOB, "Боб", True), (CAT, "Кіт", False)):
                await d.send(uid, "📝 Моя анкета")
                await d.send(uid, name)
                await d.press(uid, "Немає")
                await d.send(uid, "Чай")
                assert d.last_text(uid) == texts.FORM_ASK_SHOW_USERNAME_HAND
                assert "посилк" not in d.last_text(uid)
                await d.press(uid, "Так, показувати" if show else "Ні, не показувати")
                summary = d.last_text(uid)
                assert "👤 Ім'я:" in summary and "ПІБ" not in summary
                await d.press(uid, "Ім'я")  # правка імені на звірці
                assert d.last_text(uid) == texts.FORM_FIX_NAME_HAND
                await d.send(uid, name)
                await d.press(uid, "Юзернейм")  # вибір можна змінити зі звірки
                await d.press(uid, "Так, показувати" if show else "Ні, не показувати")
                await d.press(uid, "Все вірно")
                assert (await repo.get_form(1, uid))["show_username"] == int(show)

            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await d.press(OWNER, "Жеребкування")
            await d.press(OWNER, "Провести")
            shown = {OWNER: True, BOB: True, CAT: False}
            for giver in (OWNER, BOB, CAT):
                (pair,) = [p for p in await repo.pairs_of_game(1) if p["giver_id"] == giver]
                msg = [t for t in d.texts_to(giver) if "Твій отримувач" in t][-1]
                receiver = pair["receiver_id"]
                assert "👤 Ім'я:" in msg and "📞" not in msg and "🤝" in msg
                assert ("💬 Юзернейм: @user" + str(receiver) in msg) == shown[receiver]
        finally:
            await core.close()

    asyncio.run(scenario())


def test_switch_to_hand_midform_skips_phone_and_address(tmp_path):
    """Організатор перемкнув на «особисто», поки людина заповнює анкету:
    наступний крок уже без телефону й адреси, на звірці їх немає."""
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Поштою")
            await d.send(BOB, "📝 Моя анкета")
            await d.send(BOB, "Боб Тестовий")
            assert d.last_text(BOB) == texts.FORM_ASK_PHONE
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await _open_more_and_press(d, "Дарувати особисто", "dhand")
            await d.send(BOB, "0502223344")  # відповідь на старе питання
            assert d.last_text(BOB) == texts.FORM_SWITCHED_TO_HAND
            await d.press(BOB, "Немає")
            await d.send(BOB, "Чай")
            if "Показувати твій справжній юзернейм" in d.last_text(BOB):
                await d.press(BOB, "Ні, не показувати")
            summary = d.last_text(BOB)
            assert "📞" not in summary and "📍" not in summary and "👤 Ім'я:" in summary
            await _save(d, BOB)
            form = await repo.get_form(1, BOB)
            assert form["phone"] == "" and form["address"] == ""
        finally:
            await core.close()

    asyncio.run(scenario())


def test_reuse_after_switch_to_post_keeps_phone_and_address(tmp_path):
    """Пропозицію взяти минулу анкету показали в команді «особисто», а до
    натискання «Так, актуально» команду перемкнули на «поштою»: телефон і
    адреса з минулої анкети мають зберегтися, а не стертися."""
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")  # «Офіс», команда 1
            await d.send(OWNER, "➕ Створити команду")
            await d.send(OWNER, "Пошта")
            await d.press(OWNER, "Постійна команда")
            await d.press(OWNER, "Поштою")
            code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)
            await d.send(BOB, f"/start {code}")
            await d.send(BOB, "📝 Моя анкета")
            await d.press(BOB, "Пошта")
            for answer in ("Боб Тестовий", "0502223344", "Київ, відділення 1", "горіхи", "Чай"):
                await d.send(BOB, answer)
            await d.press(BOB, "Так, показувати")
            await d.press(BOB, "Все вірно")

            await d.send(BOB, "📝 Моя анкета")
            await d.press(BOB, "Офіс")
            assert "минула анкета" in d.last_text(BOB)
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await _open_more_and_press(d, "Дарувати поштою", "dpost")
            if "Перемкнути команду на доставку поштою" in d.last_text(OWNER):
                await d.press(OWNER, "Так")  # питає лише, коли є неповні анкети
            assert "поштою" in d.last_text(OWNER)
            await d.press(BOB, "Так, актуально")
            form = await repo.get_form(1, BOB)
            assert form["phone"] == "380502223344" and form["address"] == "Київ, відділення 1"
        finally:
            await core.close()

    asyncio.run(scenario())


def test_switch_to_post_asks_to_check_full_name(tmp_path):
    """«Особисто» → «поштою»: в анкеті могло лишитись саме ім'я — просимо ПІБ."""
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            await _fill_hand(d, BOB, "Боб")
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await _open_more_and_press(d, "Дарувати поштою", "dpost")
            await d.press(OWNER, "Так")
            assert "повне ПІБ" in d.last_text(BOB)  # сповіщення про перемикання
            await d.send(BOB, "📝 Моя анкета")
            await d.press(BOB, "Змінити анкету")
            await _save(d, BOB)
            assert d.last_text(BOB) == texts.FORM_MISSING_DELIVERY
            assert "«✏️ ПІБ»" in d.last_text(BOB)
        finally:
            await core.close()

    asyncio.run(scenario())


def test_organizer_switches_mode_from_own_form_summary(tmp_path):
    """Організатор дійшов до звірки своєї анкети, через картку перемкнув режим
    і натиснув «Все вірно»: анкета жива, бот доповнює телефон і адресу."""
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            await d.send(OWNER, "📝 Моя анкета")
            await d.send(OWNER, "т")
            await d.press(OWNER, "Немає")
            await d.send(OWNER, "о")
            await d.press(OWNER, "Так, показувати")
            assert "Перевір, будь ласка" in d.last_text(OWNER)

            await d.send(OWNER, "🎄 Мої команди")  # пауза анкети (команда меню)
            await d.press(OWNER, "Продовжити")
            await d.press_raw(OWNER, "t:card:1")  # картка зі старого повідомлення
            await _open_more_and_press(d, "Дарувати поштою", "dpost")
            if "Перемкнути команду на доставку поштою" in d.last_text(OWNER):
                await d.press(OWNER, "Так")
            await d.press(OWNER, "Все вірно")
            assert d.last_text(OWNER) == texts.FORM_MISSING_DELIVERY
            await d.send(OWNER, "0501112233")
            await d.send(OWNER, "Київ, відділення 1")
            await d.press(OWNER, "Все вірно")
            form = await repo.get_form(1, OWNER)
            assert form["phone"] == "380501112233" and form["address"] == "Київ, відділення 1"
        finally:
            await core.close()

    asyncio.run(scenario())


def test_stale_form_button_says_nothing_was_saved(tmp_path):
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            await d.press_raw(BOB, "f:save")  # анкети в роботі немає
            answers = [p for n, p in d.session.calls if n == "AnswerCallbackQuery"]
            assert answers[-1].get("text") == texts.STALE_FORM_BUTTON
            assert answers[-1].get("show_alert") is True
            await d.press_raw(BOB, "t:zzz:1")  # будь-яка інша мертва кнопка
            answers = [p for n, p in d.session.calls if n == "AnswerCallbackQuery"]
            assert answers[-1].get("text") == texts.STALE_BUTTON
        finally:
            await core.close()

    asyncio.run(scenario())


def test_team_wizard_does_not_replace_unsaved_form(tmp_path):
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Поштою")
            await d.send(OWNER, "📝 Моя анкета")
            await d.send(OWNER, "Тест Тестенко")  # бот чекає телефон
            await d.press_raw(OWNER, "t:add:1")  # «➕ Додати вручну» зі старої картки
            answers = [p for n, p in d.session.calls if n == "AnswerCallbackQuery"]
            assert answers[-1].get("text") == texts.FORM_BUSY
            await d.send(OWNER, "0501112233")
            assert d.last_text(OWNER) == texts.FORM_ASK_ADDRESS  # анкета йде далі
        finally:
            await core.close()

    asyncio.run(scenario())


def test_switch_to_hand_accepts_any_answer_on_phone_and_address(tmp_path):
    """Після перемикання на «особисто» відповідь на питання про телефон чи адресу
    може бути будь-якою («ок») — людина не застрягає на перевірці номера."""
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Поштою")
            for uid, answers_before in ((BOB, ("Боб Тестовий",)),
                                        (CAT, ("Кіт Тестовий", "0501112233"))):
                await d.send(uid, "📝 Моя анкета")
                for a in answers_before:
                    await d.send(uid, a)
            assert d.last_text(BOB) == texts.FORM_ASK_PHONE
            assert d.last_text(CAT) == texts.FORM_ASK_ADDRESS
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await _open_more_and_press(d, "Дарувати особисто", "dhand")
            for uid in (BOB, CAT):
                await d.send(uid, "ок")
                assert d.last_text(uid) == texts.FORM_SWITCHED_TO_HAND
                await d.press(uid, "Немає")
                await d.send(uid, "Чай")
                await _save(d, uid)
                form = await repo.get_form(1, uid)
                assert form["phone"] == "" and form["address"] == ""
        finally:
            await core.close()

    asyncio.run(scenario())


def test_member_presses_save_after_switch_to_post(tmp_path):
    """Учасник дійшов до звірки в команді «особисто», власник перемкнув на
    «поштою», учасник тисне «Все вірно»: бот просить телефон і адресу (і нагадує
    про повне ПІБ), а не зберігає неповну анкету й не мовчить."""
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            await d.send(BOB, "📝 Моя анкета")
            await d.send(BOB, "Боб")
            await d.press(BOB, "Немає")
            await d.send(BOB, "Чай")
            await d.press(BOB, "Ні, не показувати")
            assert "👤 Ім'я:" in d.last_text(BOB)  # звірка «особисто»

            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await _open_more_and_press(d, "Дарувати поштою", "dpost")
            if "Перемкнути команду на доставку поштою" in d.last_text(OWNER):
                await d.press(OWNER, "Так")
            transcript_before = len(d.texts_to(BOB))

            await d.press(BOB, "Все вірно")  # кнопка під старою звіркою
            print("\n--- BOB after «Все вірно»:\n" + "\n=====\n".join(d.texts_to(BOB)[transcript_before:]))
            assert await repo.get_form(1, BOB) is None  # неповну не зберегли
            assert d.last_text(BOB) == texts.FORM_MISSING_DELIVERY
            await d.send(BOB, "0502223344")
            assert d.last_text(BOB) == texts.FORM_ASK_ADDRESS
            await d.send(BOB, "Київ, відділення 1")
            summary = d.last_text(BOB)
            print("--- summary:\n" + summary)
            assert "👤 ПІБ: Боб" in summary and "📞" in summary and "📍" in summary
            await d.press(BOB, "Все вірно")
            form = await repo.get_form(1, BOB)
            assert form["phone"] == "380502223344" and form["address"] == "Київ, відділення 1"
        finally:
            await core.close()

    asyncio.run(scenario())


def test_fix_buttons_work_while_completing_phone_and_address(tmp_path):
    """Як було в бою: команду перемкнули на «поштою», поки людина на кроці
    алергій; звірка показує «—» замість телефону й адреси; «Все вірно» → бот
    просить телефон, а людина тисне «✏️ Адреса» / «✏️ Телефон» на звірці."""
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Особисто")
            await d.send(BOB, "📝 Моя анкета")
            await d.send(BOB, "Боб Тестовий")
            assert d.last_text(BOB) == texts.FORM_ASK_ALLERGIES_HAND
            await d.send(OWNER, "🎄 Мої команди")
            await d.press(OWNER, "Офіс")
            await _open_more_and_press(d, "Дарувати поштою", "dpost")
            if "Перемкнути команду на доставку поштою" in d.last_text(OWNER):
                await d.press(OWNER, "Так")
            await d.press(BOB, "Немає")
            await d.send(BOB, "Чай")
            await d.press(BOB, "Ні, не показувати")
            summary = d.last_text(BOB)
            assert "📞 Номер телефону: —" in summary and "📍 Дані для отримання: —" in summary
            await d.press(BOB, "Все вірно")
            assert d.last_text(BOB) == texts.FORM_MISSING_DELIVERY

            await d.press(BOB, "✏️ Пошта")  # кнопка звірки вище
            assert d.last_text(BOB) == texts.FORM_FIX_PROMPTS["address"]
            await d.send(BOB, "Київ, відділення 1")
            assert d.last_text(BOB) == texts.FORM_ASK_PHONE  # телефону досі бракує
            await d.press(BOB, "✏️ Телефон")
            assert d.last_text(BOB) == texts.FORM_FIX_PROMPTS["phone"]
            await d.send(BOB, "0502223344")
            assert "Перевір, будь ласка" in d.last_text(BOB)
            await d.press(BOB, "Все вірно")
            form = await repo.get_form(1, BOB)
            assert form["phone"] == "380502223344" and form["address"] == "Київ, відділення 1"
        finally:
            await core.close()

    asyncio.run(scenario())


def test_stale_form_button_mid_form_says_continue(tmp_path):
    async def scenario():
        d = await _driver(str(tmp_path / "db.sqlite"))
        try:
            await _create_team(d, "Поштою")
            await d.send(BOB, "📝 Моя анкета")
            await d.send(BOB, "Боб Тестовий")  # бот чекає телефон, звірки ще не було
            await d.press_raw(BOB, "f:save")
            answers = [p for n, p in d.session.calls if n == "AnswerCallbackQuery"]
            assert answers[-1].get("text") == texts.FORM_PAUSE_BUTTON_STALE
            await d.press_raw(BOB, "f:fix_wishes")  # правка поля до звірки — не стрибаємо
            answers = [p for n, p in d.session.calls if n == "AnswerCallbackQuery"]
            assert answers[-1].get("text") == texts.FORM_PAUSE_BUTTON_STALE
            await d.send(BOB, "0502223344")
            assert d.last_text(BOB) == texts.FORM_ASK_ADDRESS  # анкета йде своїм ходом
        finally:
            await core.close()

    asyncio.run(scenario())
