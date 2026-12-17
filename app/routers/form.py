"""Анкета учасника: FSM, повторне використання, /mydata, пауза на командах."""

import logging

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app import keyboards as kb
from app import texts
from app.db import repo
from app.services import validators
from app.states import FormFill

log = logging.getLogger(__name__)
router = Router(name="form")


# ------------------------------------------------------------------ гігієна чату
#
# Робочі повідомлення майстра (питання, відповіді, помилки, застарілі підсумки)
# збираються в «кошик» у FSM і видаляються після збереження анкети —
# в чаті лишається лише підсумок. Дані вже в БД, простирадло історії ні до чого.

async def _push_trash(state: FSMContext, *message_ids: int | None) -> None:
    data = await state.get_data()
    trash = list(data.get("trash", []))
    trash += [mid for mid in message_ids if mid]
    await state.update_data(trash=trash[-100:])


async def _burn_trash(bot, chat_id: int, data: dict, keep: int | None = None) -> None:
    """keep — повідомлення, яке щойно стало підтвердженням: його не чіпаємо."""
    for mid in data.get("trash", []):
        if mid == keep:
            continue
        try:
            await bot.delete_message(chat_id, mid)
        except Exception:
            pass  # старше 48 год або вже видалене — не страшно


# ------------------------------------------------------------------ спосіб вручення
#
# Команда дарує поштою ('post': анкета з телефоном і адресою) або особисто
# ('hand': без них). Режим щоразу читаємо з БД, а не зі стану майстра:
# організатор може перемкнути його, поки людина заповнює анкету, і кожен
# наступний крок має йти вже за новим режимом.

async def _delivery(state: FSMContext) -> str:
    data = await state.get_data()
    return await repo.game_delivery(data.get("game_id") or 0)


def _missing_step(data: dict):
    """Якого поля доставки бракує анкеті команди «поштою»: (стан, питання) або None."""
    if not data.get("phone"):
        return FormFill.phone, texts.FORM_MISSING_DELIVERY
    if not data.get("address"):
        return FormFill.address, texts.FORM_MISSING_ADDRESS
    return None


async def _ask_missing_or_summary(message: Message, state: FSMContext) -> None:
    """Команда «поштою», а анкеті бракує телефону/адреси — питаємо лише їх,
    потім підсумок. У команді «особисто» або з повною анкетою — одразу підсумок."""
    data = await state.get_data()
    step = _missing_step(data) if await _delivery(state) == "post" else None
    if step is None:
        await state.update_data(fill_missing=False)
        await state.set_state(FormFill.confirm)
        await _show_summary(message, state)
        return
    next_state, question = step
    if data.get("fill_missing"):
        # про «бракує» вже сказали — далі коротко, без повтору вступу
        question = texts.FORM_ASK_ADDRESS if next_state == FormFill.address else texts.FORM_ASK_PHONE
    await state.update_data(fill_missing=True, fix=False)
    await state.set_state(next_state)
    sent = await message.answer(question)
    await _push_trash(state, sent.message_id)


async def _show_summary(message: Message, state: FSMContext) -> None:
    """Підсумок завжди один: попередній (якщо був) — у кошик."""
    delivery = await _delivery(state)
    data = await state.get_data()
    await _push_trash(state, data.get("summary_msg_id"))
    text, markup = await _summary(message.chat.id, data, delivery)
    sent = await message.answer(text, reply_markup=markup)
    await state.update_data(summary_msg_id=sent.message_id)


async def _summary(
    user_id: int, data: dict, delivery: str
) -> tuple[str, InlineKeyboardMarkup]:
    """Звірка. Без @ніка показувати нічого — кажемо це прямо й не пропонуємо змінити вибір."""
    has_username = await _has_username(user_id)
    asked = data.get("show_username") is not None
    return (
        texts.form_summary(data, delivery, has_username),
        kb.form_confirm_kb(delivery, has_username and asked),
    )


# ------------------------------------------------------------------ показ @ніка

async def _has_username(user_id: int) -> bool:
    user = await repo.get_user(user_id)
    return bool(user and user["username"])


async def _must_ask_username(user_id: int, data: dict) -> bool:
    """Ще не питали, чи показувати @нік, — і є що показувати."""
    return data.get("show_username") is None and await _has_username(user_id)


