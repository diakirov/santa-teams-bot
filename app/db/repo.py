"""Усі запити до БД, згруповані за доменом. Роутери ходять сюди, не в SQL напряму."""

from datetime import datetime, timedelta, timezone
from typing import Any

import aiosqlite

from app.db.core import db, now

Row = aiosqlite.Row


# ------------------------------------------------------------------ users

async def upsert_user(user_id: int, username: str | None) -> None:
    ts = now()
    await db().execute(
        "INSERT INTO users (id, username, first_seen_at, last_seen_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET username=excluded.username, last_seen_at=excluded.last_seen_at",
        (user_id, username, ts, ts),
    )
    await db().commit()


async def get_user(user_id: int) -> Row | None:
    cur = await db().execute("SELECT * FROM users WHERE id=?", (user_id,))
    return await cur.fetchone()


async def find_user_by_username(username: str) -> Row | None:
    cur = await db().execute(
        "SELECT * FROM users WHERE lower(username)=lower(?)", (username.lstrip("@"),)
    )
    return await cur.fetchone()


async def set_role(user_id: int, role: str) -> None:
    await db().execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
    await db().commit()


async def set_ban(
    user_id: int, banned: bool, reason: str | None = None, banned_by: int | None = None
) -> None:
    await db().execute(
        "UPDATE users SET is_banned=?, ban_reason=?, banned_by=?, banned_at=? WHERE id=?",
        (
            1 if banned else 0,
            reason,
            banned_by if banned else None,
            now() if banned else None,
            user_id,
        ),
    )
    await db().commit()


async def is_admin(user_id: int, main_admin_id: int) -> bool:
    """Адмін — це головний (з .env) або користувач із роллю admin у БД."""
    if user_id == main_admin_id:
        return True
    user = await get_user(user_id)
    return bool(user and user["role"] == "admin")


async def effective_role(user_id: int, main_admin_id: int) -> str:
    """Роль з урахуванням головного адміна, чий id живе в .env, а не в БД.

    Все, що залежить від ролі (ліміти, ретенція, тексти), має питати саме це.
    """
    if user_id == main_admin_id:
        return "admin"
    user = await get_user(user_id)
    return user["role"] if user else "user"


async def users_by_role(role: str) -> list[Row]:
    cur = await db().execute(
        "SELECT * FROM users WHERE role=? ORDER BY lower(coalesce(username,'')), id",
        (role,),
    )
    return list(await cur.fetchall())


async def admin_ids(main_admin_id: int) -> list[int]:
    cur = await db().execute("SELECT id FROM users WHERE role='admin'")
    ids = {r["id"] for r in await cur.fetchall()}
    ids.add(main_admin_id)
    return sorted(ids)


async def set_user_limits(
    user_id: int, max_teams: int | None, max_members: int | None
) -> None:
    await db().execute(
        "UPDATE users SET max_teams_override=?, max_members_override=? WHERE id=?",
        (max_teams, max_members, user_id),
    )
    await db().commit()


# ------------------------------------------------------------------ settings

async def get_settings() -> dict[str, str]:
    cur = await db().execute("SELECT key, value FROM settings")
    return {r["key"]: r["value"] for r in await cur.fetchall()}


async def get_limit_defaults() -> dict[str, int]:
    settings = await get_settings()
    return {k: int(v) for k, v in settings.items() if k.startswith("limit.")}


async def set_setting(key: str, value: str) -> None:
    await db().execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    await db().commit()


async def registration_open() -> bool:
    settings = await get_settings()
    return settings.get("registration_open", "1") == "1"


# ------------------------------------------------------------------ teams

async def create_team(
    owner_id: int, name: str, invite_code: str, is_temporary: bool,
    delivery: str = "post",
) -> int:
    cur = await db().execute(
        "INSERT INTO teams (owner_id, name, invite_code, is_temporary, delivery, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (owner_id, name, invite_code, 1 if is_temporary else 0, delivery, now()),
    )
    team_id = cur.lastrowid
    await db().execute(
        "INSERT INTO team_members (team_id, user_id, joined_at) VALUES (?, ?, ?)",
        (team_id, owner_id, now()),
    )
    await db().execute(
        "INSERT INTO games (team_id, created_at) VALUES (?, ?)", (team_id, now())
    )
    cur = await db().execute(
        "SELECT id FROM games WHERE team_id=? AND status='registration'", (team_id,)
    )
    game = await cur.fetchone()
    await db().execute(
        "INSERT INTO game_players (game_id, user_id, joined_at) VALUES (?, ?, ?)",
        (game["id"], owner_id, now()),
    )
    await db().commit()
    return team_id


async def get_team(team_id: int) -> Row | None:
    cur = await db().execute("SELECT * FROM teams WHERE id=?", (team_id,))
    return await cur.fetchone()


async def get_team_by_code(code: str) -> Row | None:
    cur = await db().execute(
        "SELECT * FROM teams WHERE upper(invite_code)=upper(?)", (code.strip(),)
    )
    return await cur.fetchone()


