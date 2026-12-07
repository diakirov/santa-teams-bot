"""Валідація і нормалізація введеного користувачами."""

import re

# ліміти довжин полів (символів)
MAX_FULL_NAME = 100
MAX_PHONE_RAW = 32
MAX_ADDRESS = 300
MAX_ALLERGIES = 500
MAX_WISHES = 1000
MAX_TEAM_NAME = 64
MAX_REPORT_REASON = 500
MIN_BAN_REASON = 10
MAX_BAN_REASON = 500
MAX_FEEDBACK = 1000
MAX_BATCH_ADD = 50  # скільки людей можна додати одним повідомленням

_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_BAD_SCHEME_RE = re.compile(r"\b(?!https?:)[a-z][a-z0-9+.-]{1,20}://", re.IGNORECASE)


_PHONE_SEPARATORS = set(" \t+()-.,/")
PHONE_MAX_STRAY = 3  # випадкові символи («к», «є», «=») — прощаємо, але не більше


def normalize_phone(raw: str) -> tuple[bool, str]:
    """Український номер у будь-якому звичному вигляді → 380XXXXXXXXX (12 цифр).

    Розділювачі (пробіли, дужки, дефіси, плюс, крапки, коми) відкидаються,
    до PHONE_MAX_STRAY випадкових символів («066. 555 33 33к») прощається —
    людина однаково побачить записаний номер у підсумку анкети. Бракуючий код
    країни дописується:
    "+38 (067) 123-45-67" → "380671234567"
    "067 123 45 67"       → "380671234567"   (0XXXXXXXXX → +38)
    "8 067 123 45 67"     → "380671234567"   (старий формат 80XXXXXXXXX → +3)
    У БД зберігаються лише цифри; для показу — format_phone.
    """
    if len(raw) > MAX_PHONE_RAW:
        return False, ""
    stray = sum(1 for ch in raw if not ch.isdigit() and ch not in _PHONE_SEPARATORS)
    if stray > PHONE_MAX_STRAY:
        # це вже текст із цифрами (вставка з буфера тощо), а не номер з одруківкою
        return False, ""
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) == 10 and digits.startswith("0"):
        digits = "38" + digits
    elif len(digits) == 11 and digits.startswith("80"):
        digits = "3" + digits
    if len(digits) == 12 and digits.startswith("380"):
        return True, digits
    return False, digits


def format_phone(phone: str) -> str:
    """380502223344 → «380 50 222 33 44». Інше (старі/дивні записи) — як є."""
    if len(phone) == 12 and phone.isdigit() and phone.startswith("380"):
        return f"{phone[:3]} {phone[3:5]} {phone[5:8]} {phone[8:10]} {phone[10:]}"
    return phone


def has_url(text: str) -> bool:
    return bool(_URL_RE.search(text))


def has_forbidden_scheme(text: str) -> bool:
    """Посилання дозволені лише http/https — javascript:, tg:, ftp: тощо відхиляємо."""
    return bool(_BAD_SCHEME_RE.search(text))


def ban_reason(raw: str) -> str | None:
    """Причина бану: обовʼязкова, змістовна. Повертає нормалізований текст або None.

    Відсіює закороткі рядки і «відписки» на кшталт `++++++++++`.
    """
    reason = " ".join(raw.split())
    if not (MIN_BAN_REASON <= len(reason) <= MAX_BAN_REASON):
        return None
    if len(set(reason.replace(" ", ""))) < 3:
        return None
    return reason


def parse_member_tokens(text: str) -> list[str]:
    """Список @username / числових id: через кому, крапку з комою, пробіли чи рядки.

    Дублікати (без регістру) прибираються, порядок зберігається.
    """
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in re.split(r"[,;\s]+", text):
        token = raw.strip().lstrip("@")
        if not token:
            continue
        key = token.lower()
        if key in seen:
            continue
        seen.add(key)
        tokens.append(token)
    return tokens


def format_short_name(full_name: str) -> str:
    """"Петренко Іван Миколайович" → "Петренко І."."""
    parts = full_name.split()
    if not parts:
        return full_name
    if len(parts) == 1:
        return parts[0]
    return f"{parts[0]} {parts[1][0]}."
