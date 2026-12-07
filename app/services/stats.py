"""Щоденний знімок лічильників (таблиця daily_stats) і текст «📈 Динаміка».

Знімок рахується за київську добу. Дні, яких бракує (перший запуск, простій),
добудовуються заднім числом з дат у таблицях; активність і помилки — лише за
дні, коли вже був журнал дій (до того NULL).
"""

import logging
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.db import repo
from app.db.core import now as now_iso
from app.services import dates

log = logging.getLogger(__name__)

KYIV = ZoneInfo("Europe/Kyiv")
BACKFILL_MAX_DAYS = 400


def day_range(day: date) -> tuple[str, str]:
    """Київська доба → [start, end) у форматі міток БД (UTC)."""
    start = datetime.combine(day, time(0), KYIV).astimezone(timezone.utc)
    end = datetime.combine(day + timedelta(days=1), time(0), KYIV).astimezone(timezone.utc)
    return start.strftime(dates.FORMAT), end.strftime(dates.FORMAT)


async def snapshot(now: datetime | None = None) -> int:
    """Записати всі повні київські доби, яких ще немає в daily_stats. → скільки."""
    now = now or datetime.now(timezone.utc)
    yesterday = now.astimezone(KYIV).date() - timedelta(days=1)
    first_user = dates.parse(await repo.first_user_ts())
    if first_user is None:
        return 0
    first_day = max(
        first_user.astimezone(KYIV).date(), yesterday - timedelta(days=BACKFILL_MAX_DAYS)
    )
    first_event = await repo.first_event_ts()
    have = await repo.daily_stats_days()
    written = 0
    day = first_day
    while day <= yesterday:
        key = day.isoformat()
        if key not in have:
            start, end = day_range(day)
            with_events = first_event is not None and first_event < end
            values = await repo.compute_day_stats(start, end, with_events)
            await repo.save_daily_stats(key, values)
            written += 1
        day += timedelta(days=1)
    if written:
        log.info("Знімок статистики: записано днів %s", written)
    return written


def _n(value) -> str:
    return "—" if value is None else str(value)


async def dynamics_text(days: int = 14) -> str:
    rows = await repo.recent_daily_stats(days)
    if not rows:
        return "📈 Динаміка\n\nЩе немає жодного знімка — перший зʼявиться вночі."
    lines = [
        "📈 Динаміка (київська доба)",
        "",
        "день · нові · активні · команд · анкет · жереб. · заверш. · помилок",
    ]
    for r in rows:
        finished = _n(r["games_finished"])
        if r["games_auto_finished"]:
            finished += f" ({r['games_auto_finished']} авто)"
        lines.append(
            f"{r['day'][8:10]}.{r['day'][5:7]} · {r['new_users']} · {_n(r['active_users'])} · "
            f"{r['teams_created']} · {r['forms_created']} · {r['draws']} · "
            f"{finished} · {_n(r['errors'])}"
        )
    last = rows[0]
    lines += ["", f"Усього людей: {last['users_total']}, команд: {last['teams_total']}"]

    since = (datetime.now(timezone.utc) - timedelta(days=7)).strftime(dates.FORMAT)
    top = await repo.top_actions(since)
    if top:
        lines += ["", "Найчастіші дії за 7 днів:"]
        lines += [f"{r['n']} · {r['name']}" for r in top]
    problems = await repo.problem_actions(since)
    if problems:
        lines += ["", "Проблемні за 7 днів (помилка / ніхто не обробив):"]
        lines += [f"{r['errors']} / {r['unhandled']} з {r['n']} · {r['name']}" for r in problems]
    lines += ["", f"Станом на {now_iso()} UTC"]
    return "\n".join(lines)