async def _ask_username(message: Message, state: FSMContext) -> None:
    await state.set_state(FormFill.show_username)
    sent = await message.answer(
        texts.form_ask_show_username(await _delivery(state)),
        reply_markup=kb.show_username_kb(),
    )
    await _push_trash(state, sent.message_id)


def _question(state_name: str | None, delivery: str) -> str:
    return {
        FormFill.full_name.state: texts.form_start(delivery),
        FormFill.phone.state: texts.FORM_ASK_PHONE,
        FormFill.address.state: texts.FORM_ASK_ADDRESS,
        FormFill.allergies.state: texts.form_ask_allergies(delivery),
        FormFill.wishes.state: texts.FORM_ASK_WISHES,
        FormFill.show_username.state: texts.form_ask_show_username(delivery),
        FormFill.confirm.state: "Підтверди анкету кнопками вище 🙂",
    }.get(state_name, texts.form_start(delivery))


# ------------------------------------------------------------------ guard: команди посеред анкети

_FILL_STATES = StateFilter(
    FormFill.full_name, FormFill.phone, FormFill.address,
    FormFill.allergies, FormFill.wishes, FormFill.show_username, FormFill.confirm,
)


@router.message(
    _FILL_STATES,
    F.text.startswith("/") | F.text.in_(kb.MENU_BUTTONS),
)
async def form_interrupted(message: Message, state: FSMContext) -> None:
    if (message.text or "").strip() == "/cancel":
        data = await state.get_data()
        await state.clear()
        await message.answer(texts.CANCELLED, reply_markup=kb.main_menu())
        await _burn_trash(message.bot, message.chat.id, data)
        return
    current = await state.get_state()
    await state.update_data(paused_from=current)
    await state.set_state(FormFill.paused)
    sent = await message.answer(texts.FORM_PAUSED, reply_markup=kb.form_paused_kb())
    await _push_trash(state, message.message_id, sent.message_id)