async def set_team_delivery(team_id: int, delivery: str) -> None:
    await db().execute("UPDATE teams SET delivery=? WHERE id=?", (delivery, team_id))
    await db().commit()


async def game_delivery(game_id: int) -> str:
    """Як вручають подарунки в грі: 'post' | 'hand' (режим її команди)."""
    cur = await db().execute(
        "SELECT t.delivery FROM games g JOIN teams t ON t.id=g.team_id WHERE g.id=?",
        (game_id,),
    )
    row = await cur.fetchone()
    return row["delivery"] if row else "post"


async def set_invite_code(team_id: int, code: str) -> None:
    await db().execute("UPDATE teams SET invite_code=? WHERE id=?", (code, team_id))
    await db().commit()


async def owned_teams(owner_id: int, include_archived: bool = False) -> list[Row]:
    sql = "SELECT * FROM teams WHERE owner_id=?"
    if not include_archived:
        sql += " AND is_archived=0"
    cur = await db().execute(sql + " ORDER BY created_at DESC", (owner_id,))
    return list(await cur.fetchall())


async def member_teams(user_id: int) -> list[Row]:
    cur = await db().execute(
        "SELECT t.* FROM teams t JOIN team_members m ON m.team_id=t.id "
        "WHERE m.user_id=? AND m.is_blocked=0 AND t.is_archived=0 AND t.owner_id != ? "
        "ORDER BY t.created_at DESC",
        (user_id, user_id),
    )
    return list(await cur.fetchall())


async def archive_team(team_id: int) -> None:
    await db().execute("UPDATE teams SET is_archived=1 WHERE id=?", (team_id,))
    await db().commit()


async def delete_team(team_id: int) -> None:
    await db().execute("DELETE FROM teams WHERE id=?", (team_id,))
    await db().commit()


# ------------------------------------------------------------------ members

async def get_member(team_id: int, user_id: int) -> Row | None:
    cur = await db().execute(
        "SELECT * FROM team_members WHERE team_id=? AND user_id=?", (team_id, user_id)
    )
    return await cur.fetchone()


async def member_count(team_id: int) -> int:
    cur = await db().execute(
        "SELECT COUNT(*) AS n FROM team_members WHERE team_id=? AND is_blocked=0",
        (team_id,),
    )
    return (await cur.fetchone())["n"]


async def add_member(
    team_id: int, user_id: int, added_by: int | None = None
) -> None:
    """Додає в команду і в активну гру, якщо та ще на етапі реєстрації."""
    await db().execute(
        "INSERT INTO team_members (team_id, user_id, added_by, joined_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(team_id, user_id) DO UPDATE SET is_blocked=0",
        (team_id, user_id, added_by, now()),
    )
    game = await active_game(team_id)
    if game and game["status"] == "registration":
        await db().execute(
            "INSERT OR IGNORE INTO game_players (game_id, user_id, joined_at) VALUES (?, ?, ?)",
            (game["id"], user_id, now()),
        )
    await db().commit()


async def remove_member(team_id: int, user_id: int) -> None:
    """Прибирає з команди і з активної гри (якщо реєстрація ще відкрита)."""
    await db().execute(
        "DELETE FROM team_members WHERE team_id=? AND user_id=?", (team_id, user_id)
    )
    game = await active_game(team_id)
    if game and game["status"] == "registration":
        await db().execute(
            "DELETE FROM game_players WHERE game_id=? AND user_id=?",
            (game["id"], user_id),
        )
        await db().execute(
            "DELETE FROM forms WHERE game_id=? AND user_id=?", (game["id"], user_id)
        )
    await db().commit()


async def block_member(team_id: int, user_id: int) -> None:
    await db().execute(
        "UPDATE team_members SET is_blocked=1 WHERE team_id=? AND user_id=?",
        (team_id, user_id),
    )
    game = await active_game(team_id)
    if game and game["status"] == "registration":
        await db().execute(
            "DELETE FROM game_players WHERE game_id=? AND user_id=?",
            (game["id"], user_id),
        )
        await db().execute(
            "DELETE FROM forms WHERE game_id=? AND user_id=?", (game["id"], user_id)
        )
    await db().commit()


async def team_members_list(team_id: int) -> list[Row]:
    cur = await db().execute(
        "SELECT m.*, u.username, u.id AS user_id FROM team_members m "
        "JOIN users u ON u.id=m.user_id WHERE m.team_id=? ORDER BY m.joined_at",
        (team_id,),
    )
    return list(await cur.fetchall())


# ------------------------------------------------------------------ games

async def active_game(team_id: int) -> Row | None:
    cur = await db().execute(
        "SELECT * FROM games WHERE team_id=? AND status IN ('registration','drawn')",
        (team_id,),
    )
    return await cur.fetchone()


