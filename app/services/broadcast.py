"""Розсилка оголошення всім користувачам бота з відкладеним стартом.

Стан живе в БД (`broadcasts`, `broadcast_recipients`), тож запланована розсилка
переживає рестарт, а та, що йшла, продовжується з першого ненадісланого:
кожен отримувач позначається одразу після спроби. Єдине вікно для дубля —
падіння процесу між успішною відправкою й записом позначки (мілісекунди).

Темп — до ~20 повідомлень/с (ліміт Telegram на бота ~30/с), 429 поважаємо:
чекаємо retry_after і повторюємо тій самій людині.
"""

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import MessageEntity

from app import texts
from app.config import ADMIN_ID
from app.db import core, repo
from app.services import dates

log = logging.getLogger(__name__)

KYIV = ZoneInfo("Europe/Kyiv")

SEND_PAUSE = 0.05     # ~20 повідомлень/с
BATCH = 50            # скільки отримувачів брати з БД за раз; між пачками — перевірка «чи не зупинили»
POLL_SECONDS = 30     # як часто перевіряти, чи не настав час запланованої
MAX_RETRY_AFTER = 5   # скільки разів поспіль поважати 429 для однієї людини

_wake = asyncio.Event()

Sleep = Callable[[float], Awaitable[Any]]


# ------------------------------------------------------------------ чисті помічники

_WHEN_RE = re.compile(
    r"^\s*(\d{1,2})\.(\d{1,2})(?:\.(\d{4}|\d{2}))?\s+(\d{1,2})[:.](\d{2})\s*$"
)


def parse_kyiv_time(text: str, now: datetime) -> datetime | None:
    """«17.12 10:00» / «17.12.2026 10:00» за Києвом → UTC. None — не розібрали.

    Без року: цей рік, а якщо такий день уже минув — наступний. Чи момент
    у майбутньому, перевіряє той, хто викликає.
    """
    m = _WHEN_RE.match(text or "")
    if not m:
        return None
    day, month, year, hour, minute = m.groups()
    today = now.astimezone(KYIV)
    try:
        if year:
            y = int(year) + (2000 if len(year) == 2 else 0)
            local = datetime(y, int(month), int(day), int(hour), int(minute), tzinfo=KYIV)
        else:
            local = datetime(today.year, int(month), int(day), int(hour), int(minute), tzinfo=KYIV)
            if local.date() < today.date():
                local = local.replace(year=today.year + 1)
    except ValueError:
        return None
    return local.astimezone(timezone.utc)


def kyiv_label(iso: str | None) -> str:
    """UTC-мітка з БД → «17.12.2026 10:00» за Києвом."""
    moment = dates.parse(iso)
    return moment.astimezone(KYIV).strftime("%d.%m.%Y %H:%M") if moment else "—"


def encode_entities(entities: list[MessageEntity] | None) -> str | None:
    if not entities:
        return None
    return json.dumps([e.model_dump(exclude_none=True) for e in entities], ensure_ascii=False)


def decode_entities(raw: str | None) -> list[MessageEntity] | None:
    if not raw:
        return None
    return [MessageEntity.model_validate(e) for e in json.loads(raw)]


# ------------------------------------------------------------------ відправка

def wake() -> None:
    """Розбудити фонову задачу — для «надіслати зараз», щоб не чекати POLL_SECONDS."""
    _wake.set()


async def send_one(
    bot: Bot, user_id: int, text: str, entities: list[MessageEntity] | None,
    sleep: Sleep = asyncio.sleep,
) -> tuple[str, str | None]:
    """Одна людина → ('sent' | 'blocked' | 'failed', помилка). Ніколи не кидає."""
    for _ in range(MAX_RETRY_AFTER):
        try:
            await bot.send_message(user_id, text, entities=entities)
            return "sent", None
        except TelegramRetryAfter as e:
            log.warning("Розсилка: 429, чекаю %s с", e.retry_after)
            await sleep(e.retry_after + 1)
        except TelegramForbiddenError as e:
            return "blocked", str(e)[:300]
        except Exception as e:
            return "failed", f"{type(e).__name__}: {e}"[:300]
    return "failed", "TelegramRetryAfter: забагато повторів"


async def run_broadcast(bot: Bot, broadcast: Any, sleep: Sleep = asyncio.sleep) -> bool:
    """Шле одну розсилку до кінця. True — завершена, False — її скасували/зупинили."""
    bid = broadcast["id"]
    if broadcast["status"] == "scheduled":
        if not await repo.start_broadcast(bid):
            return False
        log.info("Розсилка #%s стартувала", bid)
    else:
        log.info("Розсилка #%s: продовжую після рестарту", bid)
    entities = decode_entities(broadcast["entities"])
    while True:
        current = await repo.get_broadcast(bid)
        if current is None or current["status"] != "running":
            log.info("Розсилку #%s зупинено", bid)
            return False
        batch = await repo.broadcast_pending(bid, BATCH)
        if not batch:
            break
        for user_id in batch:
            status, error = await send_one(bot, user_id, broadcast["text"], entities, sleep)
            await repo.mark_broadcast_recipient(bid, user_id, status, error)
            await sleep(SEND_PAUSE)
    if not await repo.finish_broadcast(bid):
        return False
    counts = await repo.broadcast_counts(bid)
    log.info("Розсилка #%s завершена: %s", bid, counts)
    await _report(bot, await repo.get_broadcast(bid), counts)
    return True


async def _report(bot: Bot, broadcast: Any, counts: dict[str, int]) -> None:
    text = texts.broadcast_finished(broadcast["id"], counts)
    for admin_id in {ADMIN_ID, broadcast["created_by"]}:
        try:
            await bot.send_message(admin_id, text)
        except Exception as e:
            log.warning("Розсилка: не вдалося надіслати підсумок %s: %s", admin_id, e)


async def run_due(bot: Bot, now: datetime | None = None, sleep: Sleep = asyncio.sleep) -> int:
    """Відпрацювати все, чому настав час (і те, що йшло до рестарту). Скільки оброблено."""
    handled = 0
    while True:
        moment = now or datetime.now(timezone.utc)
        due = await repo.next_due_broadcast(moment.strftime(dates.FORMAT))
        if due is None:
            return handled
        await run_broadcast(bot, due, sleep)
        handled += 1


async def broadcast_task(bot: Bot, db_path: str) -> None:
    """Фонова задача: раз на POLL_SECONDS (або одразу після wake()) — run_due.
    Пише власним з'єднанням: на спільному її записи потрапляли б усередину чужих
    явних транзакцій (жеребкування, скидання, архів) і ламали їм BEGIN."""
    conn = await core.use_task_connection(db_path)
    try:
        await _loop(bot)
    finally:
        await conn.close()


async def _loop(bot: Bot) -> None:
    while True:
        try:
            await run_due(bot)
        except Exception:
            log.exception("Помилка розсилки")
        try:
            await asyncio.wait_for(_wake.wait(), POLL_SECONDS)
        except asyncio.TimeoutError:
            pass
        _wake.clear()
