"""Тексти бота — справжні речення, а не заглушки.

Тести сценаріїв звіряють відповідь бота з константою з texts.py, тож якщо
константа випадково стане заглушкою («x»), вони цього не помітять: бот і тест
скажуть те саме. Цей тест дивиться на самі тексти."""

from app import texts


# свідомо короткі: значення, які кнопки записують в анкету, а не тексти бота
SHORT_ON_PURPOSE = {"QUICK_NONE"}


def _constants() -> dict[str, str]:
    return {
        name: value for name, value in vars(texts).items()
        if name.isupper() and isinstance(value, str) and name not in SHORT_ON_PURPOSE
    }


def test_no_text_constant_is_a_placeholder():
    short = {name: value for name, value in _constants().items() if len(value.strip()) < 8}
    assert short == {}


def test_stale_button_texts_say_what_happened():
    assert "не діє" in texts.STALE_BUTTON
    assert "нічого не збережено" in texts.STALE_FORM_BUTTON
    assert "продовжуй" in texts.FORM_PAUSE_BUTTON_STALE
    assert "заверши анкету" in texts.FORM_BUSY
