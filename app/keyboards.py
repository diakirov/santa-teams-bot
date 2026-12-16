"""Клавіатури і фабрики callback-даних."""

from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

# кнопки головного меню (reply)
BTN_MY_TEAMS = "🎄 Мої команди"
BTN_MY_FORM = "📝 Моя анкета"
BTN_MY_RECEIVER = "🎁 Мій отримувач"
BTN_ENTER_CODE = "🔑 Ввести код"
BTN_CREATE_TEAM = "➕ Створити команду"
BTN_HELP = "❓ Допомога"

MENU_BUTTONS = {
    BTN_MY_TEAMS, BTN_MY_FORM, BTN_MY_RECEIVER,
    BTN_ENTER_CODE, BTN_CREATE_TEAM, BTN_HELP,
}


def main_menu() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_MY_TEAMS), KeyboardButton(text=BTN_MY_FORM)],
            [KeyboardButton(text=BTN_MY_RECEIVER), KeyboardButton(text=BTN_ENTER_CODE)],
            [KeyboardButton(text=BTN_CREATE_TEAM), KeyboardButton(text=BTN_HELP)],
        ],
        resize_keyboard=True,
    )


class TeamCb(CallbackData, prefix="t"):
    """Дії з командою. Права перевіряються в хендлері, не тут."""
    act: str
    team_id: int


class MemberCb(CallbackData, prefix="m"):
    act: str
    team_id: int
    user_id: int


class AdminCb(CallbackData, prefix="a"):
    act: str
    arg: int = 0


class FormCb(CallbackData, prefix="f"):
    act: str
    game_id: int = 0


class ArchiveCb(CallbackData, prefix="ar"):
    game_id: int


class FeedbackCb(CallbackData, prefix="fb"):
    kind: str  # bug | idea


class UserReplyCb(CallbackData, prefix="ur"):
    """Відповідь автора звернення адміну через бота."""
    report_id: int


class RepListCb(CallbackData, prefix="rl"):
    """Фільтри черги скарг/фідбеку."""
    bucket: str  # open | work | done
    kind: str    # all | user | fb


def _btn(text: str, cb: CallbackData) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=cb.pack())


def _kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=list(rows))


# ------------------------------------------------------------------ команди

def teams_list(teams_own, teams_member) -> InlineKeyboardMarkup:
    rows = []
    for t in teams_own:
        rows.append([_btn(f"👑 {t['name']}", TeamCb(act="card", team_id=t["id"]))])
    for t in teams_member:
        rows.append([_btn(t["name"], TeamCb(act="mcard", team_id=t["id"]))])
    return _kb(*rows)


def team_card_kb(team_id: int, status: str | None) -> InlineKeyboardMarkup:
    """Картка команди для власника."""
    rows = [
        [
            _btn("📨 Запросити", TeamCb(act="invite", team_id=team_id)),
            _btn("👥 Учасники", TeamCb(act="members", team_id=team_id)),
        ],
        [
            _btn("📋 Хто без анкети", TeamCb(act="noform", team_id=team_id)),
            _btn("🔔 Нагадати", TeamCb(act="remind", team_id=team_id)),
        ],
    ]
    if status == "registration":
        rows.append([_btn("🎲 Жеребкування", TeamCb(act="draw", team_id=team_id))])
    elif status == "drawn":
        rows.append([
            _btn("👀 Показати пари", TeamCb(act="pairs", team_id=team_id)),
            _btn("🔁 Недоставлені", TeamCb(act="redeliver", team_id=team_id)),
        ])
        rows.append([
            _btn("🔄 Скинути гру", TeamCb(act="reset", team_id=team_id)),
            _btn("🏁 Завершити гру", TeamCb(act="finish", team_id=team_id)),
        ])
    elif status is None:
        rows.append([_btn("🆕 Нова гра", TeamCb(act="newgame", team_id=team_id))])
    rows.append([_btn("⚙️ Ще…", TeamCb(act="more", team_id=team_id))])
    return _kb(*rows)