async def get_game(game_id: int) -> Row | None:
    cur = await db().execute("SELECT * FROM games WHERE id=?", (game_id,))
    return await cur.fetchone()


async def create_game(team_id: int) -> int:
    """Нова гра для постійної команди: всі поточні учасники стають гравцями."""
    cur = await db().execute(
        "INSERT INTO games (team_id, created_at) VALUES (?, ?)", (team_id, now())
    )
    game_id = cur.lastrowid
    await db().execute(
        "INSERT INTO game_players (game_id, user_id, joined_at) "
        "SELECT ?, user_id, ? FROM team_members WHERE team_id=? AND is_blocked=0",
        (game_id, now(), team_id),
    )
    await db().commit()
    return game_id


async def last_drawn_at(team_id: int) -> str | None:
    cur = await db().execute(
        "SELECT MAX(drawn_at) AS d FROM games WHERE team_id=?", (team_id,)
    )
    row = await cur.fetchone()
    return row["d"] if row else None


# Анкета повна, якщо вона є і (команда дарує особисто або є телефон і адреса).
# Неповна буває, коли команду перемкнули з «особисто» на «поштою».
_FORM_OK = (
    "(f.user_id IS NOT NULL AND (t.delivery='hand' OR (f.phone<>'' AND f.address<>'')))"
)


async def game_players_list(game_id: int) -> list[Row]:
    """full_name — з анкети (для показу), form_ok — чи анкета повна для гри."""
    cur = await db().execute(
        f"SELECT p.user_id, u.username, f.full_name, {_FORM_OK} AS form_ok "
        "FROM game_players p "
        "JOIN users u ON u.id=p.user_id "
        "JOIN games g ON g.id=p.game_id JOIN teams t ON t.id=g.team_id "
        "LEFT JOIN forms f ON f.game_id=p.game_id AND f.user_id=p.user_id "
        "WHERE p.game_id=? ORDER BY p.joined_at",
        (game_id,),
    )
    return list(await cur.fetchall())


async def remove_player(game_id: int, user_id: int) -> None:
    await db().execute(
        "DELETE FROM game_players WHERE game_id=? AND user_id=?", (game_id, user_id)
    )
    await db().execute(
        "DELETE FROM forms WHERE game_id=? AND user_id=?", (game_id, user_id)
    )
    await db().commit()


# ------------------------------------------------------------------ forms

async def get_form(game_id: int, user_id: int) -> Row | None:
    cur = await db().execute(
        "SELECT * FROM forms WHERE game_id=? AND user_id=?", (game_id, user_id)
    )
    return await cur.fetchone()


async def latest_form(user_id: int) -> Row | None:
    cur = await db().execute(
        "SELECT * FROM forms WHERE user_id=? ORDER BY updated_at DESC LIMIT 1",
        (user_id,),
    )
    return await cur.fetchone()


async def upsert_form(game_id: int, user_id: int, data: dict[str, Any]) -> None:
    ts = now()
    await db().execute(
        "INSERT INTO forms (game_id, user_id, full_name, phone, address, allergies, wishes, "
        "show_username, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(game_id, user_id) DO UPDATE SET full_name=excluded.full_name, "
        "phone=excluded.phone, address=excluded.address, allergies=excluded.allergies, "
        "wishes=excluded.wishes, show_username=excluded.show_username, "
        "updated_at=excluded.updated_at",
        (
            game_id, user_id, data["full_name"], data["phone"], data["address"],
            data["allergies"], data["wishes"], data.get("show_username"), ts, ts,
        ),
    )
    await db().commit()


async def users_without_form(game_id: int) -> list[Row]:
    """Без анкети або з неповною (бракує телефону/адреси в команді «поштою»).
    has_form: 0 — анкети немає зовсім, 1 — є, але неповна."""
    cur = await db().execute(
        "SELECT p.user_id, u.username, f.full_name, f.user_id IS NOT NULL AS has_form "
        "FROM game_players p JOIN users u ON u.id=p.user_id "
        "JOIN games g ON g.id=p.game_id JOIN teams t ON t.id=g.team_id "
        "LEFT JOIN forms f ON f.game_id=p.game_id AND f.user_id=p.user_id "
        f"WHERE p.game_id=? AND NOT {_FORM_OK}",
        (game_id,),
    )
    return list(await cur.fetchall())


async def users_missing_delivery(game_id: int) -> list[int]:
    """Хто заповнив анкету, але без телефону чи адреси (для перемикання на «поштою»)."""
    cur = await db().execute(
        "SELECT f.user_id FROM forms f JOIN game_players p "
        "ON p.game_id=f.game_id AND p.user_id=f.user_id "
        "WHERE f.game_id=? AND (f.phone='' OR f.address='')",
        (game_id,),
    )
    return [row["user_id"] for row in await cur.fetchall()]


