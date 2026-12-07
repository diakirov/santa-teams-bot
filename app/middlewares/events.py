"""Журнал дій: один рядок на кожне натискання/команду/повідомлення.

Два шари:
- EventsMiddleware (outer, найперший) — бачить усе, навіть те, що відсік
  анти-флуд чи бан, міряє час і результат;
- HandlerMarker (inner) — спрацьовує лише коли знайшовся обробник, і
  записує його назву.

Тексти повідомлень НЕ пишуться: лише «text» / «media:photo» і крок анкети.
Запис буферизований (пачка раз на кілька секунд) і йде через ОКРЕМЕ
з'єднання з БД: так коміт журналу ніколи не зачепить чужу незавершену
транзакцію на основному з'єднанні (WAL дозволяє двох читачів/писачів по черзі).
"""

import asyncio
import logging
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.dispatcher.event.bases import UNHANDLED, SkipHandler
from aiogram.types import CallbackQuery, ChatMemberUpdated, Message, TelegramObject

from app import keyboards as kb
import aiosqlite

from app.db import repo
from app.db.core import now

log = logging.getLogger(__name__)

FLUSH_EVERY = 5.0      # секунд
BUFFER_LIMIT = 20_000  # запобіжник: якщо БД недоступна, не з'їсти пам'ять

_buffer: list[tuple] = []
_lock = asyncio.Lock()
_conn: aiosqlite.Connection | None = None


async def open_writer(db_path: str) -> None:
    global _conn
    _conn = await aiosqlite.connect(db_path)
    await _conn.execute("PRAGMA busy_timeout=5000")


async def close_writer() -> None:
    global _conn
    await flush()
    if _conn is not None:
        await _conn.close()
        _conn = None


# Назви з журналу показуються адміну в «📈 Динаміка». Клієнт може надіслати
# будь-яку callback_data чи «/команду», тож пропускаємо лише безпечну форму
# (без посилань і довгого сміття), решту зводимо до «?».
_TOKEN_RE = re.compile(r"[a-z0-9_]{1,32}")


def _safe(token: str) -> str:
    return token if _TOKEN_RE.fullmatch(token) else "?"


def describe(event: TelegramObject) -> tuple[str, str]:
    """(kind, name) без персональних даних."""
    if isinstance(event, CallbackQuery):
        parts = (event.data or "").split(":")
        name = _safe(parts[0])
        # prefix:act:id… → prefix:act; prefix:id → prefix
        if len(parts) > 1 and not parts[1].lstrip("-").isdigit():
            name += ":" + _safe(parts[1])
        return "callback", "cb:" + name
    if isinstance(event, Message):
        text = event.text or ""
        if text.startswith("/"):
            command = text.split()[0].split("@")[0].lower()
            return "command", "/" + _safe(command[1:])
        if text in kb.MENU_BUTTONS:
            return "menu", "menu:" + text
        if text:
            return "text", "text"
        return "media", "media:" + str(event.content_type)
    if isinstance(event, ChatMemberUpdated):
        status = event.new_chat_member.status
        if event.chat.type != "private":
            return "chat_member", f"group:{status}"
        return "chat_member", "blocked" if status == "kicked" else "unblocked"
    return "other", type(event).__name__


class EventsMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        mark: dict[str, Any] = {}
        data["event_mark"] = mark
        started = time.monotonic()
        outcome = "ok"
        try:
            result = await handler(event, data)
            if isinstance(event, ChatMemberUpdated):
                outcome = "ok"  # службове: обробника й не треба, лише факт
            elif result is UNHANDLED:
                outcome = "unhandled"
            elif "handler" not in mark:
                outcome = "blocked"  # анти-флуд, бан, не приватний чат
            return result
        except Exception:
            outcome = "error"
            raise
        finally:
            try:
                record(event, data, mark, outcome, started)
            except Exception:
                log.exception("Журнал дій: не вдалося сформувати запис")


class HandlerMarker(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        mark = data.get("event_mark")
        handler_obj = data.get("handler")
        try:
            return await handler(event, data)
        except SkipHandler:
            raise
        finally:
            if mark is not None and handler_obj is not None:
                mark["handler"] = getattr(handler_obj.callback, "__name__", "?")


BLOCKED_EVERY = 60.0  # «відсічене» (флуд, бан) пишемо не частіше разу на хвилину на людину
_last_blocked: dict[int, float] = {}


def record(event, data, mark, outcome: str, started: float) -> None:
    user = data.get("event_from_user")
    if outcome == "blocked" and user is not None:
        # інакше флудер, якого вже відсік анти-флуд, роздуває журнал без терміну
        moment = time.monotonic()
        if moment - _last_blocked.get(user.id, -BLOCKED_EVERY) < BLOCKED_EVERY:
            return
        _last_blocked[user.id] = moment
        if len(_last_blocked) > 20_000:
            _last_blocked.clear()
    kind, name = describe(event)
    state = data.get("raw_state")
    _buffer.append((
        now(), user.id if user else None, kind, name, state,
        mark.get("handler"), outcome, int((time.monotonic() - started) * 1000),
    ))
    if len(_buffer) > BUFFER_LIMIT:
        del _buffer[: len(_buffer) - BUFFER_LIMIT]


async def flush() -> int:
    """Записати буфер у БД. Без відкритого з'єднання — нічого (тести, старт)."""
    async with _lock:
        if not _buffer or _conn is None:
            return 0
        rows = _buffer[:]
        await repo.insert_events(_conn, rows)
        del _buffer[: len(rows)]
        return len(rows)


async def flush_task() -> None:
    while True:
        await asyncio.sleep(FLUSH_EVERY)
        try:
            await flush()
        except Exception:
            log.exception("Журнал дій: помилка запису")


def pending() -> int:
    return len(_buffer)
