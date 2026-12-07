"""Повна гра крізь справжні обробники: створення → вступ → анкети → жеребкування → завершення."""

import asyncio

from app.db import core, repo
from tests import e2e_scenario
from tests.e2e_scenario import BOB, CAT, FORM, NEWBIE, OWNER


def test_full_game_cycle(tmp_path):
    db_path = str(tmp_path / "e2e.db")
    d = asyncio.run(e2e_scenario.run(db_path))

    # новачок бачить кнопки першого кроку
    assert any("Створи першу" in t for t in d.texts_to(NEWBIE))

    # код запрошення — моноширинний (копіюється тапом), рівно там, де код
    created = next(p for n, p in d.session.calls
                   if n == "EditMessageText" and "створено" in p.get("text", ""))
    (entity,) = created["entities"]
    code = created["text"].split("start=")[1].split()[0]
    assert entity["type"] == "code"
    # Telegram рахує позиції в UTF-16 (емодзі 🎉 = 2 одиниці), не в символах Python
    utf16 = created["text"].encode("utf-16-le")
    start, length = entity["offset"] * 2, entity["length"] * 2
    assert utf16[start:start + length].decode("utf-16-le") == code

    # швидкі кнопки записали відповіді
    cat_summary = [t for t in d.texts_to(CAT) if "Перевір, будь ласка" in t][-1]
    assert "⚠️ Алергії: немає" in cat_summary
    assert "🎄 Побажання: немає" in cat_summary

    # кожен отримав рівно одного отримувача — не себе, і всі отримувачі різні
    receivers = {}
    for uid in (OWNER, BOB, CAT):
        got = [t for t in d.texts_to(uid) if t.startswith("🎁 Твій отримувач")]
        assert got, f"{uid} не отримав отримувача"
        name = got[0].split("👤 ПІБ: ")[1].split("\n")[0]
        assert name != FORM[uid][0]
        receivers[uid] = name
    assert len(set(receivers.values())) == 3

    async def check_db():
        await core.connect(db_path)
        try:
            game = await repo.get_game(1)
            assert game["status"] == "finished" and game["auto_finished"] == 0
            assert len(await repo.pairs_of_game(1)) == 3
        finally:
            await core.close()

    asyncio.run(check_db())
