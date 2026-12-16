"""Розсилка оголошення всім користувачам: майстер адміна, стан, скасування.

Саму відправку робить фонова задача (services/broadcast.py); тут лише запис у БД.
"""

import logging
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.dispatcher.event.bases import SkipHandler
from aiogram.filters import BaseFilter, Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app import keyboards as kb
from app import texts
from app.config import ADMIN_ID
from app.db import repo
from app.services import broadcast as service
from app.services import dates
from app.states import Broadcast, FormFill

log = logging.getLogger(__name__)
router = Router(name="broadcast")

MIN_LEAD = timedelta(minutes=1)  # запланувати можна щонайменше на хвилину вперед


async def _is_admin(user_id: int) -> bool:
    return await repo.effective_role(user_id, ADMIN_ID) == "admin"


class _AdminOnly(BaseFilter):
    async def __call__(self, event: Message | CallbackQuery) -> bool:
        return await _is_admin(event.from_user.id)


admin_only = _AdminOnly()


def _snippet(text: str, limit: int = 80) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


async def _card(bid: int):
    """(текст, клавіатура) картки стану розсилки або None, якщо її немає."""
    b = await repo.get_broadcast(bid)
    if b is None:
        return None
    text = texts.broadcast_card(
        b["id"], b["status"],
        service.kyiv_label(b["started_at"] or b["start_at"]),
        service.kyiv_label(b["finished_at"]) if b["finished_at"] else None,
        await repo.broadcast_counts(b["id"]),
        await repo.broadcast_audience_count(),
        _snippet(b["text"]),
    )
    return text, kb.broadcast_card_kb(b["id"], b["status"])


def _is_escape(message: Message) -> bool:
    text = (message.text or "").strip()
    return text.startswith("/") or text in kb.MENU_BUTTONS


# ------------------------------------------------------------------ вхід: /broadcast і кнопка в /admin

async def _open(message: Message, state: FSMContext) -> None:
    # спершу стан: активні розсилки й остання завершена — з кнопками
    shown_finished = False
    for b in await repo.recent_broadcasts():
        active = b["status"] in ("scheduled", "running")
        if not active and shown_finished:
            continue
        shown_finished = shown_finished or not active
        card = await _card(b["id"])
        if card:
            await message.answer(card[0], reply_markup=card[1])
    await state.set_state(Broadcast.text)
    await message.answer(texts.BROADCAST_ASK_TEXT)


async def _form_in_progress(state: FSMContext) -> bool:
    """Незавершена анкета (зокрема на паузі): майстер розсилки затер би її чернетку."""
    current = await state.get_state()
    return bool(current and current.startswith(f"{FormFill.__name__}:"))


@router.message(Command("broadcast"), admin_only)
async def cmd_broadcast(message: Message, state: FSMContext) -> None:
    if await _form_in_progress(state):
        await message.answer(texts.BROADCAST_FORM_BUSY)
        return
    await _open(message, state)


@router.callback_query(kb.BcCb.filter(F.act == "start"), admin_only)
async def cb_broadcast(cb: CallbackQuery, state: FSMContext) -> None:
    if await _form_in_progress(state):
        await cb.answer(texts.BROADCAST_FORM_BUSY, show_alert=True)
        return
    await _open(cb.message, state)
    await cb.answer()


# ------------------------------------------------------------------ текст і прев'ю

@router.message(Broadcast.text, F.text)
async def got_text(message: Message, state: FSMContext) -> None:
    if _is_escape(message):
        await state.clear()
        raise SkipHandler
    entities = service.encode_entities(message.entities)
    await message.answer(texts.BROADCAST_PREVIEW_HEADER)
    try:
        # саме так, як піде людям: той самий текст і ті самі entities, без parse_mode
        await message.answer(message.text, entities=service.decode_entities(entities))
    except Exception as e:
        log.warning("Розсилка: прев'ю не надіслалось: %s", e)
        await message.answer(texts.ERROR)
        return
    await state.update_data(bc_text=message.text, bc_entities=entities, bc_start=None)
    await state.set_state(Broadcast.choose)
    await message.answer(
        texts.broadcast_preview_info(await repo.broadcast_audience_count()),
        reply_markup=kb.broadcast_when_kb(),
    )


@router.message(Broadcast.text)
async def got_not_text(message: Message) -> None:
    await message.answer(texts.BROADCAST_TEXT_ONLY)


# ------------------------------------------------------------------ коли

async def _ask_confirm(message: Message, state: FSMContext, start_iso: str | None) -> None:
    await state.update_data(bc_start=start_iso)
    await state.set_state(Broadcast.confirm)
    await message.answer(
        texts.broadcast_confirm(
            await repo.broadcast_audience_count(),
            service.kyiv_label(start_iso) if start_iso else None,
        ),
        reply_markup=kb.broadcast_confirm_kb(),
    )


@router.callback_query(Broadcast.choose, kb.BcCb.filter(F.act == "now"), admin_only)
async def choose_now(cb: CallbackQuery, state: FSMContext) -> None:
    await _ask_confirm(cb.message, state, None)
    await cb.answer()


@router.callback_query(Broadcast.choose, kb.BcCb.filter(F.act == "plan"), admin_only)
async def choose_plan(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Broadcast.when)
    await cb.message.answer(texts.BROADCAST_ASK_WHEN)
    await cb.answer()


@router.callback_query(Broadcast.choose, kb.BcCb.filter(F.act == "retext"), admin_only)
async def choose_retext(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Broadcast.text)
    await cb.message.answer(texts.BROADCAST_ASK_TEXT)
    await cb.answer()


