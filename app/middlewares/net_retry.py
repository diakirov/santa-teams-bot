"""Повтор запиту до Telegram, якщо зʼєднання навіть не встановилося.

Це middleware HTTP-сесії бота (а не диспетчера): через нього проходить
кожен виклик API — відповіді в обробниках, розсилка пар, нагадування.

Чому повторюємо лише ClientConnectorError і нічого більше:
ця помилка виникає на етапі встановлення зʼєднання (TCP/TLS), коли тіло
запиту ще не відправлене — Telegram гарантовано нічого не отримав, тож
повтор не може створити дубль повідомлення. Обрив посеред запиту
(ServerDisconnected, таймаут читання) — інша справа: Telegram міг уже
надіслати повідомлення, а ми просто не дочекались відповіді. Такі
помилки НЕ повторюємо — краще одне загублене повідомлення з алертом
адміну, ніж тихий дубль людині.
"""

import asyncio
import logging

from aiogram import Bot
from aiogram.client.session.middlewares.base import (
    BaseRequestMiddleware,
    NextRequestMiddlewareType,
)
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import GetUpdates, Response, TelegramMethod
from aiogram.methods.base import TelegramType
from aiohttp import ClientConnectorError

log = logging.getLogger(__name__)

# паузи перед 2-ю, 3-ю і 4-ю спробою: разом до ~10 с, далі людина вже
# не зрозуміє, до чого запізніле повідомлення
RETRY_DELAYS = (1.0, 3.0, 6.0)


def _root_cause(err: TelegramNetworkError) -> BaseException | None:
    # aiogram ≥3.34 кладе першопричину в .original (і рве ланцюжок `from None`,
    # бо в URL токен); старші версії — у __cause__
    return getattr(err, "original", None) or err.__cause__


def is_safe_to_retry(err: BaseException) -> bool:
    """True лише коли запит точно не дійшов до Telegram."""
    return isinstance(err, TelegramNetworkError) and isinstance(
        _root_cause(err), ClientConnectorError
    )


class ConnectRetryMiddleware(BaseRequestMiddleware):
    def __init__(self, delays: tuple[float, ...] = RETRY_DELAYS) -> None:
        self.delays = delays

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Response[TelegramType]:
        # long polling має власний backoff у диспетчері — не дублюємо
        if isinstance(method, GetUpdates):
            return await make_request(bot, method)

        name = type(method).__name__
        for attempt, delay in enumerate(self.delays, start=1):
            try:
                result = await make_request(bot, method)
            except TelegramNetworkError as e:
                if not is_safe_to_retry(e):
                    raise
                log.warning(
                    "%s: зʼєднання не встановилось (%s), спроба %d, повтор за %.0f с",
                    name, _root_cause(e), attempt, delay,
                )
                await asyncio.sleep(delay)
                continue
            if attempt > 1:
                log.info("%s: вдалося зі спроби %d", name, attempt)
            return result
        # остання спроба — без перехоплення: помилка піде в загальний обробник
        result = await make_request(bot, method)
        log.info("%s: вдалося зі спроби %d", name, len(self.delays) + 1)
        return result
