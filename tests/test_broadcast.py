"""Розсилка оголошень: планування, відправка, рестарт без дублів, скасування,
помилки й блокування, адмінський майстер."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

os.environ.setdefault("BOT_TOKEN", "42:TEST")
os.environ.setdefault("ADMIN_ID", "999")

import pytest  # noqa: E402
from aiogram import Bot  # noqa: E402
from aiogram.exceptions import (  # noqa: E402
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.methods import SendMessage  # noqa: E402
from aiogram.types import MessageEntity  # noqa: E402

from app import runtime  # noqa: E402
from app.db import core, repo  # noqa: E402
from app.services import broadcast, dates  # noqa: E402
from tests.e2e_driver import Driver, FakeSession, fresh_dispatcher  # noqa: E402

KYIV = ZoneInfo("Europe/Kyiv")
ADMIN = 999
NOW = datetime(2026, 12, 16, 12, 0, tzinfo=timezone.utc)
START = datetime(2026, 12, 17, 8, 0, tzinfo=timezone.utc)  # 17.12 10:00 за Києвом
USERS = [101, 102, 103, 104, 105]
BANNED = 106

_METHOD = SendMessage(chat_id=1, text="x")


def iso(dt: datetime) -> str:
    return dt.strftime(dates.FORMAT)


async def no_sleep(_seconds: float) -> None:
    return None


class FakeBot:
    """send_message: записує успішні відправки; поведінка для окремих людей — у `rules`."""

    def __init__(self, rules: dict | None = None) -> None:
        self.sent: list[tuple[int, str]] = []
        self.entities: list = []
        self.rules = rules or {}

    async def send_message(self, chat_id, text, entities=None, **kwargs):
        rule = self.rules.get(chat_id)
        if callable(rule):
            rule = rule()
        if rule is not None:
            raise rule
        self.sent.append((chat_id, text))
        self.entities.append(entities)

    def sent_to(self, uid: int) -> int:
        return sum(1 for chat_id, _ in self.sent if chat_id == uid)


async def _seed(db_path) -> None:
    await core.connect(str(db_path))
    for uid in USERS + [BANNED, ADMIN]:
        await core.db().execute(
            "INSERT INTO users (id, first_seen_at, last_seen_at, is_banned) VALUES (?, ?, ?, ?)",
            (uid, iso(NOW), iso(NOW), int(uid == BANNED)),
        )
    await core.db().commit()


async def _status(bid: int) -> str:
    return (await repo.get_broadcast(bid))["status"]


def run(coro):
    return asyncio.run(coro)


# ------------------------------------------------------------------ розбір часу

def test_parse_kyiv_time_without_year_is_this_year():
    assert broadcast.parse_kyiv_time("17.12 10:00", NOW) == START


def test_parse_kyiv_time_with_year_and_dot_separator():
    assert broadcast.parse_kyiv_time("17.12.2026 10.00", NOW) == START
    assert broadcast.parse_kyiv_time(" 17.12.26 10:00 ", NOW) == START


def test_parse_kyiv_time_past_day_goes_to_next_year():
    got = broadcast.parse_kyiv_time("05.01 09:30", NOW)
    assert got == datetime(2027, 1, 5, 9, 30, tzinfo=KYIV).astimezone(timezone.utc)


def test_parse_kyiv_time_same_day_past_hour_stays_today():
    # 16.12 09:00 уже минуло — не переносимо на рік, хай майстер скаже «минуло»
    got = broadcast.parse_kyiv_time("16.12 09:00", NOW)
    assert got is not None and got < NOW


def test_parse_kyiv_time_summer_offset():
    got = broadcast.parse_kyiv_time("01.07.2027 10:00", NOW)
    assert got == datetime(2027, 7, 1, 7, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("bad", ["", "завтра", "17.12", "10:00", "31.02 10:00", "17.12 25:00"])
def test_parse_kyiv_time_rejects_garbage(bad):
    assert broadcast.parse_kyiv_time(bad, NOW) is None


def test_entities_roundtrip():
    ents = [MessageEntity(type="bold", offset=0, length=4),
            MessageEntity(type="text_link", offset=5, length=3, url="https://example.com")]
    raw = broadcast.encode_entities(ents)
    assert broadcast.decode_entities(raw) == ents
    assert broadcast.encode_entities(None) is None and broadcast.decode_entities(None) is None


# ------------------------------------------------------------------ планування й відправка

def test_scheduled_waits_for_start_then_sends_to_all_but_banned(tmp_path):
    async def scenario():
        await _seed(tmp_path / "b.db")
        try:
            raw = broadcast.encode_entities([MessageEntity(type="bold", offset=0, length=3)])
            bid = await repo.create_broadcast("Нове в боті", raw, iso(START), ADMIN)
            bot = FakeBot()

            assert await broadcast.run_due(bot, NOW, no_sleep) == 0
            assert await broadcast.run_due(bot, START - timedelta(seconds=1), no_sleep) == 0
            assert bot.sent == [] and await _status(bid) == "scheduled"

            assert await broadcast.run_due(bot, START, no_sleep) == 1
            assert await _status(bid) == "done"
            receivers = sorted(uid for uid, text in bot.sent if text == "Нове в боті")
            assert receivers == sorted(USERS + [ADMIN])  # адмін теж користувач; забанений — ні
            assert bot.entities[0][0].type == "bold"
            counts = await repo.broadcast_counts(bid)
            assert counts == {"pending": 0, "sent": 6, "failed": 0, "blocked": 0, "total": 6}
            # підсумок головному адміну
            assert any(uid == ADMIN and "завершена" in text for uid, text in bot.sent)
            # повторний прохід нічого не шле
            before = len(bot.sent)
            assert await broadcast.run_due(bot, START + timedelta(hours=1), no_sleep) == 0
            assert len(bot.sent) == before
        finally:
            await core.close()

    run(scenario())


def test_restart_mid_broadcast_resumes_without_duplicates(tmp_path, monkeypatch):
    class Crash(BaseException):
        """Падіння процесу: не Exception, тож send_one його не ковтає."""

    monkeypatch.setattr(broadcast, "BATCH", 2)

    async def scenario():
        db_path = tmp_path / "r.db"
        await _seed(db_path)
        bid = await repo.create_broadcast("Оголошення", None, iso(NOW), ADMIN)
        # третій отримувач «валить процес» посеред розсилки
        bot = FakeBot({USERS[2]: Crash()})
        with pytest.raises(Crash):
            await broadcast.run_due(bot, NOW, no_sleep)
        assert await _status(bid) == "running"
        first_run = {uid for uid, _ in bot.sent}
        assert first_run == {USERS[0], USERS[1]}
        await core.close()

        # «рестарт»: нове з'єднання, новий бот, той самий файл БД
        await core.connect(str(db_path))
        try:
            bot2 = FakeBot()
            # а цей юзер зареєструвався вже після старту — у зафіксований список не входить
            await repo.upsert_user(777, None)
            assert await broadcast.run_due(bot2, NOW + timedelta(minutes=5), no_sleep) == 1
            second_run = {uid for uid, text in bot2.sent if text == "Оголошення"}
            assert first_run.isdisjoint(second_run)
            assert first_run | second_run == set(USERS + [ADMIN])
            assert 777 not in second_run
            assert await _status(bid) == "done"
        finally:
            await core.close()

    run(scenario())


def test_cancel_scheduled_before_start(tmp_path):
    async def scenario():
        await _seed(tmp_path / "c.db")
        try:
            bid = await repo.create_broadcast("Скасовану не шлемо", None, iso(START), ADMIN)
            assert await repo.cancel_broadcast(bid, ADMIN) == "scheduled"
            assert await repo.cancel_broadcast(bid, ADMIN) is None  # удруге — нічого
            bot = FakeBot()
            assert await broadcast.run_due(bot, START + timedelta(hours=1), no_sleep) == 0
            assert bot.sent == []
            assert await _status(bid) == "cancelled"
            assert (await repo.broadcast_counts(bid))["total"] == 0
        finally:
            await core.close()

    run(scenario())


def test_stop_running_broadcast_halts_at_batch_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(broadcast, "BATCH", 2)

    async def scenario():
        await _seed(tmp_path / "s.db")
        try:
            bid = await repo.create_broadcast("Стоп", None, iso(NOW), ADMIN)
            bot = FakeBot()
            sends = []

            async def sleep_and_stop(seconds):
                sends.append(seconds)
                if len(sends) == 2:  # після двох відправок адмін тисне «Зупинити»
                    assert await repo.cancel_broadcast(bid, ADMIN) == "running"

            await broadcast.run_due(bot, NOW, sleep_and_stop)
            assert len(bot.sent) == 2
            assert await _status(bid) == "cancelled"
            counts = await repo.broadcast_counts(bid)
            assert counts["sent"] == 2 and counts["pending"] == 4
            # підсумку «завершена» немає — її зупинили
            assert not any("завершена" in text for _, text in bot.sent)
        finally:
            await core.close()

    run(scenario())


def test_errors_and_blocks_are_counted_and_do_not_stop_sending(tmp_path):
    async def scenario():
        await _seed(tmp_path / "e.db")
        try:
            bid = await repo.create_broadcast("Привіт", None, iso(NOW), ADMIN)
            flood = [TelegramRetryAfter(_METHOD, "Too Many Requests", 7)]
            rules = {
                USERS[0]: TelegramForbiddenError(_METHOD, "bot was blocked by the user"),
                USERS[1]: TelegramBadRequest(_METHOD, "chat not found"),
                USERS[2]: RuntimeError("щось дивне"),
                # 429 один раз, потім проходить
                USERS[3]: lambda: flood.pop() if flood else None,
            }
            bot = FakeBot(rules)
            pauses = []

            async def record(seconds):
                pauses.append(seconds)

            assert await broadcast.run_due(bot, NOW, record) == 1
            assert await _status(bid) == "done"
            assert 8 in pauses  # retry_after + 1
            assert bot.sent_to(USERS[3]) == 1 and bot.sent_to(USERS[4]) == 1
            counts = await repo.broadcast_counts(bid)
            assert counts == {"pending": 0, "sent": 3, "failed": 2, "blocked": 1, "total": 6}
            cur = await core.db().execute(
                "SELECT user_id, status, error FROM broadcast_recipients WHERE broadcast_id=? "
                "AND status!='sent' ORDER BY user_id", (bid,))
            rows = [tuple(r) for r in await cur.fetchall()]
            assert [r[:2] for r in rows] == [
                (USERS[0], "blocked"), (USERS[1], "failed"), (USERS[2], "failed")]
            assert "chat not found" in rows[1][2]
            summary = next(text for uid, text in bot.sent if uid == ADMIN and "завершена" in text)
            assert "Надіслано: 3 з 6" in summary
            assert "видалили акаунт: 1" in summary
            assert "інших причин: 2" in summary
        finally:
            await core.close()

    run(scenario())


def test_endless_flood_gives_up_on_one_person(tmp_path):
    async def scenario():
        await _seed(tmp_path / "f.db")
        try:
            bid = await repo.create_broadcast("Привіт", None, iso(NOW), ADMIN)
            bot = FakeBot({USERS[0]: TelegramRetryAfter(_METHOD, "flood", 1)})
            await broadcast.run_due(bot, NOW, no_sleep)
            counts = await repo.broadcast_counts(bid)
            assert counts["failed"] == 1 and counts["sent"] == 5
        finally:
            await core.close()

    run(scenario())


def test_forget_removes_recipient_rows(tmp_path):
    async def scenario():
        await _seed(tmp_path / "g.db")
        try:
            bid = await repo.create_broadcast("Привіт", None, iso(NOW), ADMIN)
            await broadcast.run_due(FakeBot(), NOW, no_sleep)
            await repo.delete_user_data(USERS[0])
            assert (await repo.broadcast_counts(bid))["total"] == 5
        finally:
            await core.close()

    run(scenario())


# ------------------------------------------------------------------ майстер адміна крізь обробники

def _tomorrow_kyiv() -> tuple[str, str]:
    """«ДД.ММ 10:00» на завтра за Києвом і очікувана UTC-мітка — без прив'язки до дати запуску."""
    day = datetime.now(KYIV).date() + timedelta(days=1)
    local = datetime(day.year, day.month, day.day, 10, 0, tzinfo=KYIV)
    return local.strftime("%d.%m %H:%M"), iso(local.astimezone(timezone.utc))


