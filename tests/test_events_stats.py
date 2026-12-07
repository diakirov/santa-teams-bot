"""Журнал дій (middleware) і щоденний знімок статистики."""

import asyncio
import os
import sqlite3
from datetime import date, datetime, timezone

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router  # noqa: E402
from aiogram.types import Update  # noqa: E402

from app.db import core, repo  # noqa: E402
from app.middlewares import events  # noqa: E402
from app.services import stats  # noqa: E402

USER = {"id": 7, "is_bot": False, "first_name": "Т"}
CHAT = {"id": 7, "type": "private"}


def message_update(uid: int, text: str) -> Update:
    return Update.model_validate({
        "update_id": uid,
        "message": {"message_id": uid, "date": 0, "chat": CHAT, "from": USER, "text": text},
    })


def callback_update(uid: int, data: str) -> Update:
    return Update.model_validate({
        "update_id": uid,
        "callback_query": {
            "id": str(uid), "from": USER, "chat_instance": "x", "data": data,
            "message": {"message_id": 1, "date": 0, "chat": CHAT, "from": USER, "text": "-"},
        },
    })


class Blocker(BaseMiddleware):
    """Як анти-флуд: не пускає далі повідомлення з текстом 'spam'."""

    async def __call__(self, handler, event, data):
        if getattr(event, "text", None) == "spam":
            return None
        return await handler(event, data)


def test_describe_strips_ids_and_text():
    assert events.describe(callback_update(1, "t:finish:31").callback_query) == ("callback", "cb:t:finish")
    assert events.describe(callback_update(1, "m:delgo:3:44").callback_query) == ("callback", "cb:m:delgo")
    assert events.describe(callback_update(1, "ar:12").callback_query) == ("callback", "cb:ar")
    assert events.describe(message_update(1, "/start abc@x").message) == ("command", "/start")
    assert events.describe(message_update(1, "📝 Моя анкета").message) == ("menu", "menu:📝 Моя анкета")
    # сміття й посилання з підробленої callback_data / «команди» — не в журнал
    assert events.describe(callback_update(1, "t:evil.example/x:1").callback_query) == ("callback", "cb:t:?")
    assert events.describe(message_update(1, "/t.me/evil").message) == ("command", "/?")
    # текст людини (адреса, телефон) у журнал не потрапляє
    assert events.describe(message_update(1, "Київ, вул. Тестова 1").message) == ("text", "text")


def test_blocked_flood_is_logged_once_per_minute():
    events._buffer.clear()
    events._last_blocked.clear()
    upd = message_update(1, "spam").message
    data = {"event_from_user": upd.from_user}
    for _ in range(50):
        events.record(upd, data, {}, "blocked", 0.0)
    assert len(events._buffer) == 1
    events._buffer.clear()
    events._last_blocked.clear()


def test_middleware_records_outcomes_and_handler_names():
    router = Router()

    @router.message(F.text == "ok")
    async def ok_handler(message):
        return "done"

    @router.message(F.text == "boom")
    async def boom_handler(message):
        raise RuntimeError("bang")

    dp = Dispatcher()
    for observer in (dp.message, dp.callback_query):
        observer.outer_middleware(events.EventsMiddleware())
        observer.outer_middleware(Blocker())
        observer.middleware(events.HandlerMarker())
    dp.include_router(router)
    bot = Bot("42:TEST")

    async def scenario():
        events._buffer.clear()
        await dp.feed_update(bot, message_update(1, "ok"))
        try:
            await dp.feed_update(bot, message_update(2, "boom"))
        except RuntimeError:
            pass
        await dp.feed_update(bot, message_update(3, "spam"))
        await dp.feed_update(bot, callback_update(4, "t:old:5"))  # кнопка без обробника
        await bot.session.close()

    asyncio.run(scenario())
    got = [(r[3], r[5], r[6]) for r in events._buffer]
    assert got == [
        ("text", "ok_handler", "ok"),
        ("text", "boom_handler", "error"),
        ("text", None, "blocked"),
        ("cb:t:old", None, "unhandled"),
    ]
    assert all(r[1] == 7 for r in events._buffer)
    events._buffer.clear()