async def open_games_of_user(user_id: int) -> list[Row]:
    """Ігри з відкритою реєстрацією, де користувач — гравець (для анкети)."""
    cur = await db().execute(
        "SELECT g.id AS game_id, t.id AS team_id, t.name AS team_name "
        "FROM game_players p JOIN games g ON g.id=p.game_id JOIN teams t ON t.id=g.team_id "
        "WHERE p.user_id=? AND g.status='registration' ORDER BY g.created_at DESC",
        (user_id,),
    )
    return list(await cur.fetchall())


async def drawn_player_games_of_user(user_id: int) -> list[Row]:
    cur = await db().execute(
        "SELECT g.id AS game_id, t.name AS team_name "
        "FROM game_players p JOIN games g ON g.id=p.game_id JOIN teams t ON t.id=g.team_id "
        "WHERE p.user_id=? AND g.status='drawn'",
        (user_id,),
    )
    return list(await cur.fetchall())


# ------------------------------------------------------------------ pairs / draw

async def commit_draw(game_id: int, pairs: list[tuple[int, int]]) -> None:
    """Одна транзакція: пари + статус drawn. Якщо впадемо після — доставка відновлювана."""
    await db().execute("BEGIN")
    try:
        await db().executemany(
            "INSERT INTO pairs (game_id, giver_id, receiver_id) VALUES (?, ?, ?)",
            [(game_id, g, r) for g, r in pairs],
        )
        await db().execute(
            "UPDATE games SET status='drawn', drawn_at=?, warned_at=NULL, extend_days=0 "
            "WHERE id=?", (now(), game_id)
        )
        await db().commit()
    except Exception:
        await db().rollback()
        raise


async def pairs_of_game(game_id: int) -> list[Row]:
    cur = await db().execute(
        "SELECT * FROM pairs WHERE game_id=? ORDER BY giver_id", (game_id,)
    )
    return list(await cur.fetchall())


async def undelivered_pairs(game_id: int) -> list[Row]:
    cur = await db().execute(
        "SELECT * FROM pairs WHERE game_id=? AND delivered_at IS NULL", (game_id,)
    )
    return list(await cur.fetchall())


async def mark_delivered(game_id: int, giver_id: int) -> None:
    await db().execute(
        "UPDATE pairs SET delivered_at=?, delivery_error=NULL WHERE game_id=? AND giver_id=?",
        (now(), game_id, giver_id),
    )
    await db().commit()


async def mark_delivery_error(game_id: int, giver_id: int, error: str) -> None:
    await db().execute(
        "UPDATE pairs SET delivery_error=? WHERE game_id=? AND giver_id=?",
        (error[:200], game_id, giver_id),
    )
    await db().commit()


async def reset_draw(game_id: int) -> None:
    await db().execute("BEGIN")
    try:
        await db().execute("DELETE FROM pairs WHERE game_id=?", (game_id,))
        await db().execute(
            "UPDATE games SET status='registration', drawn_at=NULL, warned_at=NULL, "
            "extend_days=0 WHERE id=?",
            (game_id,),
        )
        await db().commit()
    except Exception:
        await db().rollback()
        raise


async def drawn_games_of_user(user_id: int) -> list[Row]:
    """Для /myreceiver: усі drawn-ігри, де користувач дарує."""
    cur = await db().execute(
        "SELECT g.id AS game_id, t.name AS team_name, t.delivery, p.receiver_id "
        "FROM pairs p JOIN games g ON g.id=p.game_id JOIN teams t ON t.id=g.team_id "
        "WHERE p.giver_id=? AND g.status='drawn'",
        (user_id,),
    )
    return list(await cur.fetchall())


# ------------------------------------------------------------------ finish / archive / retention

async def finish_game(game_id: int, auto: bool = False) -> None:
    await db().execute(
        "UPDATE games SET status='finished', finished_at=?, auto_finished=? WHERE id=?",
        (now(), 1 if auto else 0, game_id),
    )
    await db().commit()


# ------------------------------------------------------------------ автозавершення

async def lifecycle_games() -> list[Row]:
    """Усі активні ігри з даними команди — для щоденного автозавершення."""
    cur = await db().execute(
        "SELECT g.*, t.owner_id, t.name AS team_name, t.is_temporary "
        "FROM games g JOIN teams t ON t.id=g.team_id "
        "WHERE g.status IN ('registration','drawn') ORDER BY g.id"
    )
    return list(await cur.fetchall())


async def mark_game_warned(game_id: int) -> None:
    await db().execute("UPDATE games SET warned_at=? WHERE id=?", (now(), game_id))
    await db().commit()


async def set_game_extension(game_id: int, extend_days: int) -> None:
    """Організатор відклав завершення: нове відкладення = нове попередження згодом."""
    await db().execute(
        "UPDATE games SET extend_days=?, warned_at=NULL WHERE id=?", (extend_days, game_id)
    )
    await db().commit()