def team_more_kb(
    team_id: int, has_open_game: bool = False, delivery: str = "post"
) -> InlineKeyboardMarkup:
    rows = [
        [_btn("➕ Додати вручну", TeamCb(act="add", team_id=team_id))],
        [_btn("➖ Видалити учасника", TeamCb(act="del", team_id=team_id))],
    ]
    if has_open_game:
        rows.append([_btn("⏸ Пропустити цю гру", TeamCb(act="skip", team_id=team_id))])
        # кнопка несе цільовий режим, а не «перемкнути»: застаріле меню не фліпне назад
        if delivery == "hand":
            rows.append([_btn("📦 Дарувати поштою", TeamCb(act="dpost", team_id=team_id))])
        else:
            rows.append([_btn("🤝 Дарувати особисто", TeamCb(act="dhand", team_id=team_id))])
    rows += [
        [_btn("🚫 Заблокувати в команді", TeamCb(act="block", team_id=team_id))],
        [_btn("⚠️ Поскаржитись адміну", TeamCb(act="report", team_id=team_id))],
        [_btn("⬅️ Назад", TeamCb(act="card", team_id=team_id))],
    ]
    return _kb(*rows)


def member_card_kb(team_id: int, in_game: bool, drawn: bool) -> InlineKeyboardMarkup:
    """Картка команди для звичайного учасника."""
    rows = []
    if in_game and not drawn:
        rows.append([_btn("🚪 Вийти з гри", TeamCb(act="leavegame", team_id=team_id))])
    rows.append([_btn("👋 Вийти з команди", TeamCb(act="leaveteam", team_id=team_id))])
    return _kb(*rows)


def pick_member_kb(team_id: int, act: str, members) -> InlineKeyboardMarkup:
    rows = [
        [_btn(
            m["full_name"] or (f"@{m['username']}" if m["username"] else str(m["user_id"])),
            MemberCb(act=act, team_id=team_id, user_id=m["user_id"]),
        )]
        for m in members
    ]
    rows.append([_btn("⬅️ Назад", TeamCb(act="card", team_id=team_id))])
    return _kb(*rows)


def draw_confirm_kb(team_id: int, game_id: int, own: str | None) -> InlineKeyboardMarkup:
    """Підтвердження жеребкування; організатору без повної анкети — кнопка до неї."""
    rows = [[
        _btn("🎲 Провести", TeamCb(act="drawgo", team_id=team_id)),
        _btn("✖️ Скасувати", TeamCb(act="card", team_id=team_id)),
    ]]
    if own:
        label = "📝 Заповнити мою анкету" if own == "missing" else "📝 Доповнити мою анкету"
        rows.append([_btn(label, FormCb(act="fill" if own == "missing" else "edit", game_id=game_id))])
    return _kb(*rows)


def confirm_kb(yes_cb: CallbackData, no_cb: CallbackData, yes_text: str = "✅ Так") -> InlineKeyboardMarkup:
    return _kb([_btn(yes_text, yes_cb), _btn("✖️ Скасувати", no_cb)])


def team_type_kb() -> InlineKeyboardMarkup:
    return _kb(
        [_btn("♻️ Постійна команда", FormCb(act="perm"))],
        [_btn("1️⃣ Одноразова гра", FormCb(act="temp"))],
    )


def delivery_kb() -> InlineKeyboardMarkup:
    return _kb(
        [_btn("📦 Поштою", FormCb(act="dpost"))],
        [_btn("🤝 Особисто", FormCb(act="dhand"))],
    )


def temp_confirm_kb() -> InlineKeyboardMarkup:
    return _kb(
        [_btn("✅ Так, одноразова", FormCb(act="temp_yes"))],
        [_btn("⬅️ Ні, постійна", FormCb(act="perm"))],
    )


# ------------------------------------------------------------------ анкета

