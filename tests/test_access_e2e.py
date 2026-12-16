"""Доступи: чужа людина й рядовий учасник «підробляють» кожну кнопку бота.

Telegram дозволяє клієнту надіслати будь-яку callback_data, тож кнопку не
обов'язково бачити, щоб її «натиснути». Перевіряємо для кожної дії:
- стан БД не змінився (ігри, пари, склад, ролі, бани, налаштування, анкети);
- нападнику не прийшли чужі ПІБ / телефони / адреси;
- адміну не полетіло нічого від імені нападника.
"""

import asyncio
import os

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from aiogram import Bot  # noqa: E402

from app import runtime  # noqa: E402
from app.db import core  # noqa: E402
from app.services.validators import format_phone, normalize_phone  # noqa: E402
from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher  # noqa: E402
from tests.e2e_scenario import BOB, CAT, FORM, OWNER, fill_form  # noqa: E402

EVE = 500  # стороння людина, ні в чому не бере участі
ADMIN = 999

TEAM_ACTS = [
    "card", "mcard", "invite", "members", "more", "noform", "remind", "add", "draw",
    "drawcheck", "drawgo", "pairs", "pairs2", "pairs3", "redeliver", "reset", "resetgo",
    "finish", "finishgo", "postpone", "newgame", "newgamego", "del", "block", "skip",
    "report", "leavegame", "leaveteam",
]
ADMIN_ACTS = [
    "stats", "dynamics", "reports", "roles", "people", "person", "limits", "toggle_reg",
    "reg_set", "reg_back", "ban_ask", "unban_ask", "unban_yes", "forget_ask", "forget_yes",
    "role_yes", "role_no", "rep_take", "rep_reply", "rep_profile", "rep_back", "rep_ban",
    "rep_dismiss", "rep_ban_yes", "rep_close_yes", "mk_kerivnyk", "rm_kerivnyk",
    "mk_admin", "rm_admin",
]
ADMIN_COMMANDS = [
    "/admin", "/health", "/ban @user300 причина достатньо довга", "/unban @user300",
    "/forget @user300", "/setrole @user500 admin", "/set_default limit.user.max_teams 99",
    "/set_limit @user500 99 99", "/set_team_limit 1 999",
]

# телефон у повідомленнях показується як «380 50 222 33 44» — шукаємо в обох видах
SECRETS = {
    uid: (f[0], normalize_phone(f[1])[1], format_phone(normalize_phone(f[1])[1]), f[2])
    for uid, f in FORM.items()
}


async def db_state() -> tuple:
    q = {
        "games": "SELECT id, status, drawn_at, finished_at, extend_days FROM games ORDER BY id",
        "pairs": "SELECT * FROM pairs ORDER BY game_id, giver_id",
        "members": "SELECT team_id, user_id, is_blocked FROM team_members ORDER BY 1, 2",
        "teams": "SELECT id, owner_id, is_archived, member_limit_override FROM teams ORDER BY id",
        "users": "SELECT id, role, is_banned, max_teams_override FROM users ORDER BY id",
        "settings": "SELECT * FROM settings ORDER BY key",
        "forms": "SELECT game_id, user_id FROM forms ORDER BY 1, 2",
        "archive": "SELECT COUNT(*) FROM forms_archive",
        "reports": "SELECT id, status FROM reports ORDER BY id",
        "roles": "SELECT id, status FROM role_requests ORDER BY id",
    }
    out = []
    for sql in q.values():
        cur = await core.db().execute(sql)
        out.append(tuple(tuple(r) for r in await cur.fetchall()))
    return tuple(out)