async def purge_old_forms(days: int = 365) -> int:
    """Анкети ігор, завершених понад `days` тому. Обіцянка з довідки:
    «не пізніше ніж за рік від дати гри». Анкети активних ігор не чіпаємо."""
    cur = await db().execute(
        "DELETE FROM forms WHERE game_id IN (SELECT id FROM games "
        "WHERE status IN ('finished','cancelled') AND finished_at<?)",
        (_threshold(days),),
    )
    await db().commit()
    return cur.rowcount


async def archive_and_purge_temp_team(team_id: int, game_id: int) -> None:
    """Одноразова команда: анкети → архів (ретенція), самі анкети видаляються."""
    team = await get_team(team_id)
    await db().execute("BEGIN")
    try:
        await db().execute(
            "INSERT INTO forms_archive (team_id, team_name, game_id, owner_id, user_id, "
            "full_name, phone, address, allergies, wishes, archived_at) "
            "SELECT ?, ?, f.game_id, ?, f.user_id, f.full_name, "
            # команда дарувала особисто — старі телефон і адресу в архів не несемо
            "CASE WHEN ?='hand' THEN '' ELSE f.phone END, "
            "CASE WHEN ?='hand' THEN '' ELSE f.address END, "
            "f.allergies, f.wishes, ? "
            "FROM forms f WHERE f.game_id=?",
            (team_id, team["name"], team["owner_id"], team["delivery"], team["delivery"],
             now(), game_id),
        )
        await db().execute("DELETE FROM forms WHERE game_id=?", (game_id,))
        await db().execute("UPDATE teams SET is_archived=1 WHERE id=?", (team_id,))
        await db().commit()
    except Exception:
        await db().rollback()
        raise