def form_confirm_kb(delivery: str = "post", with_username: bool = False) -> InlineKeyboardMarkup:
    """delivery='hand' — без телефону й адреси; with_username — @нік є і про його
    показ уже спитали, тож відповідь можна змінити."""
    last_fixes = [_btn("✏️ Побажання", FormCb(act="fix_wishes"))]
    if with_username:
        last_fixes.append(_btn("✏️ Юзернейм", FormCb(act="fix_username")))
    if delivery == "hand":
        return _kb(
            [_btn("✅ Все вірно", FormCb(act="save"))],
            [
                _btn("✏️ Ім'я", FormCb(act="fix_full_name")),
                _btn("✏️ Алергії", FormCb(act="fix_allergies")),
            ],
            last_fixes,
            [_btn("🔄 Почати спочатку", FormCb(act="restart"))],
        )
    return _kb(
        [_btn("✅ Все вірно", FormCb(act="save"))],
        [
            _btn("✏️ ПІБ", FormCb(act="fix_full_name")),
            _btn("✏️ Телефон", FormCb(act="fix_phone")),
        ],
        [
            _btn("✏️ Адреса", FormCb(act="fix_address")),
            _btn("✏️ Алергії", FormCb(act="fix_allergies")),
        ],
        last_fixes,
        [_btn("🔄 Почати спочатку", FormCb(act="restart"))],
    )


def auto_finish_kb(team_id: int) -> InlineKeyboardMarkup:
    return _kb(
        [_btn("🏁 Завершити зараз", TeamCb(act="finish", team_id=team_id))],
        [_btn("⏳ Ще не час (+30 днів)", TeamCb(act="postpone", team_id=team_id))],
    )


