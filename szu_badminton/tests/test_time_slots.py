import asyncio
from datetime import datetime, timedelta

from booking.models import BookingRecord, CourtSlot
from booking.payment import cancellation_allowed, is_pending_status, payment_seconds_remaining
from booking.reserver import BookingQuotaReachedError, Reserver, is_quota_message
from config.settings import (
    AppSettings,
    CHINA_TZ,
    MONITOR_DURATION_OPTIONS,
    default_court_order,
    future_time_slots,
    preferred_second_slot,
    second_slot_options,
    today,
    tomorrow,
)


def test_second_slot_excludes_first_slot():
    options = second_slot_options("12:00-13:00")
    assert "12:00-13:00" not in options
    assert "13:00-14:00" in options


def test_conflicting_second_slot_moves_to_adjacent_hour():
    assert preferred_second_slot("12:00-13:00", "12:00-13:00") == "13:00-14:00"


def test_valid_second_slot_is_preserved():
    assert preferred_second_slot("12:00-13:00", "18:00-19:00") == "18:00-19:00"


def test_today_slots_exclude_running_and_expired_at_exact_boundary():
    now = datetime(2026, 9, 16, 13, 0, 0, tzinfo=CHINA_TZ)
    options = future_time_slots(now)
    assert "12:00-13:00" not in options
    assert "13:00-14:00" not in options
    assert options[0] == "14:00-15:00"


def test_slot_remains_selectable_one_second_before_start():
    now = datetime(2026, 9, 16, 12, 59, 59, tzinfo=CHINA_TZ)
    assert future_time_slots(now)[0] == "13:00-14:00"


def test_booking_remains_selectable_but_cancellation_closes_at_30_minutes():
    before_boundary = datetime(2026, 9, 16, 12, 29, 59, tzinfo=CHINA_TZ)
    boundary = datetime(2026, 9, 16, 12, 30, 0, tzinfo=CHINA_TZ)
    assert "13:00-14:00" in future_time_slots(boundary)
    assert cancellation_allowed("2026-09-16", "13:00-14:00", before_boundary)
    assert not cancellation_allowed("2026-09-16", "13:00-14:00", boundary)
    assert not cancellation_allowed(
        "2026-09-16", "15:00-16:00", datetime(2026, 9, 16, 15, 3, tzinfo=CHINA_TZ)
    )


def test_today_slots_are_empty_after_last_start_time():
    now = datetime(2026, 9, 16, 21, 0, 0, tzinfo=CHINA_TZ)
    assert future_time_slots(now) == []
    assert second_slot_options("", []) == []


def test_payment_deadline_switches_status_at_exact_zero():
    deadline = datetime(2026, 9, 16, 20, 0, 0, tzinfo=CHINA_TZ)
    record = BookingRecord("19:00-20:00", "B6", "1", "未支付", deadline, payment_deadline=deadline)
    assert payment_seconds_remaining(deadline, deadline - timedelta(seconds=1)) == 1
    assert payment_seconds_remaining(deadline, deadline) == 0
    assert payment_seconds_remaining(deadline, deadline + timedelta(seconds=1)) == 0
    assert record.status == "未支付"
    assert is_pending_status(record.status)
    assert not is_pending_status("已支付")


def test_default_high_priority_order_matches_user_preference():
    assert default_court_order()[:8] == ["B6", "B7", "C6", "C7", "A6", "A7", "D6", "D7"]


def test_default_normal_priority_order_matches_user_preference():
    assert default_court_order()[8:24] == [
        "B3", "B5", "B1", "B2", "C3", "C5", "C1", "C2",
        "A3", "A5", "D3", "D5", "D1", "D2", "A1", "A2",
    ]


def test_default_booking_date_is_tomorrow():
    assert AppSettings().target_date == tomorrow()


def test_default_scavenge_interval_is_800ms():
    assert AppSettings().scavenge_interval_seconds == 0.8


def test_long_monitor_duration_labels_are_minutes_only():
    assert list(MONITOR_DURATION_OPTIONS) == [
        "15 分钟", "30 分钟", "45 分钟", "60 分钟", "90 分钟", "120 分钟", "180 分钟", "240 分钟"
    ]
    assert list(MONITOR_DURATION_OPTIONS.values()) == [900, 1800, 2700, 3600, 5400, 7200, 10800, 14400]


def test_removed_diagnostic_mode_is_not_part_of_runtime_settings():
    assert not hasattr(AppSettings(), "dry_run")


def test_school_quota_message_is_recognized():
    assert is_quota_message("该项目您已预订2次")
    assert is_quota_message("同一个体育项目，只能预订2次")
    assert not is_quota_message("该场地已被其他人预订")


class _QuotaPage:
    async def evaluate(self, _script, _args):
        return {
            "status": 200,
            "contentType": "text/html",
            "text": '<div>出错信息：</div><div class="bh-color-caption">该项目您已预订2次</div>',
        }


def test_quota_response_stops_submission_with_dedicated_error():
    slot = CourtSlot("wid", "13:00-14:00", "13:00", "14:00", "B6", "场馆", "venue")
    reserver = Reserver(_QuotaPage(), "https://example.test", "2023123456", "测试用户", _SilentLogger())
    try:
        asyncio.run(reserver.submit("2026-09-18", slot))
    except BookingQuotaReachedError as exc:
        assert "已预订2次" in str(exc)
    else:
        raise AssertionError("预约上限响应必须中止提交")


class _SubmitPage:
    async def evaluate(self, _script, _args):
        return {
            "status": 200,
            "contentType": "application/json",
            "text": '{"code":"0","msg":"成功","data":{"DHID":"123456789012345678"}}',
        }


class _SilentLogger:
    def warning(self, *_args):
        pass


def test_new_order_always_starts_with_full_45_minute_deadline():
    slot = CourtSlot("wid", "13:00-14:00", "13:00", "14:00", "B6", "场馆", "venue")
    reserver = Reserver(_SubmitPage(), "https://example.test", "2023123456", "测试用户", _SilentLogger())
    record = asyncio.run(reserver.submit("2026-09-17", slot))
    assert record is not None
    assert (record.payment_deadline - record.submitted_at).total_seconds() == 45 * 60
    assert record.origin == "created"
