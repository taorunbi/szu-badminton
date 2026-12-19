import asyncio

from booking.identity import extract_user_id, resolve_current_user_id
from booking.reserver import is_non_retryable_message
from booking.verifier import parse_existing_row
from config.settings import clean_config_value


def test_placeholder_credentials_are_always_empty():
    assert clean_config_value("你的学号") == ""
    assert clean_config_value("你的统一认证密码") == ""
    assert clean_config_value("你的姓名") == ""


def test_extract_user_id_prefers_ten_digits_and_ignores_date():
    assert extract_user_id("日期 20260917 当前用户 2023123456") == "2023123456"


def test_configured_id_is_used_only_as_safe_fallback():
    assert extract_user_id("没有身份标记", "2023123456") == "2023123456"
    assert extract_user_id("没有身份标记", "你的学号") == ""


def test_identity_mismatch_is_not_retried():
    assert is_non_retryable_message("本次操作的预约人学工号不是当前登录人")


class _Logger:
    def info(self, *_args):
        pass

    def warning(self, *_args):
        pass


class _BodyLocator:
    async def inner_text(self, timeout):
        return "预约日期 20260917 当前用户 2023123456"


class _Page:
    def __init__(self, evaluate_fails=False):
        self.evaluate_fails = evaluate_fails

    async def evaluate(self, expression):
        assert "values.join" not in expression
        if self.evaluate_fails:
            raise RuntimeError("script blocked")
        return {"structured": ["2023123456"], "body": ""}

    def locator(self, selector):
        assert selector == "body"
        return _BodyLocator()


def test_resolve_identity_uses_structured_array_without_invalid_js_join():
    assert asyncio.run(resolve_current_user_id(_Page(), "", _Logger())) == "2023123456"


def test_resolve_identity_falls_back_to_dom_text():
    assert asyncio.run(resolve_current_user_id(_Page(evaluate_fails=True), "", _Logger())) == "2023123456"


def test_existing_active_order_is_detected_for_restart_safety():
    row = "202609161955420263 2026-09-17 13:00 14:00 羽毛球场B6 未支付"
    parsed = parse_existing_row(row, "2026-09-17", ("12:00-13:00", "13:00-14:00"))
    assert parsed[:4] == ("13:00-14:00", "B6", "未支付", "202609161955420263")


def test_cancelled_existing_order_is_not_treated_as_booked():
    row = "202609161955420263 2026-09-17 13:00 14:00 羽毛球场B6 已取消"
    assert parse_existing_row(row, "2026-09-17", ("12:00-13:00", "13:00-14:00")) is None


def test_cancel_booking_wording_is_not_treated_as_booked():
    row = "202609161955420263 2026-09-17 13:00 14:00 羽毛球场B6 未支付 取消预约"
    assert parse_existing_row(row, "2026-09-17", ("13:00-14:00",), "取消预约") is None


def test_cancel_action_button_does_not_hide_active_order():
    row = "取消预约 202609161955420263 2026-09-17 13:00 14:00 羽毛球场B6 未支付"
    parsed = parse_existing_row(row, "2026-09-17", ("13:00-14:00",), "未支付")
    assert parsed is not None
    assert parsed[2] == "未支付"


def test_existing_order_creation_time_is_parsed_for_payment_deadline():
    row = "202009161955420263 2030-09-17 13:00 14:00 2020-09-16 19:55:42 羽毛球场B6 未支付"
    parsed = parse_existing_row(row, "2030-09-17", ("13:00-14:00",))
    assert parsed is not None
    assert parsed[4].isoformat() == "2020-09-16T19:55:42+08:00"


def test_booking_date_inside_order_id_or_creation_time_does_not_fake_existing_order():
    row = "202609161955420263 2026-09-17 13:00 14:00 2026-09-16 19:55:42 羽毛球场B6 未支付"
    assert parse_existing_row(row, "2026-09-16", ("13:00-14:00",)) is None