def no_teams_kb() -> InlineKeyboardMarkup:
    """Порожній екран «Мої команди»: одразу дати перший крок."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [_btn(BTN_CREATE_TEAM, TeamCb(act="create", team_id=0))],
        [_btn(BTN_ENTER_CODE, TeamCb(act="entercode", team_id=0))],
    ])


def quick_allergies_kb() -> InlineKeyboardMarkup:
    return _kb([_btn("🙅 Немає", FormCb(act="q_allergies"))])


def quick_wishes_kb() -> InlineKeyboardMarkup:
    return _kb([_btn("🙅 Немає", FormCb(act="q_wishes"))])


def show_username_kb() -> InlineKeyboardMarkup:
    return _kb(
        [_btn("👁 Так, показувати", FormCb(act="u_show"))],
        [_btn("🙈 Ні, не показувати", FormCb(act="u_hide"))],
    )


def form_reuse_kb() -> InlineKeyboardMarkup:
    return _kb(
        [_btn("✅ Так, актуально", FormCb(act="reuse"))],
        [_btn("🔧 Майже — виправлю пару полів", FormCb(act="tweak"))],
        [_btn("✏️ Заповнити заново", FormCb(act="refill"))],
    )


def form_paused_kb() -> InlineKeyboardMarkup:
    return _kb(
        [_btn("▶️ Продовжити анкету", FormCb(act="resume"))],
        [_btn("✖️ Скасувати анкету", FormCb(act="abort"))],
    )


def form_game_pick_kb(games) -> InlineKeyboardMarkup:
    """Якщо користувач у кількох іграх з відкритою реєстрацією — обрати, куди анкета."""
    return _kb(*[
        [_btn(g["team_name"], FormCb(act="pickgame", game_id=g["game_id"]))]
        for g in games
    ])


def mydata_kb(game_id: int) -> InlineKeyboardMarkup:
    return _kb([_btn("✏️ Змінити анкету", FormCb(act="edit", game_id=game_id))])


# ------------------------------------------------------------------ адмінка

def admin_menu_kb(registration_open: bool, is_main_admin: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [_btn("📊 Статистика", AdminCb(act="stats"))],
        [_btn("📈 Динаміка", AdminCb(act="dynamics"))],
        [_btn("⚠️ Скарги", AdminCb(act="reports"))],
        [_btn("👑 Запити ролей", AdminCb(act="roles"))],
        [_btn("👥 Люди з ролями", AdminCb(act="people"))],
        [_btn("⚙️ Ліміти", AdminCb(act="limits"))],
        [_btn("📣 Розсилка", BcCb(act="start"))],
    ]
    # вимикач реєстрації — лише головному адміну
    if is_main_admin:
        toggle = "⏸ Закрити реєстрацію" if registration_open else "▶️ Відкрити реєстрацію"
        rows.append([_btn(toggle, AdminCb(act="toggle_reg"))])
    return _kb(*rows)


def people_list_kb(admins, kerivnyky) -> InlineKeyboardMarkup:
    def label(u, badge):
        name = f"@{u['username']}" if u["username"] else f"id {u['id']}"
        return f"{badge} {name}" + (" 🚫" if u["is_banned"] else "")

    rows = [[_btn(label(u, "🛠"), AdminCb(act="person", arg=u["id"]))] for u in admins]
    rows += [[_btn(label(u, "👑"), AdminCb(act="person", arg=u["id"]))] for u in kerivnyky]
    return _kb(*rows)


def person_card_kb(user, viewer_is_main_admin: bool) -> InlineKeyboardMarkup:
    uid = user["id"]
    rows = []
    if user["role"] == "kerivnyk":
        rows.append([_btn("👑 Зняти роль керівника", AdminCb(act="rm_kerivnyk", arg=uid))])
    elif user["role"] != "admin":
        rows.append([_btn("👑 Зробити керівником", AdminCb(act="mk_kerivnyk", arg=uid))])
    if viewer_is_main_admin:
        if user["role"] == "admin":
            rows.append([_btn("🛠 Зняти роль адміністратора", AdminCb(act="rm_admin", arg=uid))])
        else:
            rows.append([_btn("🛠 Зробити адміністратором", AdminCb(act="mk_admin", arg=uid))])
    if user["is_banned"]:
        rows.append([_btn("✅ Розбанити", AdminCb(act="unban_ask", arg=uid))])
    else:
        rows.append([_btn("🚫 Забанити", AdminCb(act="ban_ask", arg=uid))])
    rows.append([_btn("🗑 Видалити дані (як /forget)", AdminCb(act="forget_ask", arg=uid))])
    rows.append([_btn("⬅️ До списку", AdminCb(act="people"))])
    return _kb(*rows)


def feedback_type_kb() -> InlineKeyboardMarkup:
    return _kb(
        [_btn("🐞 Щось не працює", FeedbackCb(kind="bug"))],
        [_btn("💡 Є пропозиція", FeedbackCb(kind="idea"))],
    )


def report_actions_kb(
    report_id: int, rtype: str, status: str, reporter_has_username: bool = True
) -> InlineKeyboardMarkup | None:
    """Дії з карткою скарги/фідбеку залежно від типу і статусу. None — без кнопок."""
    rows = []
    if status == "open":
        rows.append([_btn("🛠 Взяти в роботу", AdminCb(act="rep_take", arg=report_id))])
    if status in ("open", "in_progress"):
        # переписка через бота працює навіть без @username — автор точно запускав бота
        rows.append([_btn("✉️ Написати автору", AdminCb(act="rep_reply", arg=report_id))])
        if not reporter_has_username:
            # без @username лічку не відкрити з тексту — даємо лінк на профіль за id
            rows.append([_btn("👤 Профіль автора", AdminCb(act="rep_profile", arg=report_id))])
        if rtype == "user":
            # довгі підписи — кожен своїм рядком, інакше Telegram обрізає текст
            rows.append([_btn("🚫 Забанити глобально", AdminCb(act="rep_ban", arg=report_id))])
            rows.append([_btn("✖️ Відхилити скаргу", AdminCb(act="rep_dismiss", arg=report_id))])
        else:
            rows.append([_btn("✅ Закрити звернення", AdminCb(act="rep_dismiss", arg=report_id))])
    return _kb(*rows) if rows else None


def report_confirm_kb(report_id: int, yes_act: str, yes_text: str) -> InlineKeyboardMarkup:
    """Підтвердження закриття/бану: з можливістю спершу відповісти чи повернутись."""
    return _kb(
        [_btn(yes_text, AdminCb(act=yes_act, arg=report_id))],
        [_btn("✉️ Спершу відповісти автору", AdminCb(act="rep_reply", arg=report_id))],
        [_btn("⬅️ Назад до картки", AdminCb(act="rep_back", arg=report_id))],
    )


def author_reply_kb(report_id: int) -> InlineKeyboardMarkup:
    """Під повідомленням адміна автору: відповісти тому ж адміну через бота."""
    return _kb([_btn("↩️ Відповісти адміну", UserReplyCb(report_id=report_id))])


def admin_continue_kb(report_id: int, reporter_has_username: bool) -> InlineKeyboardMarkup:
    """Під відповіддю автора адміну: продовжити діалог, не шукаючи картку."""
    rows = [[_btn("✉️ Відповісти", AdminCb(act="rep_reply", arg=report_id))]]
    if not reporter_has_username:
        rows.append([_btn("👤 Профіль автора", AdminCb(act="rep_profile", arg=report_id))])
    rows.append([_btn("✔️ Закрити звернення", AdminCb(act="rep_dismiss", arg=report_id))])
    return _kb(*rows)


def reports_filter_kb(bucket: str, kind: str) -> InlineKeyboardMarkup:
    def mark(label: str, active: bool) -> str:
        return f"· {label} ·" if active else label

    def b(label: str, value: str) -> InlineKeyboardButton:
        return _btn(mark(label, value == bucket), RepListCb(bucket=value, kind=kind))

    def k(label: str, value: str) -> InlineKeyboardButton:
        return _btn(mark(label, value == kind), RepListCb(bucket=bucket, kind=value))

    return _kb(
        [b("📥 Нові", "open"), b("🛠 В роботі", "work"), b("🗄 Закриті", "done")],
        [k("Усі", "all"), k("👤 Скарги", "user"), k("🐞💡 Фідбек", "fb")],
    )


def role_request_kb(request_id: int) -> InlineKeyboardMarkup:
    return _kb(
        [_btn("✅ Схвалити", AdminCb(act="role_yes", arg=request_id))],
        [_btn("✖️ Відхилити", AdminCb(act="role_no", arg=request_id))],
    )


def archive_list_kb(items) -> InlineKeyboardMarkup:
    """items: (game_id, підпис) — підпис уже містить строк зберігання."""
    return _kb(*[
        [_btn(label, ArchiveCb(game_id=game_id))] for game_id, label in items
    ])


def back_to_card_kb(team_id: int) -> InlineKeyboardMarkup:
    return _kb([_btn("⬅️ Назад до картки", TeamCb(act="card", team_id=team_id))])


# ------------------------------------------------------------------ розсилка оголошень (адмін)

class BcCb(CallbackData, prefix="bc"):
    act: str
    bid: int = 0


def broadcast_when_kb() -> InlineKeyboardMarkup:
    return _kb(
        [_btn("🚀 Зараз", BcCb(act="now")), _btn("🗓 Запланувати", BcCb(act="plan"))],
        [_btn("✏️ Інший текст", BcCb(act="retext")), _btn("✖️ Скасувати", BcCb(act="drop"))],
    )


def broadcast_confirm_kb() -> InlineKeyboardMarkup:
    return _kb(
        [_btn("✅ Підтвердити", BcCb(act="go"))],
        [_btn("⬅️ Змінити час", BcCb(act="rewhen")), _btn("✖️ Скасувати", BcCb(act="drop"))],
    )


def broadcast_card_kb(bid: int, status: str) -> InlineKeyboardMarkup | None:
    rows = []
    if status in ("scheduled", "running"):
        rows.append([_btn("🔄 Оновити", BcCb(act="card", bid=bid))])
    rows.append([_btn("👁 Текст", BcCb(act="show", bid=bid))])
    if status == "scheduled":
        rows.append([_btn("✖️ Скасувати розсилку", BcCb(act="cancel_ask", bid=bid))])
    elif status == "running":
        rows.append([_btn("⛔ Зупинити", BcCb(act="cancel_ask", bid=bid))])
    return _kb(*rows)


def broadcast_cancel_kb(bid: int) -> InlineKeyboardMarkup:
    return _kb([
        _btn("Так", BcCb(act="cancel_yes", bid=bid)),
        _btn("Ні", BcCb(act="card", bid=bid)),
    ])
