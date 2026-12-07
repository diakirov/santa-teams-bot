"""Наскрізний «живий» прогін бота без мережі.

Справжній Dispatcher з усіма роутерами й middleware, справжня SQLite, а
Telegram підмінено сесією-заглушкою: кожен виклик API записується, відповіді
вигадуються правдоподібні. Тест «натискає» кнопки за їхнім текстом в останньому
повідомленні бота — як людина, а не підставляючи callback_data руками.
"""

import itertools
from typing import Any

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import TelegramMethod
from aiogram.types import Message, Update, User

BOT_ID = 1


def fresh_dispatcher():
    """Роутери бота — модульні синглтони; у тестах збираємо диспетчер кілька
    разів у одному процесі, тож спершу відчіплюємо їх від попереднього."""
    from app import runtime
    from app.main import build_dispatcher
    from app.routers import routers

    for router in routers:
        router._parent_router = None
    # кеш «вже записали людину в БД» живе в процесі, а БД у кожного тесту своя
    runtime.access_middleware._last_upsert.clear()
    runtime.access_middleware._ban_cache.clear()
    return build_dispatcher()


class FakeSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict]] = []
        self._ids = itertools.count(1000)

    async def make_request(self, bot: Bot, method: TelegramMethod, timeout: int | None = None) -> Any:
        name = type(method).__name__
        params = method.model_dump(exclude_none=True)
        self.calls.append((name, params))
        if name == "GetMe":
            return User(id=BOT_ID, is_bot=True, first_name="Santa", username="test_santa_bot")
        if name in ("SendMessage", "EditMessageText"):
            chat_id = params.get("chat_id")
            markup = params.get("reply_markup")
            if not (isinstance(markup, dict) and "inline_keyboard" in markup):
                markup = None  # звичайну клавіатуру Telegram у Message не повертає
            return Message.model_validate({
                "message_id": params.get("message_id") or next(self._ids),
                "date": 0,
                "chat": {"id": chat_id, "type": "private"},
                "from": {"id": BOT_ID, "is_bot": True, "first_name": "Santa"},
                "text": params.get("text", ""),
                "reply_markup": markup,
            })
        return True

    async def close(self) -> None:
        pass

    async def stream_content(self, *args, **kwargs):  # pragma: no cover
        raise NotImplementedError


class Driver:
    def __init__(self, dp, bot: Bot, session: FakeSession) -> None:
        self.dp, self.bot, self.session = dp, bot, session
        self._uid = itertools.count(1)
        self._msg = itertools.count(1)
        self.transcript: list[str] = []
        self._mark = 0
        self._mark_before = 0

    @staticmethod
    def _user(uid: int, username: str | None = None) -> dict:
        return {"id": uid, "is_bot": False, "first_name": f"U{uid}",
                "username": username or f"user{uid}"}

    async def _feed(self, update: dict, who: int, what: str) -> None:
        before = len(self.session.calls)
        self.transcript.append(f">>> {who}: {what}")
        await self.dp.feed_update(self.bot, Update.model_validate(update))
        for name, params in self.session.calls[before:]:
            if name in ("SendMessage", "EditMessageText"):
                markup = params.get("reply_markup") or {}
                buttons = [b.get("text") for row in markup.get("inline_keyboard", []) for b in row]
                to = params.get("chat_id")
                self.transcript.append(f"<<< {name} → {to}: {params.get('text', '')!r} {buttons or ''}")
            elif name == "AnswerCallbackQuery" and params.get("text"):
                self.transcript.append(f"<<< alert: {params['text']!r}")

    async def send(self, uid: int, text: str) -> None:
        await self._feed({
            "update_id": next(self._uid),
            "message": {"message_id": next(self._msg), "date": 0,
                        "chat": {"id": uid, "type": "private"},
                        "from": self._user(uid), "text": text},
        }, uid, text)

    def last_text(self, uid: int) -> str:
        for name, p in reversed(self.session.calls):
            if name in ("SendMessage", "EditMessageText") and p.get("chat_id") == uid:
                return p.get("text", "")
        return ""

    def texts_to(self, uid: int) -> list[str]:
        return [p.get("text", "") for n, p in self.session.calls
                if n in ("SendMessage", "EditMessageText") and p.get("chat_id") == uid]

    async def press_raw(self, uid: int, data: str) -> None:
        """Підроблене натискання: довільна callback_data, як може слати клієнт."""
        self._mark_before = len(self.session.calls)
        await self._feed({
            "update_id": next(self._uid),
            "callback_query": {
                "id": str(next(self._uid)), "from": self._user(uid), "chat_instance": "x",
                "data": data,
                "message": {"message_id": 1, "date": 0, "chat": {"id": uid, "type": "private"},
                            "from": {"id": BOT_ID, "is_bot": True, "first_name": "S"}, "text": "-"},
            },
        }, uid, f"[raw {data}]")
        self._mark = len(self.session.calls)

    async def press(self, uid: int, label: str, only_new: bool = False) -> None:
        """Натиснути кнопку з таким текстом в останньому повідомленні, де вона є.
        only_new — шукати лише серед відповідей після останнього press_raw."""
        calls = self.session.calls[self._mark_before:] if only_new else self.session.calls
        for name, p in reversed(calls):
            if name not in ("SendMessage", "EditMessageText") or p.get("chat_id") != uid:
                continue
            for row in (p.get("reply_markup") or {}).get("inline_keyboard", []) or []:
                for b in row:
                    if label in b.get("text", "") and b.get("callback_data"):
                        msg_id = p.get("message_id") or 1
                        await self._feed({
                            "update_id": next(self._uid),
                            "callback_query": {
                                "id": str(next(self._uid)), "from": self._user(uid),
                                "chat_instance": "x", "data": b["callback_data"],
                                "message": {"message_id": msg_id, "date": 0,
                                            "chat": {"id": uid, "type": "private"},
                                            "from": {"id": BOT_ID, "is_bot": True, "first_name": "S"},
                                            "text": p.get("text", "")},
                            },
                        }, uid, f"[{b['text']}]")
                        return
        raise AssertionError(f"Кнопку «{label}» у повідомленнях для {uid} не знайдено")
