"""Перебір: перемикання режиму вручення посеред анкети × кожна дія людини після нього.

Звичайний pytest проганяє зріз (учасник з @ніком, усі кроки й дії, обидва
напрями). Повний перебір (хто заповнює × @нік × минула анкета, ~3900
комбінацій, ~2,5 хв) — перед деплоєм: SANTA_FULL_MATRIX=1 pytest tests/test_switch_matrix.py

Для кожної комбінації перевіряє:
  1. бот відповів (не мовчить);
  2. немає помилки / тексту ERROR;
  3. чернетка не зникла сама (без /cancel чи «Скасувати»);
  4. анкету вдається дозаповнити й зберегти;
  5. збережена анкета відповідає новому режиму;
  6. людина потрапляє в жеребкування (form_ok).
"""

import asyncio
import json
import os

import tempfile

import pytest

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

from aiogram import Bot  # noqa: E402

from app import keyboards as kb  # noqa: E402
from app import runtime, texts  # noqa: E402
from app.db import core, repo  # noqa: E402
from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher  # noqa: E402

OWNER, BOB = 100, 200
GAME = 1

ANSWERS = {
    "FormFill:full_name": "Тест Тестенко",
    "FormFill:phone": "0501112233",
    "FormFill:address": "Київ, відділення 1",
    "FormFill:allergies": "немає",
    "FormFill:wishes": "чай",
}

FORM_ACTS = ["save", "restart", "fix_full_name", "fix_phone", "fix_address", "fix_allergies",
             "fix_wishes", "fix_username", "u_show", "u_hide", "q_allergies", "q_wishes",
             "resume", "abort", "reuse", "tweak", "refill", "fill", "edit", "pickgame"]
ACTIONS = (["text:valid", "text:ок", "msg:📝 Моя анкета", "msg:🎄 Мої команди", "msg:/start",
            "msg:/cancel", "msg:/mydata"] + [f"cb:{a}" for a in FORM_ACTS])
CANCELS = {"cb:abort", "msg:/cancel"}

RESPONSE_CALLS = {"SendMessage", "EditMessageText", "EditMessageReplyMarkup", "DeleteMessage",
                  "DeleteMessages"}


class NickDriver(Driver):
    no_nick: set[int] = set()

    def _user(self, uid, username=None):
        user = super()._user(uid, username)
        if uid in self.no_nick:
            user.pop("username", None)
        return user


async def fsm(uid):
    cur = await core.db().execute("SELECT state, data FROM fsm_state WHERE key=?",
                                  (f"42:{uid}:{uid}",))
    row = await cur.fetchone()
    return (row[0], json.loads(row[1] or "{}")) if row else (None, {})


async def form_ok(uid, game=GAME):
    for p in await repo.game_players_list(game):
        if p["user_id"] == uid:
            return bool(p["form_ok"])
    return False


def responded(calls) -> bool:
    for name, p in calls:
        if name in RESPONSE_CALLS:
            return True
        if name == "AnswerCallbackQuery" and p.get("text"):
            return True
    return False


async def do(d: Driver, uid: int, action: str, gid: int = GAME):
    if action.startswith("msg:"):
        await d.send(uid, action[4:])
    elif action == "text:valid":
        state, _ = await fsm(uid)
        if state in ANSWERS:
            await d.send(uid, ANSWERS[state])
        elif state == "FormFill:show_username":
            await d.press_raw(uid, kb.FormCb(act="u_hide").pack())
        elif state == "FormFill:confirm":
            await d.press_raw(uid, kb.FormCb(act="save", game_id=gid).pack())
        elif state == "FormFill:paused":
            await d.press_raw(uid, kb.FormCb(act="resume").pack())
        else:
            await d.send(uid, "📝 Моя анкета")
    elif action.startswith("text:"):
        await d.send(uid, action[5:])
    elif action.startswith("cb:"):
        act = action[3:]
        await d.press_raw(uid, kb.FormCb(act=act, game_id=gid).pack())


