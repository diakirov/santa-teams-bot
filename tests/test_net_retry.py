"""Повтор запиту лише коли зʼєднання не встановилось — без ризику дублів."""

import asyncio
from unittest.mock import MagicMock, patch

import pytest
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetUpdates, SendMessage
from aiohttp import ClientConnectorError, ServerDisconnectedError

from app.middlewares import net_retry
from app.middlewares.net_retry import ConnectRetryMiddleware, is_safe_to_retry

METHOD = SendMessage(chat_id=1, text="привіт")


def net_error(cause: BaseException) -> TelegramNetworkError:
    """Як aiogram загортає помилку aiohttp — обидва варіанти версій."""
    err = TelegramNetworkError(method=METHOD, message=f"{type(cause).__name__}: x")
    err.original = cause  # aiogram ≥3.34
    err.__cause__ = cause  # aiogram <3.34
    return err


def connect_reset() -> ClientConnectorError:
    return ClientConnectorError(MagicMock(), ConnectionResetError(104, "Connection reset by peer"))


class FakeRequest:
    """make_request, що віддає заготовлені результати/помилки по черзі."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.calls = 0

    async def __call__(self, bot, method):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def run(mw, request, method=METHOD):
    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)

    with patch.object(net_retry.asyncio, "sleep", fake_sleep):
        result = asyncio.run(mw(request, MagicMock(), method))
    return result, sleeps


def test_connect_reset_is_retried_until_success():
    request = FakeRequest(net_error(connect_reset()), net_error(connect_reset()), "ok")
    result, sleeps = run(ConnectRetryMiddleware(), request)
    assert result == "ok"
    assert request.calls == 3
    assert sleeps == [1.0, 3.0]


def test_gives_up_after_all_attempts_and_reraises():
    errors = [net_error(connect_reset()) for _ in range(4)]
    request = FakeRequest(*errors)
    with pytest.raises(TelegramNetworkError):
        run(ConnectRetryMiddleware(), request)
    assert request.calls == 4  # 1 + 3 повтори


@pytest.mark.parametrize("cause", [
    ServerDisconnectedError(),  # обрив після відправки — Telegram міг уже надіслати
    TimeoutError(),             # не дочекались відповіді — те саме
])
def test_mid_request_failures_are_not_retried(cause):
    request = FakeRequest(net_error(cause))
    with pytest.raises(TelegramNetworkError):
        run(ConnectRetryMiddleware(), request)
    assert request.calls == 1


def test_get_updates_untouched():
    request = FakeRequest(net_error(connect_reset()))
    with pytest.raises(TelegramNetworkError):
        run(ConnectRetryMiddleware(), request, method=GetUpdates())
    assert request.calls == 1


def test_success_first_try_no_sleep():
    request = FakeRequest("ok")
    result, sleeps = run(ConnectRetryMiddleware(), request)
    assert result == "ok" and sleeps == [] and request.calls == 1


def test_is_safe_to_retry_reads_cause_in_both_aiogram_styles():
    old_style = TelegramNetworkError(method=METHOD, message="x")
    old_style.__cause__ = connect_reset()
    new_style = TelegramNetworkError(method=METHOD, message="x")
    new_style.original = connect_reset()
    assert is_safe_to_retry(old_style) and is_safe_to_retry(new_style)
    assert not is_safe_to_retry(TelegramNetworkError(method=METHOD, message="x"))


def test_real_aiogram_session_connect_failure_is_retried():
    """Без моків: справжня сесія aiogram стукає в закритий локальний порт."""
    import socket

    from aiogram import Bot
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.client.telegram import TelegramAPIServer

    with socket.socket() as s:  # вільний порт, на якому ніхто не слухає
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]

    async def scenario():
        session = AiohttpSession(api=TelegramAPIServer.from_base(f"http://127.0.0.1:{port}"))
        session.middleware(ConnectRetryMiddleware(delays=(0.0, 0.0)))
        bot = Bot(token="123:ABC", session=session)
        calls = 0
        real = session.make_request

        async def counting(*a, **kw):
            nonlocal calls
            calls += 1
            return await real(*a, **kw)

        session.make_request = counting
        try:
            with pytest.raises(TelegramNetworkError) as info:
                await bot.send_message(1, "x")
        finally:
            await session.close()
        return calls, info.value

    calls, err = asyncio.run(scenario())
    assert is_safe_to_retry(err)
    assert calls == 3  # 1 + 2 повтори
