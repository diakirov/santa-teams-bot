from app.services.validators import (
    ban_reason,
    format_short_name,
    has_forbidden_scheme,
    has_url,
    format_phone,
    normalize_phone,
    parse_member_tokens,
)


def test_phone_plain():
    assert normalize_phone("380671234567") == (True, "380671234567")


def test_phone_formatted():
    assert normalize_phone("+38 (067) 123-45-67") == (True, "380671234567")


def test_phone_without_country_code_gets_38():
    for raw in ("0502223344", "050 222 33 44", "050 222 33-44", "(050) 222-33-44"):
        assert normalize_phone(raw) == (True, "380502223344"), raw


def test_phone_any_separators():
    for raw in ("380502223344", "380 50 222 33 44", "380 (50) 222 33 44", "050.222.33.44",
                "+38 050 222 33 44", "+380-50-222-33-44", "8 050 222 33 44"):
        assert normalize_phone(raw) == (True, "380502223344"), raw


def test_phone_display_format():
    assert format_phone("380502223344") == "380 50 222 33 44"
    assert format_phone("12345") == "12345"  # дивний старий запис — як є


def test_phone_forgives_a_couple_of_typos():
    for raw in ("066. 555 33 33к", "0665553333є", "066,555,33,33", "066 555 33 33 =", "кв 0665553333",
                "тел 0665553333"):  # рівно 3 — межа
        assert normalize_phone(raw) == (True, "380665553333"), raw


def test_phone_rejects_text_with_digits():
    # випадково вставлений текст: цифри складаються в номер, але це не номер
    for raw in ("лорем іпум3е50пшукхв0осе23=4укх5зіервлижлосф-084ушщкзеовапи",
                "моб 0502223344к", "Замовлення 12345, тел 0502223344"):  # 4+ зайвих
        assert normalize_phone(raw)[0] is False, raw
    assert normalize_phone("x" * 500)[0] is False


def test_phone_rejects_wrong_prefix():
    assert normalize_phone("483333999")[0] is False
    assert normalize_phone("483333999123")[0] is False  # 12 цифр, але не 380


def test_phone_rejects():
    assert normalize_phone("050222334")[0] is False   # 9 цифр
    assert normalize_phone("05022233445")[0] is False  # 11 цифр, не 80…
    assert normalize_phone("79161234567")[0] is False
    assert normalize_phone("телефон")[0] is False
    assert normalize_phone("")[0] is False
    assert normalize_phone("3806712345678")[0] is False  # 13 цифр
    assert normalize_phone("x" * 100)[0] is False  # задовгий сирий рядок


def test_short_name():
    assert format_short_name("Тестенко Тест Тестович") == "Тестенко Т."
    assert format_short_name("Тестенко") == "Тестенко"
    assert format_short_name("Тестенко Тест-Марія") == "Тестенко Т."
    assert format_short_name("") == ""


def test_ban_reason_length():
    assert ban_reason("123456789") is None            # 9 символів — мало
    assert ban_reason("спам у чаті") == "спам у чаті"  # 11 — ок
    assert ban_reason("x" * 501) is None               # задовга


def test_ban_reason_rejects_filler():
    assert ban_reason("++++++++++") is None
    assert ban_reason("аааааааааааа") is None
    assert ban_reason("+-+-+-+-+-+-") is None


def test_ban_reason_normalizes_whitespace():
    assert ban_reason("  спам   у\n чаті  ") == "спам у чаті"
    # пробілами до 10 символів не дотягнути
    assert ban_reason("аб   вг    д") is None


def test_parse_member_tokens_formats():
    assert parse_member_tokens("@test_vasya") == ["test_vasya"]
    assert parse_member_tokens("test_vasya, @test_petya;  123456") == ["test_vasya", "test_petya", "123456"]
    assert parse_member_tokens("@a\n@b\n@c") == ["a", "b", "c"]
    assert parse_member_tokens("@a @b @c") == ["a", "b", "c"]


def test_parse_member_tokens_dedupes_case_insensitive():
    assert parse_member_tokens("@Test_vasya, test_vasya, @TEST_VASYA") == ["Test_vasya"]


def test_parse_member_tokens_empty():
    assert parse_member_tokens("") == []
    assert parse_member_tokens(" , ;\n ") == []


def test_urls():
    assert has_url("хочу оце https://rozetka.com.ua/item") is True
    assert has_url("без посилань") is False
    assert has_forbidden_scheme("javascript://alert(1)") is True
    assert has_forbidden_scheme("tg://resolve?domain=x") is True
    assert has_forbidden_scheme("https://ok.com і текст") is False
    assert has_forbidden_scheme("звичайний текст 10:30") is False
