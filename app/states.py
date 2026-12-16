"""FSM-стани майстрів."""

from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup


class CreateTeam(StatesGroup):
    name = State()
    kind = State()          # постійна / одноразова (inline)
    delivery = State()      # поштою / особисто (inline)


class EnterCode(StatesGroup):
    code = State()


class FormFill(StatesGroup):
    full_name = State()
    phone = State()
    address = State()
    allergies = State()
    wishes = State()
    show_username = State()  # чи бачитиме дарувальник @нік (лише кнопками)
    confirm = State()       # підсумок, рішення inline-кнопками
    paused = State()        # анкета на паузі після сторонньої команди


class AddMember(StatesGroup):
    username = State()


class ReportReason(StatesGroup):
    reason = State()


class BanReason(StatesGroup):
    reason = State()


class FeedbackText(StatesGroup):
    text = State()


class AdminReply(StatesGroup):
    """Відповідь адміна автору звернення."""
    text = State()


class UserReply(StatesGroup):
    """Відповідь автора звернення адміну."""
    text = State()


class Broadcast(StatesGroup):
    """Майстер розсилки оголошення (адмін)."""
    text = State()
    choose = State()   # прев'ю показано, чекаємо «зараз» / «запланувати»
    when = State()     # дата й час за Києвом
    confirm = State()


async def form_in_progress(state: FSMContext) -> bool:
    """Незавершена анкета (зокрема на паузі). Інлайн-кнопки інших розділів не
    проходять крізь guard анкети, тож не мають ні стирати, ні підміняти її стан."""
    current = await state.get_state()
    return bool(current and current.startswith(f"{FormFill.__name__}:"))