async def setup(d: Driver) -> None:
    await d.send(OWNER, "/start")
    await d.send(OWNER, "➕ Створити команду")
    await d.send(OWNER, "Відділ тестування")
    await d.press(OWNER, "Постійна команда")
    await d.press(OWNER, "Поштою")
    code = d.last_text(OWNER).split("start=")[1].split()[0]
    for uid in (BOB, CAT):
        await d.send(uid, f"/start {code}")
    for uid in (OWNER, BOB, CAT):
        await d.send(uid, "📝 Моя анкета")
        await fill_form(d, uid)
    await d.send(OWNER, "🎄 Мої команди")
    await d.press(OWNER, "Відділ тестування")
    await d.press(OWNER, "Жеребкування")
    await d.press(OWNER, "Провести")
    # скарга від CAT і заявка на роль від CAT — щоб було що «чіпати»
    await core.db().execute(
        "INSERT INTO reports (reporter_id, reported_user_id, type, reason, created_at) "
        "VALUES (?, ?, 'bug', 'щось не так', '2026-12-01T00:00:00Z')", (CAT, CAT))
    await core.db().execute(
        "INSERT INTO role_requests (user_id, created_at) VALUES (?, '2026-12-01T00:00:00Z')", (CAT,))
    await core.db().commit()
    await d.send(EVE, "/start")


def leaked_to(d: Driver, uid: int, since: int, allowed: set[int]) -> list[str]:
    leaks = []
    for name, p in d.session.calls[since:]:
        if name not in ("SendMessage", "EditMessageText", "AnswerCallbackQuery"):
            continue
        if p.get("chat_id", uid) != uid and name != "AnswerCallbackQuery":
            continue
        text = p.get("text") or ""
        for owner_id, secrets in SECRETS.items():
            if owner_id in allowed:
                continue
            if any(s in text for s in secrets):
                leaks.append(f"дані {owner_id} у «{text[:60]}»")
    return leaks


async def attack(d: Driver, attacker: int, allowed: set[int]) -> list[str]:
    problems = []

    async def check(what: str, coro) -> None:
        before_state, since = await db_state(), len(d.session.calls)
        await coro
        if await db_state() != before_state:
            problems.append(f"{attacker} {what}: змінився стан БД")
        problems.extend(f"{attacker} {what}: {x}" for x in leaked_to(d, attacker, since, allowed))
        for name, p in d.session.calls[since:]:
            if name == "SendMessage" and p.get("chat_id") == ADMIN:
                problems.append(f"{attacker} {what}: адміну пішло «{p.get('text', '')[:60]}»")

    for act in TEAM_ACTS:
        await check(f"t:{act}", d.press_raw(attacker, f"t:{act}:1"))
        # якщо кнопка показала підтвердження — тиснемо й його
        for label in ("Так", "Провести", "Завершити", "скинути", "Склад актуальний",
                      "Все одно показати", "розумію"):
            try:
                await check(f"t:{act}→{label}", d.press(attacker, label, only_new=True))
            except AssertionError:
                pass
    for act in ADMIN_ACTS:
        for arg in (1, OWNER, CAT):
            await check(f"a:{act}:{arg}", d.press_raw(attacker, f"a:{act}:{arg}"))
    for data in ("m:delgo:1:300", "m:blockgo:1:300", "m:skipgo:1:300", "ar:1",
                 "f:fill:1", "f:edit:1", "f:pickgame:1", "rl:open:all", "ur:1"):
        await check(data, d.press_raw(attacker, data))
    await check("текст після ur:1", d.send(attacker, "відповідь від імені автора"))
    for command in ADMIN_COMMANDS:
        await check(command, d.send(attacker, command))
    return problems


def test_outsider_and_member_cannot_use_foreign_buttons(tmp_path):
    async def scenario():
        await core.connect(str(tmp_path / "a.db"))
        session = FakeSession()
        d = Driver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
        runtime.throttling_middleware.set_admins({OWNER, BOB, CAT, EVE}, ADMIN)
        try:
            await setup(d)
            receiver_of_bob = next(
                uid for uid in SECRETS
                if any(SECRETS[uid][2] in t for t in d.texts_to(BOB) if "Твій отримувач" in t)
            )
            problems = await attack(d, EVE, allowed=set())
            problems += await attack(d, BOB, allowed={BOB, receiver_of_bob})
            return problems
        finally:
            await core.close()

    problems = asyncio.run(scenario())
    assert problems == [], "\n".join(problems)