@router.callback_query(FormFill.paused, kb.FormCb.filter(F.act == "resume"))
async def form_resume(cb: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    paused_from = data.get("paused_from") or FormFill.full_name.state
    await state.set_state(paused_from)
    if paused_from == FormFill.confirm.state and "full_name" not in data:
        # пауза сталася на пропозиції «взяти минулу анкету» — полів у стані ще
        # немає, підсумок показати нічим; повторюємо саму пропозицію
        latest = await repo.latest_form(cb.from_user.id)
        delivery = await _delivery(state)
        if latest is not None:
            await cb.message.answer(
                texts.form_reuse_offer(dict(latest), delivery), reply_markup=kb.form_reuse_kb()
            )
        else:
            await state.set_state(FormFill.full_name)
            sent = await cb.message.answer(texts.form_start(delivery))
            await _push_trash(state, sent.message_id)
    elif paused_from == FormFill.confirm.state:
        await _show_summary(cb.message, state)
    else:
        sent = await cb.message.answer(
            _question(paused_from, await _delivery(state)), reply_markup=_quick_kb(paused_from)
        )
        await _push_trash(state, sent.message_id)
    await cb.answer()


@router.callback_query(FormFill.paused, kb.FormCb.filter(F.act == "abort"))
async def form_abort(cb: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    await cb.message.answer(texts.CANCELLED, reply_markup=kb.main_menu())
    await cb.answer()
    await _burn_trash(cb.message.bot, cb.message.chat.id, data)


@router.callback_query(kb.FormCb.filter(F.act.in_({"resume", "abort"})))
async def form_pause_button_stale(
    cb: CallbackQuery, callback_data: kb.FormCb, state: FSMContext
) -> None:
    """Кнопки паузи, коли паузи вже немає.

    /start, посилання-запрошення чи збереження анкети стирають стан, а кнопки
    лишаються в чаті. Без цього обробника натискання ніхто не ловить
    (бойовий журнал, 15.12.2026). Реєструється після обробників з FormFill.paused,
    тож живу паузу обслуговують вони.
    """
    await _drop_quick_button(cb)
    if await state.get_state() is not None:
        # людина вже в іншому майстрі чи заповнює анкету — його не ламаємо
        await cb.answer(texts.FORM_PAUSE_BUTTON_STALE, show_alert=True)
        return
    if callback_data.act == "resume":
        await _open_form_entry(cb.message, state, cb.from_user.id)
    else:
        await cb.message.answer(texts.CANCELLED, reply_markup=kb.main_menu())
    await cb.answer()


# ------------------------------------------------------------------ вхідні точки

def _form_fields(form) -> dict:
    return {
        "full_name": form["full_name"],
        "phone": form["phone"],
        "address": form["address"],
        "allergies": form["allergies"],
        "wishes": form["wishes"],
        "show_username": form["show_username"],
    }


async def _start_fill(message: Message, state: FSMContext, game_id: int) -> None:
    """Починає заповнення: спершу пропонує минулу анкету, якщо є."""
    latest = await repo.latest_form(message.chat.id)
    delivery = await repo.game_delivery(game_id)
    await state.set_state(FormFill.full_name)
    await state.update_data(game_id=game_id, delivery=delivery)
    if latest is not None:
        await state.set_state(FormFill.confirm)  # рішення reuse приймається inline
        await state.update_data(reuse_offer=True)
        await message.answer(
            texts.form_reuse_offer(dict(latest), delivery), reply_markup=kb.form_reuse_kb()
        )
    else:
        sent = await message.answer(texts.form_start(delivery))
        await _push_trash(state, sent.message_id)


async def _open_form_entry(message: Message, state: FSMContext, user_id: int) -> None:
    """«📝 Моя анкета» / /mydata: показати або почати заповнення.

    user_id — окремо від message: з кнопки message належить боту.
    """
    open_games = await repo.open_games_of_user(user_id)
    if not open_games:
        drawn = await repo.drawn_player_games_of_user(user_id)
        for g in drawn:
            form = await repo.get_form(g["game_id"], user_id)
            if form:
                delivery = await repo.game_delivery(g["game_id"])
                await message.answer(texts.mydata(dict(form), delivery))
                await message.answer(texts.FORM_LOCKED_AFTER_DRAW)
                return
        await message.answer(texts.NO_ACTIVE_FORM_GAME)
        return
    if len(open_games) > 1:
        await message.answer(
            "У тебе кілька ігор з відкритою реєстрацією. Для якої команди анкета?",
            reply_markup=kb.form_game_pick_kb(open_games),
        )
        return
    game_id = open_games[0]["game_id"]
    form = await repo.get_form(game_id, user_id)
    if form:
        delivery = await repo.game_delivery(game_id)
        await message.answer(
            texts.mydata(dict(form), delivery), reply_markup=kb.mydata_kb(game_id)
        )
    else:
        await _start_fill(message, state, game_id)


@router.message(F.text == kb.BTN_MY_FORM)
@router.message(Command("mydata"))
async def my_form(message: Message, state: FSMContext) -> None:
    await _open_form_entry(message, state, message.from_user.id)


@router.callback_query(kb.FormCb.filter(F.act == "pickgame"))
async def pick_game(cb: CallbackQuery, callback_data: kb.FormCb, state: FSMContext) -> None:
    game = await repo.get_game(callback_data.game_id)
    if game is None or game["status"] != "registration":
        await cb.answer(texts.FORM_LOCKED_AFTER_DRAW, show_alert=True)
        return
    players = await repo.game_players_list(game["id"])
    if not any(p["user_id"] == cb.from_user.id for p in players):
        await cb.answer("Ти не в цій грі 🤔", show_alert=True)  # підроблений game_id
        return
    form = await repo.get_form(game["id"], cb.from_user.id)
    if form:
        delivery = await repo.game_delivery(game["id"])
        await cb.message.answer(
            texts.mydata(dict(form), delivery), reply_markup=kb.mydata_kb(game["id"])
        )
    else:
        await _start_fill(cb.message, state, game["id"])
    await cb.answer()


@router.callback_query(kb.FormCb.filter(F.act.in_({"fill", "edit"})))
async def fill_or_edit(cb: CallbackQuery, callback_data: kb.FormCb, state: FSMContext) -> None:
    game = await repo.get_game(callback_data.game_id)
    if game is None or game["status"] != "registration":
        await cb.answer(texts.FORM_LOCKED_AFTER_DRAW, show_alert=True)
        return
    players = await repo.game_players_list(game["id"])
    if not any(p["user_id"] == cb.from_user.id for p in players):
        await cb.answer("Ти не в цій грі 🤔", show_alert=True)
        return
    if callback_data.act == "edit":
        form = await repo.get_form(game["id"], cb.from_user.id)
        delivery = await repo.game_delivery(game["id"])
        if form is not None:
            # редагування — це підсумок із кнопками полів, а не майстер наново;
            # якщо команду перемкнули на «поштою» — спершу доповнити телефон/адресу
            await state.update_data(
                game_id=game["id"], delivery=delivery, **_form_fields(form)
            )
            await _ask_missing_or_summary(cb.message, state)
        else:
            await state.set_state(FormFill.full_name)
            await state.update_data(game_id=game["id"], delivery=delivery)
            sent = await cb.message.answer(texts.form_start(delivery))
            await _push_trash(state, sent.message_id)
    else:
        await _start_fill(cb.message, state, game["id"])
    await cb.answer()


@router.callback_query(FormFill.confirm, kb.FormCb.filter(F.act == "reuse"))
async def form_reuse(cb: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("reuse_offer"):
        # кнопка зі старої пропозиції, а людина вже на звірці — не підміняємо
        # її чернетку минулою анкетою і не стираємо
        await cb.answer(texts.FORM_PAUSE_BUTTON_STALE, show_alert=True)
        return
    latest = await repo.latest_form(cb.from_user.id)
    game = await repo.get_game(data.get("game_id", 0))
    if latest is None or game is None or game["status"] != "registration":
        await state.clear()
        await cb.answer(texts.ERROR, show_alert=True)
        return
    delivery = await _delivery(state)
    fields = _form_fields(latest)
    if delivery == "post" and _missing_step(fields) is not None:
        # минула анкета з команди «особисто» — бракує телефону/адреси, доповнюємо
        await state.update_data(reuse_offer=False, **fields)
        await _push_trash(state, cb.message.message_id)
        await cb.answer()
        await _ask_missing_or_summary(cb.message, state)
        return
    if delivery == "hand":
        fields.update(phone="", address="")  # особисто — телефон і адреса не потрібні
    if await _must_ask_username(cb.from_user.id, fields):
        # минула анкета старша за питання про @нік — спершу свідома відповідь
        await state.update_data(reuse_offer=False, **fields)
        await _drop_quick_button(cb)
        await _push_trash(state, cb.message.message_id)
        await _ask_username(cb.message, state)
        await cb.answer()
        return
    await repo.upsert_form(game["id"], cb.from_user.id, fields)
    await state.clear()
    log.info("Анкета користувача %s скопійована в гру %s", cb.from_user.id, game["id"])
    await cb.message.edit_text(texts.FORM_SAVED)
    await cb.answer()
    await _burn_trash(cb.message.bot, cb.message.chat.id, data, keep=cb.message.message_id)


@router.callback_query(FormFill.confirm, kb.FormCb.filter(F.act == "refill"))
async def form_reuse_decline(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(FormFill.full_name)
    await cb.message.edit_text(texts.form_start(await _delivery(state)))
    # пропозиція стала першим питанням майстра — приберемо її після збереження
    await _push_trash(state, cb.message.message_id)
    await cb.answer()


@router.callback_query(FormFill.confirm, kb.FormCb.filter(F.act == "tweak"))
async def form_reuse_tweak(cb: CallbackQuery, state: FSMContext) -> None:
    """Минула анкета майже ок — переносимо її в чернетку і даємо правити поля."""
    if not (await state.get_data()).get("reuse_offer"):
        await cb.answer(texts.FORM_PAUSE_BUTTON_STALE, show_alert=True)  # як у form_reuse
        return
    latest = await repo.latest_form(cb.from_user.id)
    if latest is None:
        await state.clear()
        await cb.answer(texts.ERROR, show_alert=True)
        return
    await state.update_data(reuse_offer=False, **_form_fields(latest))
    delivery = await _delivery(state)
    text, markup = await _summary(cb.from_user.id, await state.get_data(), delivery)
    await cb.message.edit_text(text, reply_markup=markup)
    await state.update_data(summary_msg_id=cb.message.message_id)
    await cb.answer()


# ------------------------------------------------------------------ виправлення одного поля

_FIX_TARGETS = {
    "fix_full_name": (FormFill.full_name, "full_name"),
    "fix_phone": (FormFill.phone, "phone"),
    "fix_address": (FormFill.address, "address"),
    "fix_allergies": (FormFill.allergies, "allergies"),
    "fix_wishes": (FormFill.wishes, "wishes"),
    "fix_username": (FormFill.show_username, "show_username"),
}


@router.callback_query(
    StateFilter(FormFill.confirm, FormFill.phone, FormFill.address),
    kb.FormCb.filter(F.act.in_(set(_FIX_TARGETS))),
)
async def form_fix_field(cb: CallbackQuery, callback_data: kb.FormCb, state: FSMContext) -> None:
    data = await state.get_data()
    if "full_name" not in data:  # полів ще немає (пропозиція минулої анкети) — кнопка стара
        await cb.answer(texts.FORM_PAUSE_BUTTON_STALE, show_alert=True)
        return
    if await state.get_state() != FormFill.confirm.state and not data.get("fill_missing"):
        # кнопки звірки посеред звичайного заповнення — не перескакуємо кроки
        await cb.answer(texts.FORM_PAUSE_BUTTON_STALE, show_alert=True)
        return
    # інакше бот доповнює телефон/адресу після перемикання на «поштою», а людина
    # тисне «✏️ Телефон» на звірці вище — природна дія, хай працює
    target_state, field = _FIX_TARGETS[callback_data.act]
    if field in ("phone", "address") and await _delivery(state) == "hand":
        # звірка ще «поштою», а команду вже перемкнули — показуємо актуальну
        await cb.answer(texts.FORM_FIX_NO_DELIVERY_HAND, show_alert=True)
        await state.set_state(FormFill.confirm)
        await _show_summary(cb.message, state)
        return
    await state.update_data(fix=True, summary_msg_id=cb.message.message_id)
    await state.set_state(target_state)
    prompt = texts.FORM_FIX_PROMPTS[field]
    if field == "full_name" and await _delivery(state) == "hand":
        prompt = texts.FORM_FIX_NAME_HAND  # «особисто» — ім'я, а не ПІБ
    sent = await cb.message.answer(prompt, reply_markup=_quick_kb(target_state.state))
    await _push_trash(state, sent.message_id)
    await cb.answer()


# кроки, де замість набору тексту є кнопка-відповідь
_QUICK_KB = {
    FormFill.allergies.state: kb.quick_allergies_kb,
    FormFill.wishes.state: kb.quick_wishes_kb,
    FormFill.show_username.state: kb.show_username_kb,
}


def _quick_kb(state_name: str | None):
    factory = _QUICK_KB.get(state_name)
    return factory() if factory else None


async def _advance(message: Message, state: FSMContext, next_state, question: str) -> None:
    """Наступний крок майстра — або назад до підсумку, якщо виправляли одне поле."""
    data = await state.get_data()
    if data.get("fill_missing"):
        await _ask_missing_or_summary(message, state)  # доповнюємо лише відсутнє
    elif data.get("fix"):
        await state.update_data(fix=False)
        await state.set_state(FormFill.confirm)
        await _show_summary(message, state)
    else:
        await state.set_state(next_state)
        sent = await message.answer(question, reply_markup=_quick_kb(next_state.state))
        await _push_trash(state, sent.message_id)


# ------------------------------------------------------------------ кроки

def _clean_text(message: Message, limit: int) -> tuple[str | None, str | None]:
    """(значення, текст помилки)."""
    text = (message.text or "").strip()
    if not text:
        return None, texts.FORM_TEXT_ONLY
    if len(text) > limit:
        return None, texts.form_too_long(limit)
    if validators.has_forbidden_scheme(text):
        return None, texts.FORM_BAD_LINK
    return text, None


async def _step_input(message: Message, state: FSMContext, limit: int) -> str | None:
    """Спільне для кроків: відповідь і можлива помилка — одразу в кошик."""
    await _push_trash(state, message.message_id)
    value, error = _clean_text(message, limit)
    if error:
        sent = await message.answer(error)
        await _push_trash(state, sent.message_id)
        return None
    return value


@router.message(FormFill.full_name, F.text)
async def step_full_name(message: Message, state: FSMContext) -> None:
    value = await _step_input(message, state, validators.MAX_FULL_NAME)
    if value is None:
        return
    await state.update_data(full_name=value)
    if await _delivery(state) == "hand":
        await _advance(message, state, FormFill.allergies, texts.FORM_ASK_ALLERGIES_HAND)
    else:
        await _advance(message, state, FormFill.phone, texts.FORM_ASK_PHONE)


async def _skip_delivery_step(message: Message, state: FSMContext) -> bool:
    """Людина на кроці телефону чи адреси, а команду тим часом перемкнули на
    «особисто». Її відповідь на старе питання вже не потрібна (і може не пройти
    перевірку номера — тоді людина застрягла б): кажемо про перемикання й ідемо
    далі. True — крок оброблено тут."""
    if await _delivery(state) != "hand":
        return False
    await _push_trash(state, message.message_id)
    data = await state.update_data(phone="", address="")
    if data.get("fix") or data.get("fill_missing"):  # прийшли зі звірки — туди й назад
        await state.update_data(fix=False, fill_missing=False)
        await state.set_state(FormFill.confirm)
        await _show_summary(message, state)
        return True
    await state.set_state(FormFill.allergies)
    sent = await message.answer(
        texts.FORM_SWITCHED_TO_HAND, reply_markup=_quick_kb(FormFill.allergies.state)
    )
    await _push_trash(state, sent.message_id)
    return True


@router.message(FormFill.phone, F.text)
async def step_phone(message: Message, state: FSMContext) -> None:
    if await _skip_delivery_step(message, state):
        return
    await _push_trash(state, message.message_id)
    ok, phone = validators.normalize_phone(message.text or "")
    if not ok:
        sent = await message.answer(texts.FORM_BAD_PHONE)
        await _push_trash(state, sent.message_id)
        return
    await state.update_data(phone=phone)
    await _advance(message, state, FormFill.address, texts.FORM_ASK_ADDRESS)


@router.message(FormFill.address, F.text)
async def step_address(message: Message, state: FSMContext) -> None:
    if await _skip_delivery_step(message, state):
        return
    value = await _step_input(message, state, validators.MAX_ADDRESS)
    if value is None:
        return
    await state.update_data(address=value)
    await _advance(message, state, FormFill.allergies, texts.FORM_ASK_ALLERGIES)


@router.message(FormFill.allergies, F.text)
async def step_allergies(message: Message, state: FSMContext) -> None:
    value = await _step_input(message, state, validators.MAX_ALLERGIES)
    if value is None:
        return
    await _save_allergies(message, state, value)


@router.callback_query(FormFill.allergies, kb.FormCb.filter(F.act == "q_allergies"))
async def quick_allergies(cb: CallbackQuery, state: FSMContext) -> None:
    await _drop_quick_button(cb)
    await _save_allergies(cb.message, state, texts.QUICK_NONE)
    await cb.answer()


async def _save_allergies(message: Message, state: FSMContext, value: str) -> None:
    data = await state.update_data(allergies=value)
    # «Майже все» — лише якщо після побажань ще спитаємо про @нік
    question = (
        texts.FORM_ASK_WISHES if await _must_ask_username(message.chat.id, data)
        else texts.FORM_ASK_WISHES_LAST
    )
    await _advance(message, state, FormFill.wishes, question)


@router.message(FormFill.wishes, F.text)
async def step_wishes(message: Message, state: FSMContext) -> None:
    value = await _step_input(message, state, validators.MAX_WISHES)
    if value is None:
        return
    await _save_wishes(message, state, value)


@router.callback_query(FormFill.wishes, kb.FormCb.filter(F.act == "q_wishes"))
async def quick_wishes(cb: CallbackQuery, state: FSMContext) -> None:
    await _drop_quick_button(cb)
    await _save_wishes(cb.message, state, texts.QUICK_NONE)
    await cb.answer()


async def _save_wishes(message: Message, state: FSMContext, value: str) -> None:
    data = await state.update_data(wishes=value)
    if not data.get("fix") and await _must_ask_username(message.chat.id, data):
        await _ask_username(message, state)
        return
    await _to_summary(message, state)


async def _to_summary(message: Message, state: FSMContext) -> None:
    await state.update_data(fix=False)
    await state.set_state(FormFill.confirm)
    await _show_summary(message, state)


@router.callback_query(FormFill.show_username, kb.FormCb.filter(F.act.in_({"u_show", "u_hide"})))
async def choose_show_username(
    cb: CallbackQuery, callback_data: kb.FormCb, state: FSMContext
) -> None:
    await _drop_quick_button(cb)
    await state.update_data(show_username=int(callback_data.act == "u_show"))
    await _to_summary(cb.message, state)
    await cb.answer()


@router.message(FormFill.show_username)
async def show_username_needs_button(message: Message, state: FSMContext) -> None:
    sent = await message.answer(texts.FORM_USE_BUTTONS, reply_markup=kb.show_username_kb())
    await _push_trash(state, message.message_id, sent.message_id)


async def _drop_quick_button(cb: CallbackQuery) -> None:
    """Прибрати кнопку з питання, щоб її не натиснули вдруге."""
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass  # повідомлення вже змінене/видалене — не страшно


@router.callback_query(FormFill.confirm, kb.FormCb.filter(F.act == "save"))
async def form_save(cb: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    required = ("game_id", "full_name", "allergies", "wishes")
    if any(k not in data for k in required):
        # полів ще немає — на екрані пропозиція минулої анкети, а «Все вірно»
        # натиснули під старою звіркою; пропозицію не стираємо
        await cb.answer(texts.FORM_PAUSE_BUTTON_STALE, show_alert=True)
        return
    game = await repo.get_game(data["game_id"])
    if game is None or game["status"] != "registration":
        await state.clear()
        await cb.answer(texts.FORM_LOCKED_AFTER_DRAW, show_alert=True)
        return
    # режим беремо свіжий: організатор міг перемкнути, поки людина заповнювала
    delivery = await repo.game_delivery(game["id"])
    await state.update_data(delivery=delivery)
    if delivery == "post" and _missing_step(data) is not None:
        await cb.answer()
        await _ask_missing_or_summary(cb.message, state)
        return
    if delivery == "hand":
        # особисто — телефон і адресу не зберігаємо (навіть якщо лишились з минулого)
        data = {**data, "phone": "", "address": ""}
    if await _must_ask_username(cb.from_user.id, data):
        # анкета зі старих часів (правка або «виправлю пару полів») — питаємо перед збереженням
        await _ask_username(cb.message, state)
        await cb.answer()
        return
    await repo.upsert_form(game["id"], cb.from_user.id, data)
    await state.clear()
    log.info("Анкета користувача %s збережена для гри %s", cb.from_user.id, game["id"])
    await cb.message.edit_text(texts.FORM_SAVED)
    await cb.answer()
    # в чаті лишається тільки це повідомлення — чернетки прибираємо
    await _burn_trash(cb.message.bot, cb.message.chat.id, data, keep=cb.message.message_id)


@router.callback_query(FormFill.confirm, kb.FormCb.filter(F.act == "restart"))
async def form_restart(cb: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    # старий підсумок стає першим питанням — його теж приберемо після збереження
    delivery = await _delivery(state)
    await state.set_data({
        "game_id": data.get("game_id"),
        "delivery": delivery,
        "trash": list(data.get("trash", [])) + [cb.message.message_id],
    })
    await state.set_state(FormFill.full_name)
    await cb.message.edit_text(texts.form_restart(delivery))
    await cb.answer()


# не-текст на будь-якому кроці анкети
@router.message(StateFilter(
    FormFill.full_name, FormFill.phone, FormFill.address,
    FormFill.allergies, FormFill.wishes,
))
async def step_not_text(message: Message, state: FSMContext) -> None:
    sent = await message.answer(texts.FORM_TEXT_ONLY)
    await _push_trash(state, message.message_id, sent.message_id)