def _threshold(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


async def archive_games(owner_id: int | None, days: int) -> list[Row]:
    """Заархівовані ігри, доступні цьому власнику (owner_id=None → всі, для адміна)."""
    sql = (
        "SELECT game_id, team_name, owner_id, MIN(archived_at) AS archived_at, "
        "COUNT(*) AS n FROM forms_archive WHERE archived_at>=?"
    )
    params: list = [_threshold(days)]
    if owner_id is not None:
        sql += " AND owner_id=?"
        params.append(owner_id)
    sql += " GROUP BY game_id, team_name, owner_id ORDER BY archived_at DESC LIMIT 20"
    cur = await db().execute(sql, params)
    return list(await cur.fetchall())


async def archive_forms(game_id: int, owner_id: int | None, days: int) -> list[Row]:
    sql = "SELECT * FROM forms_archive WHERE game_id=? AND archived_at>=?"
    params: list = [game_id, _threshold(days)]
    if owner_id is not None:
        sql += " AND owner_id=?"
        params.append(owner_id)
    cur = await db().execute(sql + " ORDER BY full_name", params)
    return list(await cur.fetchall())


async def purge_archive(days: int = 365) -> int:
    threshold = (datetime.now(timezone.utc) - timedelta(days=days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    cur = await db().execute(
        "DELETE FROM forms_archive WHERE archived_at<?", (threshold,)
    )
    await db().commit()
    return cur.rowcount


# ------------------------------------------------------------------ reports / roles

async def create_report(
    reporter_id: int,
    reported_user_id: int,
    team_id: int | None,
    reason: str,
    report_type: str = "user",
    author_msg_id: int | None = None,
) -> int:
    cur = await db().execute(
        "INSERT INTO reports (reporter_id, reported_user_id, team_id, type, reason, "
        "author_msg_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (reporter_id, reported_user_id, team_id, report_type, reason, author_msg_id, now()),
    )
    await db().commit()
    return cur.lastrowid


async def set_report_author_msg(report_id: int, msg_id: int) -> None:
    await db().execute(
        "UPDATE reports SET author_msg_id=? WHERE id=?", (msg_id, report_id)
    )
    await db().commit()


async def set_report_admin_msg(report_id: int, admin_id: int, msg_id: int) -> None:
    """Останній адмін у діалозі — саме йому полетить відповідь автора."""
    await db().execute(
        "UPDATE reports SET last_admin_id=?, admin_msg_id=? WHERE id=?",
        (admin_id, msg_id, report_id),
    )
    await db().commit()


async def reports_list(bucket: str, kind: str | None = None, limit: int = 10) -> list[Row]:
    """bucket: 'open' — нові, 'work' — в роботі, 'done' — закриті (архів).

    kind: None — всі, 'user' — скарги на людей, 'feedback' — bug + idea.
    """
    where = {
        "open": "r.status='open'",
        "work": "r.status='in_progress'",
        "done": "r.status IN ('banned','dismissed','closed')",
    }[bucket]
    if kind == "user":
        where += " AND r.type='user'"
    elif kind == "feedback":
        where += " AND r.type IN ('bug','idea')"
    # архів — свіжі згори; черга — старіші першими, щоб ніхто не висів вічно
    order = "r.resolved_at DESC" if bucket == "done" else "r.created_at"
    cur = await db().execute(
        "SELECT r.*, u.username AS reported_username, ru.username AS reporter_username "
        "FROM reports r "
        "JOIN users u ON u.id=r.reported_user_id "
        "JOIN users ru ON ru.id=r.reporter_id "
        f"WHERE {where} ORDER BY {order} LIMIT ?",
        (limit,),
    )
    return list(await cur.fetchall())


async def take_report(report_id: int, admin_id: int) -> bool:
    """Атомарно взяти в роботу. False — вже взято чи закрито."""
    cur = await db().execute(
        "UPDATE reports SET status='in_progress', taken_by=?, taken_at=? "
        "WHERE id=? AND status='open'",
        (admin_id, now(), report_id),
    )
    await db().commit()
    return cur.rowcount == 1


async def get_report(report_id: int) -> Row | None:
    cur = await db().execute(
        "SELECT r.*, u.username AS reported_username, ru.username AS reporter_username "
        "FROM reports r "
        "JOIN users u ON u.id=r.reported_user_id "
        "JOIN users ru ON ru.id=r.reporter_id "
        "WHERE r.id=?",
        (report_id,),
    )
    return await cur.fetchone()


async def resolve_report(report_id: int, status: str) -> bool:
    """Атомарно: True лише для того адміна, який закрив скаргу першим."""
    cur = await db().execute(
        "UPDATE reports SET status=?, resolved_at=? "
        "WHERE id=? AND status IN ('open','in_progress')",
        (status, now(), report_id),
    )
    await db().commit()
    return cur.rowcount == 1


async def create_role_request(user_id: int) -> bool:
    """False, якщо заявка вже висить."""
    cur = await db().execute(
        "SELECT 1 FROM role_requests WHERE user_id=? AND status='pending'", (user_id,)
    )
    if await cur.fetchone():
        return False
    await db().execute(
        "INSERT INTO role_requests (user_id, created_at) VALUES (?, ?)",
        (user_id, now()),
    )
    await db().commit()
    return True


async def pending_role_requests() -> list[Row]:
    cur = await db().execute(
        "SELECT r.*, u.username FROM role_requests r JOIN users u ON u.id=r.user_id "
        "WHERE r.status='pending' ORDER BY r.created_at"
    )
    return list(await cur.fetchall())


async def decide_role_request(request_id: int, approved: bool) -> Row | None:
    """Атомарно: заявку вирішує лише перший адмін, решта отримують None."""
    cur = await db().execute(
        "UPDATE role_requests SET status=?, decided_at=? WHERE id=? AND status='pending'",
        ("approved" if approved else "declined", now(), request_id),
    )
    if cur.rowcount != 1:
        await db().commit()
        return None
    cur = await db().execute("SELECT * FROM role_requests WHERE id=?", (request_id,))
    req = await cur.fetchone()
    if approved:
        await db().execute(
            "UPDATE users SET role='kerivnyk' WHERE id=? AND role='user'",
            (req["user_id"],),
        )
    await db().commit()
    return req


async def delete_user_data(user_id: int) -> dict[str, int]:
    """Точкове видалення персональних даних на запит людини (право на забуття).

    Стирає анкети в усіх іграх і архівні копії. Пари лишаються (там лише id,
    без ПІБ/телефонів). Повертає кількість видаленого для квитанції.
    """
    cur = await db().execute("DELETE FROM forms WHERE user_id=?", (user_id,))
    forms_deleted = cur.rowcount
    cur = await db().execute("DELETE FROM forms_archive WHERE user_id=?", (user_id,))
    archive_deleted = cur.rowcount
    cur = await db().execute("DELETE FROM events WHERE user_id=?", (user_id,))
    events_deleted = cur.rowcount
    await db().execute("DELETE FROM broadcast_recipients WHERE user_id=?", (user_id,))
    await db().commit()
    return {"forms": forms_deleted, "archive": archive_deleted, "events": events_deleted}


# ------------------------------------------------------------------ stats

async def stats() -> dict[str, int]:
    result = {}
    for key, sql in {
        "users": "SELECT COUNT(*) AS n FROM users",
        "teams": "SELECT COUNT(*) AS n FROM teams WHERE is_archived=0",
        "active_games": "SELECT COUNT(*) AS n FROM games WHERE status IN ('registration','drawn')",
        "finished_games": "SELECT COUNT(*) AS n FROM games WHERE status='finished'",
        "forms": "SELECT COUNT(*) AS n FROM forms",
        "open_reports": "SELECT COUNT(*) AS n FROM reports WHERE status IN ('open','in_progress')",
        "pending_roles": "SELECT COUNT(*) AS n FROM role_requests WHERE status='pending'",
        "undelivered": "SELECT COUNT(*) AS n FROM pairs p JOIN games g ON g.id=p.game_id "
                       "WHERE p.delivered_at IS NULL AND g.status='drawn'",
        "banned": "SELECT COUNT(*) AS n FROM users WHERE is_banned=1",
    }.items():
        cur = await db().execute(sql)
        result[key] = (await cur.fetchone())["n"]
    return result


# ------------------------------------------------------------------ журнал дій і знімки

async def insert_events(conn: aiosqlite.Connection, rows: list[tuple]) -> None:
    """Окреме з'єднання журналу (middlewares/events.py), не основне.
    rows: (ts, user_id, kind, name, state, handler, outcome, ms)."""
    await conn.executemany(
        "INSERT INTO events (ts, user_id, kind, name, state, handler, outcome, ms) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        rows,
    )
    await conn.commit()


async def compute_day_stats(start: str, end: str, with_events: bool) -> dict[str, Any]:
    """Лічильники за проміжок [start, end) у UTC-мітках БД."""
    def one(sql: str, *params) -> Any:
        return sql, params

    queries = {
        "new_users": one("SELECT COUNT(*) FROM users WHERE first_seen_at>=? AND first_seen_at<?", start, end),
        "teams_created": one("SELECT COUNT(*) FROM teams WHERE created_at>=? AND created_at<?", start, end),
        "forms_created": one("SELECT COUNT(*) FROM forms WHERE created_at>=? AND created_at<?", start, end),
        "draws": one("SELECT COUNT(*) FROM games WHERE drawn_at>=? AND drawn_at<?", start, end),
        "games_finished": one("SELECT COUNT(*) FROM games WHERE finished_at>=? AND finished_at<?", start, end),
        "games_auto_finished": one(
            "SELECT COUNT(*) FROM games WHERE auto_finished=1 AND finished_at>=? AND finished_at<?", start, end),
        "role_requests": one("SELECT COUNT(*) FROM role_requests WHERE created_at>=? AND created_at<?", start, end),
        "reports": one("SELECT COUNT(*) FROM reports WHERE created_at>=? AND created_at<?", start, end),
        "users_total": one("SELECT COUNT(*) FROM users WHERE first_seen_at<?", end),
        "teams_total": one("SELECT COUNT(*) FROM teams WHERE created_at<?", end),
    }
    if with_events:
        queries.update({
            "active_users": one(
                "SELECT COUNT(DISTINCT user_id) FROM events WHERE ts>=? AND ts<?", start, end),
            "actions": one("SELECT COUNT(*) FROM events WHERE ts>=? AND ts<?", start, end),
            "errors": one(
                "SELECT COUNT(*) FROM events WHERE outcome='error' AND ts>=? AND ts<?", start, end),
            "unhandled": one(
                "SELECT COUNT(*) FROM events WHERE outcome='unhandled' AND ts>=? AND ts<?", start, end),
            "blocked_bot": one(
                "SELECT COUNT(*) FROM events WHERE name='blocked' AND ts>=? AND ts<?", start, end),
        })
    result: dict[str, Any] = {}
    for key, (sql, params) in queries.items():
        cur = await db().execute(sql, params)
        result[key] = (await cur.fetchone())[0]
    return result


async def first_event_ts() -> str | None:
    cur = await db().execute("SELECT MIN(ts) FROM events")
    row = await cur.fetchone()
    return row[0] if row else None


async def first_user_ts() -> str | None:
    cur = await db().execute("SELECT MIN(first_seen_at) FROM users")
    row = await cur.fetchone()
    return row[0] if row else None


async def daily_stats_days() -> set[str]:
    cur = await db().execute("SELECT day FROM daily_stats")
    return {r[0] for r in await cur.fetchall()}


async def save_daily_stats(day: str, values: dict[str, Any]) -> None:
    columns = ["day", *values.keys(), "created_at"]
    await db().execute(
        f"INSERT OR REPLACE INTO daily_stats ({', '.join(columns)}) "
        f"VALUES ({', '.join('?' * len(columns))})",
        (day, *values.values(), now()),
    )
    await db().commit()


async def recent_daily_stats(limit: int = 14) -> list[Row]:
    cur = await db().execute(
        "SELECT * FROM daily_stats ORDER BY day DESC LIMIT ?", (limit,)
    )
    return list(await cur.fetchall())


async def top_actions(since: str, limit: int = 10) -> list[Row]:
    cur = await db().execute(
        "SELECT name, COUNT(*) AS n, SUM(outcome='error') AS errors, "
        "SUM(outcome='unhandled') AS unhandled FROM events WHERE ts>=? "
        "GROUP BY name ORDER BY n DESC LIMIT ?",
        (since, limit),
    )
    return list(await cur.fetchall())


async def problem_actions(since: str, limit: int = 10) -> list[Row]:
    cur = await db().execute(
        "SELECT name, COUNT(*) AS n, SUM(outcome='error') AS errors, "
        "SUM(outcome='unhandled') AS unhandled FROM events WHERE ts>=? "
        "GROUP BY name HAVING errors + unhandled > 0 "
        "ORDER BY errors + unhandled DESC LIMIT ?",
        (since, limit),
    )
    return list(await cur.fetchall())


# ------------------------------------------------------------------ розсилки (services/broadcast.py)

async def broadcast_audience_count() -> int:
    """Скільки людей отримало б розсилку зараз: усі, крім забанених."""
    cur = await db().execute("SELECT COUNT(*) AS n FROM users WHERE is_banned=0")
    return (await cur.fetchone())["n"]


async def create_broadcast(
    text: str, entities: str | None, start_at: str, created_by: int
) -> int:
    cur = await db().execute(
        "INSERT INTO broadcasts (text, entities, start_at, created_by, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (text, entities, start_at, created_by, now()),
    )
    await db().commit()
    return cur.lastrowid


async def get_broadcast(broadcast_id: int) -> Row | None:
    cur = await db().execute("SELECT * FROM broadcasts WHERE id=?", (broadcast_id,))
    return await cur.fetchone()


async def recent_broadcasts(limit: int = 5) -> list[Row]:
    """Активні (заплановані, що йдуть) спершу, далі найсвіжіші завершені."""
    cur = await db().execute(
        "SELECT * FROM broadcasts ORDER BY status IN ('scheduled','running') DESC, id DESC "
        "LIMIT ?",
        (limit,),
    )
    return list(await cur.fetchall())


async def next_due_broadcast(now_iso: str) -> Row | None:
    """Розсилка, яку пора слати: та, що вже йде (рестарт посеред), або запланована
    з настаючим часом старту — найраніша."""
    cur = await db().execute(
        "SELECT * FROM broadcasts WHERE status='running' "
        "OR (status='scheduled' AND start_at<=?) "
        "ORDER BY status='running' DESC, start_at, id LIMIT 1",
        (now_iso,),
    )
    return await cur.fetchone()


async def start_broadcast(broadcast_id: int) -> bool:
    """scheduled → running із фіксацією списку отримувачів. False — розсилку скасували.

    Спершу список, потім статус: з'єднання спільне, і чужий commit() між двома
    запитами може зафіксувати лише перший. Список без статусу безпечний —
    наступний виклик повторить обидва (INSERT OR IGNORE), а статус без списку
    дав би «завершену» розсилку нікому.
    """
    await db().execute(
        "INSERT OR IGNORE INTO broadcast_recipients (broadcast_id, user_id) "
        "SELECT ?, id FROM users WHERE is_banned=0 "
        "AND EXISTS (SELECT 1 FROM broadcasts WHERE id=? AND status='scheduled')",
        (broadcast_id, broadcast_id),
    )
    cur = await db().execute(
        "UPDATE broadcasts SET status='running', started_at=? WHERE id=? AND status='scheduled'",
        (now(), broadcast_id),
    )
    await db().commit()
    return cur.rowcount > 0


async def broadcast_pending(broadcast_id: int, limit: int = 50) -> list[int]:
    cur = await db().execute(
        "SELECT user_id FROM broadcast_recipients WHERE broadcast_id=? AND status='pending' "
        "ORDER BY user_id LIMIT ?",
        (broadcast_id, limit),
    )
    return [r["user_id"] for r in await cur.fetchall()]


async def mark_broadcast_recipient(
    broadcast_id: int, user_id: int, status: str, error: str | None = None
) -> None:
    await db().execute(
        "UPDATE broadcast_recipients SET status=?, error=?, done_at=? "
        "WHERE broadcast_id=? AND user_id=?",
        (status, error, now(), broadcast_id, user_id),
    )
    await db().commit()


async def broadcast_counts(broadcast_id: int) -> dict[str, int]:
    """{'pending', 'sent', 'failed', 'blocked', 'total'} — нулі, якщо ще не стартувала."""
    cur = await db().execute(
        "SELECT status, COUNT(*) AS n FROM broadcast_recipients WHERE broadcast_id=? "
        "GROUP BY status",
        (broadcast_id,),
    )
    counts = {"pending": 0, "sent": 0, "failed": 0, "blocked": 0}
    for r in await cur.fetchall():
        counts[r["status"]] = r["n"]
    counts["total"] = sum(counts.values())
    return counts


async def finish_broadcast(broadcast_id: int) -> bool:
    cur = await db().execute(
        "UPDATE broadcasts SET status='done', finished_at=? WHERE id=? AND status='running'",
        (now(), broadcast_id),
    )
    await db().commit()
    return cur.rowcount > 0


async def cancel_broadcast(broadcast_id: int, actor_id: int) -> str | None:
    """Скасовує заплановану або зупиняє ту, що йде. Повертає попередній статус
    або None, якщо скасовувати вже нічого (завершена / скасована)."""
    row = await get_broadcast(broadcast_id)
    if row is None or row["status"] not in ("scheduled", "running"):
        return None
    cur = await db().execute(
        "UPDATE broadcasts SET status='cancelled', finished_at=?, cancelled_by=? "
        "WHERE id=? AND status=?",
        (now(), actor_id, broadcast_id, row["status"]),
    )
    await db().commit()
    return row["status"] if cur.rowcount else None
