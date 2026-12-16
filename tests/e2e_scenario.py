"""Сценарій повної гри для e2e: працює і на старому коді (порівняння), і на новому."""

import os
import re

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from aiogram import Bot  # noqa: E402

from app import runtime  # noqa: E402
from app.db import core  # noqa: E402

from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher  # noqa: E402

OWNER, BOB, CAT, NEWBIE = 100, 200, 300, 400

FORM = {
    OWNER: ["Організатор Тестовий", "+380501112233", "Київ, відділення 1", "-", "Книжку"],
    BOB: ["Боб Тестовий", "380502223344", "Львів, відділення 2", "горіхи", "Шкарпетки"],
    CAT: ["Кіт Тестовий", "+380503334455", "Одеса, відділення 3", "-", "Чай"],
}


async def fill_form(d: Driver, uid: int) -> None:
    if uid == CAT:  # Кіт відповідає на останні два питання кнопками
        for answer in FORM[uid][:3]:
            await d.send(uid, answer)
        await d.press(uid, "Немає")  # алергії
        await d.press(uid, "Немає")  # побажання
    else:
        for answer in FORM[uid]:
            await d.send(uid, answer)
    # Боб свій юзернейм ховає, решта показує
    await d.press(uid, "Ні, не показувати" if uid == BOB else "Так, показувати")
    await d.press(uid, "Все вірно")


async def run(db_path: str) -> Driver:
    await core.connect(db_path)
    session = FakeSession()
    bot = Bot("42:TEST", session=session)
    d = Driver(fresh_dispatcher(), bot, session)
    # тест «тицяє» миттєво — анти-флуд для тестових людей вимикаємо (лише він
    # дивиться на цей список; ролі й права беруться з БД)
    runtime.throttling_middleware.set_admins({OWNER, BOB, CAT, NEWBIE}, 999)
    try:
        await _scenario(d)
    finally:
        await core.close()
    return d


async def _scenario(d: Driver) -> None:
    # новачок без команд
    await d.send(NEWBIE, "/start")
    await d.send(NEWBIE, "🎄 Мої команди")

    # організатор створює постійну команду
    await d.send(OWNER, "/start")
    await d.send(OWNER, "➕ Створити команду")
    await d.send(OWNER, "Відділ тестування")
    await d.press(OWNER, "Постійна команда")
    await d.press(OWNER, "Поштою")
    code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)

    # двоє вступають: один за посиланням, другий вводить код руками
    await d.send(BOB, f"/start {code}")
    await d.send(CAT, "/start")
    await d.send(CAT, "🔑 Ввести код")
    await d.send(CAT, code)

    for uid in (OWNER, BOB, CAT):
        await d.send(uid, "📝 Моя анкета")
        await fill_form(d, uid)

    # Боб посеред редагування тицяє меню, потім продовжує
    await d.send(BOB, "📝 Моя анкета")
    await d.press(BOB, "Змінити анкету")
    await d.send(BOB, "🎄 Мої команди")
    await d.press(BOB, "Продовжити")
    await d.press(BOB, "Все вірно")

    # жеребкування
    await d.send(OWNER, "🎄 Мої команди")
    await d.press(OWNER, "Відділ тестування")
    await d.press(OWNER, "Жеребкування")
    await d.press(OWNER, "Провести")

    for uid in (OWNER, BOB, CAT):
        await d.send(uid, "🎁 Мій отримувач")

    # чужий не може керувати командою
    await d.send(BOB, "🎄 Мої команди")

    # завершення гри
    await d.send(OWNER, "🎄 Мої команди")
    await d.press(OWNER, "Відділ тестування")
    await d.press(OWNER, "Завершити гру")
    await d.press(OWNER, "Завершити")

    await d.send(BOB, "/help")