@router.message(Broadcast.when, F.text)
async def got_when(message: Message, state: FSMContext) -> None:
    if _is_escape(message):
        await state.clear()
        raise SkipHandler
    now = datetime.now(timezone.utc)
    start = service.parse_kyiv_time(message.text, now)
    if start is None:
        await message.answer(texts.BROADCAST_BAD_WHEN)
        return
    if start < now + MIN_LEAD:
        await message.answer(texts.BROADCAST_PAST_WHEN)
        return
    await _ask_confirm(message, state, start.strftime(dates.FORMAT))


@router.message(Broadcast.when)
async def got_when_not_text(message: Message) -> None:
    await message.answer(texts.BROADCAST_BAD_WHEN)


@router.callback_query(Broadcast.confirm, kb.BcCb.filter(F.act == "rewhen"), admin_only)
async def confirm_rewhen(cb: CallbackQuery, state: FSMContext) -> None:
    await state.set_state(Broadcast.choose)
    await cb.message.answer(
        texts.broadcast_preview_info(await repo.broadcast_audience_count()),
        reply_markup=kb.broadcast_when_kb(),
    )
    await cb.answer()


@router.callback_query(Broadcast.confirm, kb.BcCb.filter(F.act == "go"), admin_only)
async def confirm_go(cb: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    text = data.get("bc_text")
    if not text:
        await state.clear()
        await cb.answer(texts.BROADCAST_EXPIRED, show_alert=True)
        return
    now = datetime.now(timezone.utc)
    start_iso = data.get("bc_start")
    if start_iso and dates.parse(start_iso) < now:
        # поки підтверджували, запланований час минув — не стартуємо мовчки
        await state.set_state(Broadcast.when)
        await cb.message.answer(texts.BROADCAST_PAST_WHEN)
        await cb.answer()
        return
    await state.clear()
    bid = await repo.create_broadcast(
        text, data.get("bc_entities"), start_iso or now.strftime(dates.FORMAT),
        cb.from_user.id,
    )
    log.info("Розсилка #%s створена адміном %s, старт %s", bid, cb.from_user.id,
             start_iso or "зараз")
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    if start_iso is None:
        service.wake()
    card = await _card(bid)
    await cb.message.answer(card[0], reply_markup=card[1])
    await cb.answer("Готово ✅")


@router.callback_query(kb.BcCb.filter(F.act == "drop"), admin_only)
async def wizard_drop(cb: CallbackQuery, state: FSMContext) -> None:
    if (await state.get_state() or "").startswith("Broadcast:"):
        await state.clear()
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await cb.message.answer(texts.CANCELLED, reply_markup=kb.main_menu())
    await cb.answer()


@router.callback_query(kb.BcCb.filter(F.act.in_({"now", "plan", "retext", "rewhen", "go"})))
async def wizard_stale(cb: CallbackQuery) -> None:
    """Кнопка зі старого кроку майстра (або не адмін)."""
    await cb.answer(texts.BROADCAST_EXPIRED, show_alert=True)


# ------------------------------------------------------------------ стан і скасування

@router.callback_query(kb.BcCb.filter(F.act == "card"), admin_only)
async def show_card(cb: CallbackQuery, callback_data: kb.BcCb) -> None:
    card = await _card(callback_data.bid)
    if card is None:
        await cb.answer(texts.BROADCAST_NOT_ACTIVE, show_alert=True)
        return
    await cb.message.edit_text(card[0], reply_markup=card[1])
    await cb.answer()


@router.callback_query(kb.BcCb.filter(F.act == "show"), admin_only)
async def show_text(cb: CallbackQuery, callback_data: kb.BcCb) -> None:
    b = await repo.get_broadcast(callback_data.bid)
    if b is None:
        await cb.answer(texts.BROADCAST_NOT_ACTIVE, show_alert=True)
        return
    await cb.message.answer(b["text"], entities=service.decode_entities(b["entities"]))
    await cb.answer()


@router.callback_query(kb.BcCb.filter(F.act == "cancel_ask"), admin_only)
async def cancel_ask(cb: CallbackQuery, callback_data: kb.BcCb) -> None:
    b = await repo.get_broadcast(callback_data.bid)
    if b is None or b["status"] not in ("scheduled", "running"):
        await cb.answer(texts.BROADCAST_NOT_ACTIVE, show_alert=True)
        return
    ask = texts.BROADCAST_STOP_ASK if b["status"] == "running" else texts.BROADCAST_CANCEL_ASK
    await cb.message.edit_text(ask.format(id=b["id"]), reply_markup=kb.broadcast_cancel_kb(b["id"]))
    await cb.answer()


@router.callback_query(kb.BcCb.filter(F.act == "cancel_yes"), admin_only)
async def cancel_yes(cb: CallbackQuery, callback_data: kb.BcCb) -> None:
    previous = await repo.cancel_broadcast(callback_data.bid, cb.from_user.id)
    card = await _card(callback_data.bid)
    if previous is None:
        await cb.answer(texts.BROADCAST_NOT_ACTIVE, show_alert=True)
    else:
        log.info("Розсилку #%s скасовано адміном %s (була %s)",
                 callback_data.bid, cb.from_user.id, previous)
        done = texts.BROADCAST_STOPPED if previous == "running" else texts.BROADCAST_CANCELLED
        await cb.answer(done.format(id=callback_data.bid))
    if card:
        await cb.message.edit_text(card[0], reply_markup=card[1])


@router.callback_query(kb.BcCb.filter())
async def not_admin(cb: CallbackQuery) -> None:
    await cb.answer("Ця дія недоступна", show_alert=True)