async def complete(d: Driver, uid: int, log: list) -> str | None:
    """Дозаповнити анкету до збереження. None — вдалося, інакше причина."""
    for _ in range(30):
        state, data = await fsm(uid)
        if state is None and await repo.get_form(GAME, uid) is not None and await form_ok(uid):
            return None
        if state is None:
            await d.send(uid, "📝 Моя анкета")
            if "Для якої команди" in d.last_text(uid) or "кілька ігор" in d.last_text(uid):
                await d.press_raw(uid, kb.FormCb(act="pickgame", game_id=GAME).pack())
            log.append("відкрив «Моя анкета»")
        elif state in ANSWERS:
            await d.send(uid, ANSWERS[state])
        elif state == "FormFill:show_username":
            await d.press_raw(uid, kb.FormCb(act="u_hide").pack())
        elif state == "FormFill:confirm":
            if data.get("reuse_offer"):
                await d.press_raw(uid, kb.FormCb(act="reuse", game_id=data.get("game_id", GAME)).pack())
            else:
                await d.press_raw(uid, kb.FormCb(act="save", game_id=data.get("game_id", GAME)).pack())
        elif state == "FormFill:paused":
            await d.press_raw(uid, kb.FormCb(act="resume").pack())
        else:
            await d.send(uid, "/cancel")
    state, _ = await fsm(uid)
    return f"не вдалося зберегти за 30 кроків (стан {state})"


async def switch(d: Driver, to: str):
    await d.press_raw(OWNER, "t:card:1")
    await d.press_raw(OWNER, f"t:{'dhand' if to == 'hand' else 'dpost'}:1")
    if "Перемкнути команду на доставку поштою" in d.last_text(OWNER):
        await d.press_raw(OWNER, "t:dpostgo:1")


async def reach(d: Driver, uid: int, target: str, prev: bool) -> bool:
    """Довести анкету до цільового кроку. target: стан FSM або 'paused@<стан>' / 'reuse'."""
    await d.send(uid, "📝 Моя анкета")
    if prev:
        await d.press_raw(uid, kb.FormCb(act="pickgame", game_id=GAME).pack())
        if target == "reuse":
            state, data = await fsm(uid)
            return state == "FormFill:confirm" and data.get("reuse_offer")
        await d.press_raw(uid, kb.FormCb(act="refill", game_id=GAME).pack())
    base = target.split("@", 1)[1] if target.startswith("paused@") else target
    for _ in range(12):
        state, _ = await fsm(uid)
        if state == base:
            break
        if state in ANSWERS:
            await d.send(uid, ANSWERS[state])
        elif state == "FormFill:show_username":
            await d.press_raw(uid, kb.FormCb(act="u_hide").pack())
        else:
            return False
    state, _ = await fsm(uid)
    if state != base:
        return False
    if target.startswith("paused@"):
        await d.send(uid, "/start")
        state, _ = await fsm(uid)
        return state == "FormFill:paused"
    return True


async def make_team(d: Driver, name: str, how: str, members) -> str:
    import re
    await d.send(OWNER, "➕ Створити команду")
    await d.send(OWNER, name)
    await d.press(OWNER, "Постійна команда")
    await d.press(OWNER, "Поштою" if how == "post" else "Особисто")
    code = re.search(r"start=(\S+)", d.last_text(OWNER)).group(1)
    for uid in members:
        await d.send(uid, f"/start {code}")
    return code


