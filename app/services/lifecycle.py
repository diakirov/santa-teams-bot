"""Автозавершення ігор: щоб жодна гра не висіла вічно з анкетами учасників.

Правило: гра з жеребкуванням завершується через DRAWN_DAYS після нього,
гра без жеребкування — через OPEN_DAYS після створення. Організатор може
відкласти на EXTEND_DAYS кнопкою «Ще не час».

Інваріант: бот НІКОЛИ не завершує гру без попередження, надісланого щонайменше
за WARN_* днів до того. Тому дата завершення — це max(дедлайн, попередження + WARN).
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

from aiogram import Bot

from app import keyboards as kb
from app import texts
from app.config import ADMIN_ID
from app.db import repo
from app.services import dates, limits

log = logging.getLogger(__name__)

KYIV = ZoneInfo("Europe/Kyiv")

DRAWN_DAYS = 60   # після жеребкування
OPEN_DAYS = 90    # після створення, якщо жеребкування так і не було
EXTEND_DAYS = 30  # кнопка «Ще не час»
WARN_DRAWN = 3    # за скільки днів попереджати
WARN_OPEN = 7

SEND_PAUSE = 0.05  # між повідомленнями — щоб не впертися в ліміти Telegram


def _base(game: Any) -> datetime:
    if game["status"] == "drawn" and game["drawn_at"]:
        return dates.parse(game["drawn_at"]) + timedelta(days=DRAWN_DAYS)
    return dates.parse(game["created_at"]) + timedelta(days=OPEN_DAYS)


def deadline(game: Any) -> datetime:
    """Дедлайн за правилом, з урахуванням відкладень організатора."""
    return _base(game) + timedelta(days=game["extend_days"] or 0)


def warn_days(game: Any) -> int:
    return WARN_DRAWN if game["status"] == "drawn" else WARN_OPEN


def finish_at(game: Any, now: datetime) -> datetime:
    """Коли гра реально завершиться: не раніше ніж через WARN після попередження."""
    warned = dates.parse(game["warned_at"])
    earliest = (warned or now) + timedelta(days=warn_days(game))
    return max(deadline(game), earliest)


def decide(game: Any, now: datetime) -> str | None:
    """'warn' | 'finish' | None — чисте рішення без побічних ефектів."""
    if game["warned_at"] is None:
        if now >= deadline(game) - timedelta(days=warn_days(game)):
            return "warn"
        return None
    if now >= finish_at(game, now):
        return "finish"
    return None


def postpone_extend_days(game: Any, now: datetime) -> int:
    """Нове extend_days: +EXTEND_DAYS від пізнішого з (дедлайн, зараз)."""
    target = max(deadline(game), now) + timedelta(days=EXTEND_DAYS)
    return -(-(target - _base(game)) // timedelta(days=1))  # вгору до цілого дня


def kyiv_date(moment: datetime) -> str:
    return moment.astimezone(KYIV).strftime("%d.%m.%Y")


async def _retention(owner_id: int) -> int:
    return limits.retention_days(await repo.effective_role(owner_id, ADMIN_ID))


async def finish(team: Any, game_id: int, auto: bool = False) -> None:
    """Єдиний шлях завершення — і для кнопки організатора, і для автомата."""
    await repo.finish_game(game_id, auto=auto)
    if team["is_temporary"]:
        await repo.archive_and_purge_temp_team(team["id"], game_id)
        log.info("Одноразову команду %s заархівовано", team["id"])


async def run(bot: Bot, now: datetime | None = None) -> dict[str, int]:
    """Один прохід: попередити тих, кому час, і завершити прострочені."""
    now = now or datetime.now(timezone.utc)
    counts = {"warned": 0, "finished": 0}
    for game in await repo.lifecycle_games():
        action = decide(game, now)
        if action is None:
            continue
        try:
            if action == "warn":
                await _warn(bot, game, now)
                counts["warned"] += 1
            else:
                await _auto_finish(bot, game)
                counts["finished"] += 1
        except Exception:
            log.exception("Автозавершення: помилка на грі %s", game["id"])
        await asyncio.sleep(SEND_PAUSE)
    if counts["warned"] or counts["finished"]:
        log.info("Автозавершення: попереджено %(warned)s, завершено %(finished)s", counts)
    return counts


async def _warn(bot: Bot, game: Any, now: datetime) -> None:
    # спершу позначка: навіть якщо людина заблокувала бота, відлік пішов
    await repo.mark_game_warned(game["id"])
    when = kyiv_date(max(deadline(game), now + timedelta(days=warn_days(game))))
    text = texts.auto_finish_warning(
        game["team_name"], game["status"] == "drawn", when,
        bool(game["is_temporary"]), await _retention(game["owner_id"]),
    )
    try:
        await bot.send_message(
            game["owner_id"], text, reply_markup=kb.auto_finish_kb(game["team_id"])
        )
    except Exception as e:
        log.warning("Автозавершення: не вдалося попередити %s: %s", game["owner_id"], e)


async def _auto_finish(bot: Bot, game: Any) -> None:
    team = {"id": game["team_id"], "is_temporary": game["is_temporary"]}
    await finish(team, game["id"], auto=True)
    log.info("Автозавершення: гру %s команди %s завершено", game["id"], game["team_id"])
    text = texts.auto_finish_done(
        game["team_name"], bool(game["is_temporary"]), await _retention(game["owner_id"])
    )
    try:
        await bot.send_message(game["owner_id"], text)
    except Exception as e:
        log.warning("Автозавершення: не вдалося сповістити %s: %s", game["owner_id"], e)
