"""Розсилка пише власним з'єднанням: жеребкування й завершення ігор, що йдуть
паралельно (явні транзакції на спільному з'єднанні), не ламаються."""

import asyncio
import os

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from app.db import core, repo  # noqa: E402
from app.services import broadcast as service  # noqa: E402
from app.services import lifecycle  # noqa: E402


class SlowBot:
    async def send_message(self, chat_id, text, entities=None, **kw):
        await asyncio.sleep(0)  # мережевий виклик: віддає керування циклу


async def _seed_users(n: int) -> None:
    for uid in range(1, n + 1):
        await core.db().execute(
            "INSERT INTO users (id, first_seen_at, last_seen_at) "
            "VALUES (?, '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')", (uid,))
    await core.db().commit()


async def _broadcast_in_own_connection(db_path: str) -> None:
    """Як broadcast_task у бою: окрема задача зі своїм з'єднанням."""
    conn = await core.use_task_connection(db_path)
    try:
        await service.run_due(SlowBot(), sleep=lambda s: asyncio.sleep(0))
    finally:
        await conn.close()


def test_draws_survive_running_broadcast(tmp_path):
    path = str(tmp_path / "db.sqlite")

    async def run():
        await core.connect(path)
        try:
            await _seed_users(400)
            games = []
            for i in range(30):
                team = await repo.create_team(1, f"T{i}", f"CODE{i}", False)
                games.append((await repo.active_game(team))["id"])
            await repo.create_broadcast("Привіт", None, "2026-01-01T00:00:00Z", 1)
            errors = []

            async def owners_draw():
                for gid in games:
                    try:
                        await repo.commit_draw(gid, [(1, 2), (2, 1)])
                    except Exception as e:  # noqa: BLE001
                        errors.append(f"{type(e).__name__}: {e}")
                    await asyncio.sleep(0)

            await asyncio.gather(_broadcast_in_own_connection(path), owners_draw())
            assert errors == []
            counts = await repo.broadcast_counts(1)
            assert counts.get("sent") == 400
        finally:
            await core.close()

    asyncio.run(run())


def test_temp_team_finish_survives_running_broadcast(tmp_path):
    path = str(tmp_path / "db.sqlite")

    async def run():
        await core.connect(path)
        try:
            await _seed_users(400)
            teams = []
            for i in range(30):
                tid = await repo.create_team(1, f"T{i}", f"CODE{i}", True, "post")
                gid = (await repo.active_game(tid))["id"]
                await repo.upsert_form(gid, 1, {
                    "full_name": "A", "phone": "380501112233", "address": "K",
                    "allergies": "-", "wishes": "-",
                })
                teams.append((tid, gid))
            await repo.create_broadcast("Привіт", None, "2026-01-01T00:00:00Z", 1)

            async def owners_finish():
                for tid, gid in teams:
                    await lifecycle.finish(await repo.get_team(tid), gid)
                    await asyncio.sleep(0)

            await asyncio.gather(_broadcast_in_own_connection(path), owners_finish())
            for tid, _ in teams:
                assert (await repo.get_team(tid))["is_archived"]
        finally:
            await core.close()

    asyncio.run(run())