async def run_case(m0, m1, who, nick, prev, target, action):
    tmpdir = tempfile.TemporaryDirectory()  # прибирається у finally
    tmp = tmpdir.name
    await core.connect(os.path.join(tmp, "db.sqlite"))
    session = FakeSession()
    d = NickDriver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
    uid = OWNER if who == "owner" else BOB
    d.no_nick = set() if nick else {uid}
    runtime.throttling_middleware.set_admins({OWNER, BOB}, 999)
    problems = []
    try:
        await d.send(OWNER, "/start")
        await make_team(d, "Офіс", m0, [BOB])  # команда 1, гра 1
        if prev:  # у людини вже є збережена анкета в іншій команді «поштою»
            await make_team(d, "Друзі", "post", [BOB])
            await d.send(uid, "📝 Моя анкета")
            await d.press_raw(uid, kb.FormCb(act="pickgame", game_id=2).pack())
            for _ in range(10):
                st, _ = await fsm(uid)
                if st in ANSWERS:
                    await d.send(uid, ANSWERS[st])
                elif st == "FormFill:show_username":
                    await d.press_raw(uid, kb.FormCb(act="u_hide").pack())
                elif st == "FormFill:confirm":
                    await d.press_raw(uid, kb.FormCb(act="save", game_id=2).pack())
                else:
                    break
            assert await repo.get_form(2, uid) is not None, "підготовка: анкета в «Друзі»"
        if not await reach(d, uid, target, prev):
            return "skip", []
        await switch(d, m1)
        before_state, _ = await fsm(uid)
        mark = len(session.calls)
        errors_before = sum(1 for n, p in session.calls if n == "SendMessage" and p.get("text") == texts.ERROR)
        try:
            await do(d, uid, action)
        except Exception as e:  # noqa: BLE001
            problems.append(f"виняток: {type(e).__name__}: {e}")
        calls = [(n, p) for n, p in session.calls[mark:]]
        to_user = [(n, p) for n, p in calls if p.get("chat_id") in (uid, None)]
        if not responded(to_user):
            problems.append("бот промовчав")
        if sum(1 for n, p in session.calls if n == "SendMessage" and p.get("text") == texts.ERROR) > errors_before:
            problems.append("бот відповів ERROR")
        after_state, _ = await fsm(uid)
        saved = await repo.get_form(GAME, uid) is not None
        if (before_state or "").startswith("FormFill:") and after_state is None and not saved \
                and action not in CANCELS:
            problems.append(f"чернетку втрачено ({before_state} → None)")
        log = []
        why = await complete(d, uid, log)
        if why:
            problems.append(why)
        else:
            form = await repo.get_form(GAME, uid)
            if m1 == "post" and not (form["phone"] and form["address"]):
                problems.append("збережено без телефону/адреси в команді «поштою»")
            if m1 == "hand" and (form["phone"] or form["address"]):
                problems.append("у команді «особисто» лишились телефон/адреса")
        return ("bad" if problems else "ok"), problems
    finally:
        await core.close()
        tmpdir.cleanup()



FULL = os.environ.get("SANTA_FULL_MATRIX") == "1"
TARGETS_COMMON = ["FormFill:full_name", "FormFill:allergies", "FormFill:wishes",
                  "FormFill:show_username", "FormFill:confirm",
                  "paused@FormFill:allergies", "paused@FormFill:confirm", "reuse"]
TARGETS_POST_ONLY = ["FormFill:phone", "FormFill:address", "paused@FormFill:phone"]


def _cases():
    for m0, m1 in (("post", "hand"), ("hand", "post")):
        targets = TARGETS_COMMON + (TARGETS_POST_ONLY if m0 == "post" else [])
        for who in (("member", "owner") if FULL else ("member",)):
            for nick in ((True, False) if FULL else (True,)):
                for target in targets:
                    prevs = (True,) if target == "reuse" else ((False, True) if FULL else (False,))
                    for prev in prevs:
                        yield m0, m1, who, nick, prev, target


@pytest.mark.parametrize("m0,m1,who,nick,prev,target", list(_cases()))
def test_switch_mode_then_any_action(m0, m1, who, nick, prev, target):
    """Для кожної дії після перемикання: бот відповідає, без ERROR, чернетка
    не зникає сама, анкету можна дозберегти, і вона відповідає новому режиму."""
    async def run():
        failures = []
        for action in ACTIONS:
            status, problems = await run_case(m0, m1, who, nick, prev, target, action)
            if problems:
                failures.append((action, problems))
        return failures

    assert asyncio.run(run()) == []
