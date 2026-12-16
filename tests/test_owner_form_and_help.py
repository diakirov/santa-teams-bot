"""Організатор без анкети чує про це прямо; банка в довідці — посиланням."""

import asyncio
import re

from aiogram import Bot

from app import runtime, texts
from app.db import core
from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher
from tests.e2e_scenario import BOB, CAT, OWNER, fill_form

TEAM = "Відділ тестування"


async def _confirm_text(db_path: str, owner_fills: bool) -> tuple[str, list[str]]:
    await core.connect(db_path)
    session = FakeSession()
    d = Driver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
    runtime.throttling_middleware.set_admins({OWNER, BOB, CAT}, 999)
    try:
        await d.send(OWNER, "➕ Створити команду")
        await d.send(OWNER, TEAM)
        await d.press(OWNER, "Постійна команда")
        await d.press(OWNER, "Поштою")
        code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)
        for uid in (BOB, CAT):
            await d.send(uid, f"/start {code}")
        for uid in (BOB, CAT) + ((OWNER,) if owner_fills else ()):
            await d.send(uid, "📝 Моя анкета")
            await fill_form(d, uid)
        await d.send(OWNER, "🎄 Мої команди")
        await d.press(OWNER, TEAM)
        await d.press(OWNER, "Жеребкування")
        text = d.last_text(OWNER)
        buttons = []
        for name, p in reversed(session.calls):
            if name in ("SendMessage", "EditMessageText") and p.get("chat_id") == OWNER:
                rows = (p.get("reply_markup") or {}).get("inline_keyboard", []) or []
                buttons = [b["text"] for row in rows for b in row]
                break
        return text, buttons
    finally:
        await core.close()


def test_owner_without_form_is_told_directly(tmp_path):
    text, buttons = asyncio.run(_confirm_text(str(tmp_path / "a.db"), owner_fills=False))
    assert text.startswith(texts.DRAW_OWN_MISSING)
    assert "@user" + str(OWNER) not in text  # не в загальному списку «вони»
    assert "Вони НЕ потраплять" not in text  # інших без анкети немає
    assert "📝 Заповнити мою анкету" in buttons and "🎲 Провести" in buttons


def test_owner_with_form_sees_usual_confirm(tmp_path):
    text, buttons = asyncio.run(_confirm_text(str(tmp_path / "b.db"), owner_fills=True))
    assert text.startswith("Всі анкети на місці")
    assert not any("мою анкету" in b for b in buttons)


def test_help_has_jar_link_only_when_configured():
    plain = texts.with_donate("Довідка", "").as_kwargs()
    assert plain["text"] == "Довідка" and not plain.get("entities")
    linked = texts.with_donate("Довідка", "https://example.com/jar").as_kwargs()
    assert linked["text"].endswith("☕ Підтримати сервер: банка")
    (entity,) = linked["entities"]
    assert entity.type == "text_link" and entity.url == "https://example.com/jar"
    assert linked["text"][entity.offset:entity.offset + entity.length] == "банка"


def test_help_is_sent_without_link_preview(tmp_path, monkeypatch):
    from app.routers import start as start_router

    monkeypatch.setattr(start_router, "DONATE_URL", "https://example.com/jar")

    async def run():
        await core.connect(str(tmp_path / "h.db"))
        session = FakeSession()
        d = Driver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
        runtime.throttling_middleware.set_admins({OWNER}, 999)
        try:
            await d.send(OWNER, "/start")
            await d.send(OWNER, "/help")
            name, params = [c for c in session.calls if c[0] == "SendMessage"][-1]
            assert params["text"].endswith("☕ Підтримати сервер: банка")
            preview = params.get("link_preview_options")
            assert preview is not None and preview["is_disabled"] is True
        finally:
            await core.close()

    asyncio.run(run())
