"""Автозавершення ігор: правила дедлайнів і повний прохід на справжній SQLite."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from app.db import core, repo  # noqa: E402
from app.services import dates, lifecycle  # noqa: E402

NOW = datetime(2026, 12, 7, 9, 0, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime(dates.FORMAT)


def game(status="drawn", created_days_ago=70, drawn_days_ago=None, extend=0, warned_days_ago=None):
    return {
        "status": status,
        "created_at": iso(NOW - timedelta(days=created_days_ago)),
        "drawn_at": iso(NOW - timedelta(days=drawn_days_ago)) if drawn_days_ago is not None else None,
        "extend_days": extend,
        "warned_at": iso(NOW - timedelta(days=warned_days_ago)) if warned_days_ago is not None else None,
    }


# ------------------------------------------------------------------ чисті правила

def test_fresh_drawn_game_is_left_alone():
    assert lifecycle.decide(game(drawn_days_ago=10), NOW) is None


def test_drawn_game_warned_three_days_before_deadline():
    assert lifecycle.decide(game(drawn_days_ago=56), NOW) is None
    assert lifecycle.decide(game(drawn_days_ago=57), NOW) == "warn"


def test_never_finishes_without_warning_even_if_long_overdue():
    g = game(drawn_days_ago=200)
    assert lifecycle.decide(g, NOW) == "warn"


def test_finishes_only_after_warning_window():
    assert lifecycle.decide(game(drawn_days_ago=61, warned_days_ago=2), NOW) is None
    assert lifecycle.decide(game(drawn_days_ago=61, warned_days_ago=3), NOW) == "finish"


def test_overdue_game_warned_today_waits_full_window():
    g = game(drawn_days_ago=200, warned_days_ago=0)
    assert lifecycle.decide(g, NOW) is None
    assert lifecycle.finish_at(g, NOW) == dates.parse(g["warned_at"]) + timedelta(days=3)


def test_open_game_rules_use_creation_date_and_week_warning():
    assert lifecycle.decide(game("registration", created_days_ago=82), NOW) is None
    assert lifecycle.decide(game("registration", created_days_ago=83), NOW) == "warn"
    assert lifecycle.decide(game("registration", created_days_ago=91, warned_days_ago=7), NOW) == "finish"


def test_postpone_moves_deadline_by_thirty_days():
    g = game(drawn_days_ago=58, warned_days_ago=0)
    old = lifecycle.deadline(g)
    g["extend_days"] = lifecycle.postpone_extend_days(g, NOW)
    assert lifecycle.deadline(g) - old >= timedelta(days=30)
    assert lifecycle.deadline(g) - old < timedelta(days=31)


def test_postpone_of_overdue_game_counts_from_now():
    g = game(drawn_days_ago=200, warned_days_ago=1)
    g["extend_days"] = lifecycle.postpone_extend_days(g, NOW)
    assert lifecycle.deadline(g) >= NOW + timedelta(days=30)
    g["warned_at"] = None
    assert lifecycle.decide(g, NOW) is None


# ------------------------------------------------------------------ повний прохід на БД

async def _seed(db_path) -> dict[str, int]:
    await core.connect(str(db_path))
    conn = core.db()
    for uid in (1, 2):
        await conn.execute(
            "INSERT INTO users (id, first_seen_at, last_seen_at) VALUES (?, ?, ?)",
            (uid, iso(NOW), iso(NOW)),
        )
    ids = {}
    for name, temp, status, created, drawn in (
        ("temp_overdue", 1, "drawn", 100, 70),
        ("perm_fresh", 0, "drawn", 30, 5),
        ("perm_open_old", 0, "registration", 95, None),
    ):
        cur = await conn.execute(
            "INSERT INTO teams (owner_id, name, invite_code, is_temporary, created_at) "
            "VALUES (1, ?, ?, ?, ?)", (name, name, temp, iso(NOW - timedelta(days=created))),
        )
        team_id = cur.lastrowid
        cur = await conn.execute(
            "INSERT INTO games (team_id, status, created_at, drawn_at) VALUES (?, ?, ?, ?)",
            (team_id, status, iso(NOW - timedelta(days=created)),
             iso(NOW - timedelta(days=drawn)) if drawn else None),
        )
        ids[name] = cur.lastrowid
        await conn.execute(
            "INSERT INTO forms (game_id, user_id, full_name, phone, address, allergies, wishes, "
            "created_at, updated_at) VALUES (?, 2, 'Тест', '+380', 'Київ', '-', '-', ?, ?)",
            (ids[name], iso(NOW), iso(NOW)),
        )
    await conn.commit()
    return ids


def test_full_pass_warns_then_finishes(tmp_path):
    # repo пише warned_at/finished_at справжнім годинником — підміняємо його
    # симульованим, інакше тест залежить від того, який сьогодні день
    clock = [NOW]

    async def run_at(bot, when):
        clock[0] = when
        return await lifecycle.run(bot, when)

    async def scenario():
        ids = await _seed(tmp_path / "t.db")
        bot = AsyncMock()
        try:
            first = await run_at(bot, NOW)
            assert first == {"warned": 2, "finished": 0}  # свіжа гра не чіпається
            assert bot.send_message.await_count == 2

            # через 3 дні: гра з жеребкуванням завершується, відкрита ще чекає (7 днів)
            later = await run_at(bot, NOW + timedelta(days=3, minutes=1))
            assert later == {"warned": 0, "finished": 1}
            g = await repo.get_game(ids["temp_overdue"])
            assert g["status"] == "finished" and g["auto_finished"] == 1
            assert await repo.get_form(ids["temp_overdue"], 2) is None  # одноразова → архів
            cur = await core.db().execute("SELECT COUNT(*) FROM forms_archive")
            assert (await cur.fetchone())[0] == 1

            final = await run_at(bot, NOW + timedelta(days=7, minutes=1))
            assert final == {"warned": 0, "finished": 1}
            g = await repo.get_game(ids["perm_open_old"])
            assert g["status"] == "finished"
            # постійна команда: анкета лишається (для «взяти минулу») до річної чистки
            assert await repo.get_form(ids["perm_open_old"], 2) is not None
            assert (await repo.get_game(ids["perm_fresh"]))["status"] == "drawn"
        finally:
            await core.close()

    with patch.object(repo, "now", lambda: iso(clock[0])):
        asyncio.run(scenario())


def test_year_purge_removes_only_old_finished_forms(tmp_path):
    async def scenario():
        ids = await _seed(tmp_path / "t.db")
        try:
            conn = core.db()
            await conn.execute(
                "UPDATE games SET status='finished', finished_at=? WHERE id=?",
                (iso(datetime.now(timezone.utc) - timedelta(days=366)), ids["perm_open_old"]),
            )
            await conn.execute(
                "UPDATE games SET status='finished', finished_at=? WHERE id=?",
                (iso(datetime.now(timezone.utc) - timedelta(days=100)), ids["perm_fresh"]),
            )
            await conn.commit()
            assert await repo.purge_old_forms(365) == 1
            assert await repo.get_form(ids["perm_open_old"], 2) is None
            assert await repo.get_form(ids["perm_fresh"], 2) is not None
            assert await repo.get_form(ids["temp_overdue"], 2) is not None  # активна гра
        finally:
            await core.close()

    asyncio.run(scenario())


def test_draw_and_reset_clear_previous_warning(tmp_path):
    async def scenario():
        ids = await _seed(tmp_path / "t.db")
        try:
            gid = ids["perm_open_old"]
            await repo.mark_game_warned(gid)
            await repo.set_game_extension(gid, 10)
            await repo.mark_game_warned(gid)
            await repo.commit_draw(gid, [(1, 2), (2, 1)])
            g = await repo.get_game(gid)
            assert g["warned_at"] is None and g["extend_days"] == 0
        finally:
            await core.close()

    asyncio.run(scenario())