def test_migration_adds_game_columns_to_old_db(tmp_path):
    path = tmp_path / "old.db"
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE games (id INTEGER PRIMARY KEY AUTOINCREMENT, team_id INTEGER NOT NULL, "
        "status TEXT NOT NULL DEFAULT 'registration', created_at TEXT NOT NULL, "
        "drawn_at TEXT, finished_at TEXT)"
    )
    conn.execute("INSERT INTO games (team_id, created_at) VALUES (1, '2026-11-01T00:00:00Z')")
    conn.commit()
    conn.close()

    async def scenario():
        await core.connect(str(path))
        try:
            g = await repo.get_game(1)
            assert g["extend_days"] == 0 and g["warned_at"] is None and g["auto_finished"] == 0
        finally:
            await core.close()

    asyncio.run(scenario())


def test_snapshot_uses_kyiv_day_and_backfills(tmp_path):
    async def scenario():
        await core.connect(str(tmp_path / "s.db"))
        await events.open_writer(str(tmp_path / "s.db"))
        try:
            conn = core.db()
            # 05.12 22:30 UTC = 06.12 00:30 за Києвом → рахується за 06.12
            for uid, ts in ((1, "2026-12-04T10:00:00Z"), (2, "2026-12-05T22:30:00Z")):
                await conn.execute(
                    "INSERT INTO users (id, first_seen_at, last_seen_at) VALUES (?, ?, ?)",
                    (uid, ts, ts),
                )
            await conn.commit()
            events._buffer.extend([
                ("2026-12-06T08:00:00Z", 1, "menu", "menu:x", None, "h", "ok", 5),
                ("2026-12-06T09:00:00Z", 2, "callback", "cb:t:x", None, None, "unhandled", 1),
                ("2026-12-06T09:00:01Z", 2, "callback", "cb:t:y", None, "h", "error", 1),
            ])
            await events.flush()

            written = await stats.snapshot(datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc))
            assert written == 3  # 04, 05, 06 грудня
            rows = {r["day"]: r for r in await repo.recent_daily_stats()}
            assert rows["2026-12-04"]["new_users"] == 1
            assert rows["2026-12-05"]["new_users"] == 0
            assert rows["2026-12-06"]["new_users"] == 1
            assert rows["2026-12-04"]["active_users"] is None  # журналу ще не було
            assert rows["2026-12-06"]["active_users"] == 2
            assert rows["2026-12-06"]["errors"] == 1
            assert rows["2026-12-06"]["unhandled"] == 1
            assert rows["2026-12-06"]["users_total"] == 2
            # повторний запуск нічого не дублює
            assert await stats.snapshot(datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)) == 0
            text = await stats.dynamics_text()
            assert "06.12 · 1 · 2" in text
        finally:
            await events.close_writer()
            await core.close()

    asyncio.run(scenario())


def test_forget_also_removes_events(tmp_path):
    async def scenario():
        await core.connect(str(tmp_path / "f.db"))
        await events.open_writer(str(tmp_path / "f.db"))
        try:
            events._buffer.extend([
                ("2026-12-06T08:00:00Z", 5, "menu", "menu:x", None, "h", "ok", 5),
                ("2026-12-06T08:00:00Z", 6, "menu", "menu:x", None, "h", "ok", 5),
            ])
            await events.flush()
            counts = await repo.delete_user_data(5)
            assert counts["events"] == 1
            cur = await core.db().execute("SELECT COUNT(*) FROM events")
            assert (await cur.fetchone())[0] == 1
        finally:
            await events.close_writer()
            await core.close()

    asyncio.run(scenario())


def test_day_range_is_kyiv_midnight():
    assert stats.day_range(date(2026, 12, 6)) == ("2026-12-05T22:00:00Z", "2026-12-06T22:00:00Z")