async def _driver(db_path) -> Driver:
    await core.connect(str(db_path))
    session = FakeSession()
    d = Driver(fresh_dispatcher(), Bot("42:TEST", session=session), session)
    runtime.throttling_middleware.set_admins({ADMIN, 500, 501}, ADMIN)
    return d


async def _all_broadcasts() -> list[tuple]:
    cur = await core.db().execute("SELECT id, status, start_at, text FROM broadcasts ORDER BY id")
    return [tuple(r) for r in await cur.fetchall()]


def test_admin_schedules_and_cancels_via_buttons(tmp_path):
    when_text, when_iso = _tomorrow_kyiv()

    async def scenario():
        d = await _driver(tmp_path / "w.db")
        try:
            for uid in (500, 501):
                await d.send(uid, "/start")
            await d.send(ADMIN, "/start")

            await d.press_raw(ADMIN, "a:stats:0")  # панель працює й без розсилок
            await d.send(ADMIN, "/admin")
            await d.press(ADMIN, "Розсилка")
            assert "Надішли текст" in d.last_text(ADMIN)

            await d.send(ADMIN, "Що змінилось у боті: багато всього")
            sent = d.texts_to(ADMIN)
            assert sent[-3] == "Ось так це побачать люди 👇"
            assert sent[-2] == "Що змінилось у боті: багато всього"
            assert "Отримувачів: 3" in sent[-1]

            await d.press(ADMIN, "Запланувати")
            await d.send(ADMIN, "31.02 10:00")
            assert "Не розібрав" in d.last_text(ADMIN)
            await d.send(ADMIN, when_text)
            assert "Старт: " in d.last_text(ADMIN) and "за Києвом" in d.last_text(ADMIN)
            assert await _all_broadcasts() == []  # ще не підтверджено

            await d.press(ADMIN, "Підтвердити")
            rows = await _all_broadcasts()
            assert rows == [(1, "scheduled", when_iso, "Що змінилось у боті: багато всього")]
            assert "заплановано" in d.last_text(ADMIN)

            # повторне «Підтвердити» зі старого повідомлення не створює дубль
            await d.press(ADMIN, "Підтвердити")
            assert len(await _all_broadcasts()) == 1

            await d.press(ADMIN, "Скасувати розсилку")
            await d.press(ADMIN, "Так")
            assert (await _all_broadcasts())[0][1] == "cancelled"
            assert "скасовано" in d.last_text(ADMIN)
        finally:
            await core.close()

    run(scenario())


