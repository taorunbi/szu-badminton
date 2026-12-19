from datetime import datetime, timedelta

from booking.engine import BookingEngine
from booking.models import BookingRecord
from config.settings import AppSettings, CHINA_TZ


def make_record(status: str = "待支付") -> BookingRecord:
    now = datetime.now(CHINA_TZ)
    return BookingRecord(
        time_slot="19:00-20:00",
        court_name="B6",
        order_id="order-1",
        status=status,
        submitted_at=now,
        confirmed_at=now,
        payment_deadline=now + timedelta(minutes=45),
        reservation_date=now.date().isoformat(),
    )


def make_engine(results: list[dict]) -> BookingEngine:
    settings = AppSettings(time_slots=("19:00-20:00", "20:00-21:00"))
    return BookingEngine(settings, result_callback=results.append)


def test_order_status_update_keeps_live_missing_slot_details():
    """支付轮询刷新已抢订单时，不能抹掉仍在捡漏的另一个时段。"""
    results: list[dict] = []
    engine = make_engine(results)
    engine._booking_loop_active = True  # 模拟实际运行中的主抢场循环
    record = make_record()
    records = {record.time_slot: record}
    engine._records_by_slot = records
    engine._active_result = {"ok": False, "date": record.reservation_date, "records": []}

    engine._publish_progress(
        engine._active_result,
        records,
        attempts=1,
        message="已抢到一个时段，继续监测",
        missing_reasons={"20:00-21:00": "当前暂无退订空场，仍在持续监测"},
    )
    engine._on_order_update(record)

    assert results[-1]["monitoring"] is True
    assert results[-1]["missing"] == ["20:00-21:00"]
    assert results[-1]["missing_reasons"] == {
        "20:00-21:00": "当前暂无退订空场，仍在持续监测"
    }


def test_release_poll_interval_uses_exact_200ms_critical_window():
    engine = BookingEngine(
        AppSettings(operation_mode="release", probe_interval_ms=500, scavenge_interval_seconds=0.8)
    )

    # 窗口外保留原集中抢场策略（此配置为 500ms）。
    assert engine._current_poll_interval(datetime(2026, 9, 19, 12, 29, 54, 999999, tzinfo=CHINA_TZ)) == 0.5
    assert 0.25 <= engine._current_poll_interval(datetime(2026, 9, 19, 12, 29, 55, tzinfo=CHINA_TZ)) <= 0.30
    assert 0.25 <= engine._current_poll_interval(datetime(2026, 9, 19, 12, 30, 5, tzinfo=CHINA_TZ)) <= 0.30
    assert engine._current_poll_interval(datetime(2026, 9, 19, 12, 30, 5, 1, tzinfo=CHINA_TZ)) == 0.5


def test_final_result_disables_stale_order_callbacks():
    results: list[dict] = []
    engine = make_engine(results)
    record = make_record()
    engine._records_by_slot = {record.time_slot: record}
    engine._active_result = {"monitoring": True, "records": []}

    engine._publish_final_result(
        {
            "monitoring": True,
            "payment_monitoring": True,
            "records": [engine._record_dict(record)],
            "message": "监测已停止",
        }
    )
    engine._on_order_update(record)

    assert len(results) == 1
    assert results[0]["monitoring"] is False
    assert results[0]["payment_monitoring"] is False


def test_paid_update_replaces_waiting_payment_message():
    results: list[dict] = []
    engine = make_engine(results)
    record = make_record("已支付")
    record.payment_deadline = None
    engine._records_by_slot = {record.time_slot: record}
    engine._active_result = {
        "monitoring": False,
        "payment_monitoring": True,
        "records": [],
        "message": "预约已完成，正在监测待支付订单状态",
    }

    engine._on_order_update(record)

    assert results[-1]["message"] == "订单已由学校系统确认为已支付"


def test_payment_completion_message_distinguishes_paid_from_stopped_sync():
    paid = make_record("已支付")
    pending = make_record("待支付")

    assert BookingEngine._payment_completion_message([paid]) == "所有订单已由学校系统确认为已支付"
    assert BookingEngine._payment_completion_message([pending]) == (
        "预约已创建；自动状态同步已停止，当前显示最后核验结果，请以学校系统为准"
    )


def test_full_sports_class_slot_is_not_scanned_but_remains_missing():
    engine = make_engine([])
    engine._blocked_slots.add("20:00-21:00")
    assert engine._missing_slots({}) == ["19:00-20:00", "20:00-21:00"]
    assert engine._scannable_missing({}) == ["19:00-20:00"]


def test_final_missing_reason_never_claims_monitoring_continues():
    assert BookingEngine._final_missing_reason(
        "当前暂无退订空场，仍在持续监测"
    ) == "监测已停止，未发现可预约场地"
    assert BookingEngine._final_missing_reason(
        "体育课占用：该时段全部场地未开放，已停止抢该时段"
    ) == "体育课占用：该时段全部场地未开放，已停止抢该时段"
    assert BookingEngine._final_missing_reason(
        "部分体育课占用，当前开放场地暂无空位，继续抢场"
    ) == "部分体育课占用；监测已停止，未抢到可预约场地"


def test_availability_state_is_published_only_when_it_changes():
    assert BookingEngine._availability_state_changed(None, "normal") is False
    assert BookingEngine._availability_state_changed(None, "partial_sports_class") is True
    assert BookingEngine._availability_state_changed("normal", "partial_sports_class") is True
    assert BookingEngine._availability_state_changed("partial_sports_class", "partial_sports_class") is False