def test_admin_send_now_wakes_worker(tmp_path, monkeypatch):
    woke = []
    monkeypatch.setattr(broadcast, "wake", lambda: woke.append(True))

    async def scenario():
        d = await _driver(tmp_path / "n.db")
        try:
            await d.send(ADMIN, "/start")
            await d.send(ADMIN, "/broadcast")
            await d.send(ADMIN, "Зараз!")
            await d.press(ADMIN, "Зараз")
            await d.press(ADMIN, "Підтвердити")
            rows = await _all_broadcasts()
            assert len(rows) == 1 and rows[0][1] == "scheduled"
            assert dates.parse(rows[0][2]) <= datetime.now(timezone.utc)
            assert woke == [True]
        finally:
            await core.close()

    run(scenario())


def test_non_admin_cannot_broadcast_or_cancel(tmp_path):
    async def scenario():
        d = await _driver(tmp_path / "x.db")
        try:
            await d.send(500, "/start")
            bid = await repo.create_broadcast("Адмінське", None, iso(START), ADMIN)
            await d.send(500, "/broadcast")
            await d.send(500, "Спам усім")
            for data in ("bc:start:0", "bc:now:0", "bc:go:0", f"bc:cancel_ask:{bid}",
                         f"bc:cancel_yes:{bid}", f"bc:card:{bid}", f"bc:show:{bid}"):
                await d.press_raw(500, data)
            assert await _all_broadcasts() == [(bid, "scheduled", iso(START), "Адмінське")]
            assert not any("Адмінське" in t for t in d.texts_to(500))
        finally:
            await core.close()

    run(scenario())
