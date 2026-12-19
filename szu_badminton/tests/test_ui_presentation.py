from ui.presentation import (
    RebookPromptState,
    format_payment_line,
    format_user_log,
    merge_verified_record,
    missing_status_badge,
    payment_order_display,
    payment_sync_message,
    result_heading,
    success_message,
)


def test_user_log_hides_internal_noise_and_decorates_key_events():
    assert format_user_log("2026-09-19 12:29:00.000 | INFO | 浏览器已初始化（单实例）") is None
    assert format_user_log("2026-09-19 12:30:00.021 | INFO | 发现可预约资源，候选 2 个") == (
        "🔎 12:30:00.021  发现可预约资源，候选 2 个"
    )
    assert format_user_log("2026-09-19 12:30:00.300 | WARNING | 20:00-21:00 B6 竞态失败") == (
        "⚠️ 12:30:00.300  20:00-21:00 B6 竞态失败"
    )


def test_payment_line_omits_backend_refresh_details():
    line = format_payment_line("19:00-20:00", "待支付", 599)

    assert line == "19:00-20:00 · 待支付：09分 59秒"
    assert "刷新" not in line
    assert "5秒" not in line


def test_user_log_hides_technical_traceback_details():
    line = (
        "2026-09-19 12:30:01.000 | ERROR | 任务失败：网络暂时不可用\n"
        "Traceback (most recent call last):\n  File \"engine.py\", line 1"
    )

    assert format_user_log(line) == "❌ 12:30:01.000  任务失败：网络暂时不可用"


def test_result_heading_never_claims_monitoring_after_stop():
    result = {
        "monitoring": False,
        "payment_monitoring": False,
        "records": [{"status": "待支付"}],
    }

    assert result_heading(result) == "已预约一个时段，待支付"


def test_result_heading_shows_paid_when_all_orders_are_paid():
    result = {
        "monitoring": False,
        "payment_monitoring": True,
        "records": [{"status": "已支付"}, {"status": "支付成功"}],
    }

    assert result_heading(result) == "已预约两个时段，已支付"


def test_verified_record_updates_status_without_restoring_monitoring():
    result = {
        "monitoring": False,
        "payment_monitoring": False,
        "records": [{"order_id": "1", "status": "待支付", "time_slot": "19:00-20:00"}],
    }

    updated = merge_verified_record(result, {"order_id": "1", "status": "已支付"})

    assert updated["records"][0]["status"] == "已支付"
    assert updated["monitoring"] is False
    assert updated["payment_monitoring"] is False


def test_stopped_payment_copy_does_not_claim_live_sync():
    message = payment_sync_message(False)

    assert message == "自动同步已停止，当前为最后一次核验状态；请以学校系统为准。"
    assert "正在同步" not in message


def test_paid_order_card_is_retained_with_real_status_instead_of_countdown():
    display = payment_order_display("已支付", None, is_running=False)
    assert display["visible"] is True
    assert display["headline"] == "支付已完成"
    assert display["badge_color"] == "positive"
    assert display["show_verify_button"] is False


def test_unpaid_manual_verification_has_persistent_feedback():
    display = payment_order_display("未支付", 1200, is_running=False)
    assert display["visible"] is True
    assert display["show_verify_button"] is True
    assert "学校系统尚未确认支付" in display["unpaid_feedback"]


def test_rebook_prompt_ignores_stale_timer_and_closes_current_after_15_seconds():
    state = RebookPromptState()
    first = state.begin("19:00-20:00")
    second = state.begin("20:00-21:00")
    assert state.expire(first) is None
    assert state.active_slot == "20:00-21:00"
    assert state.expire(second) == "20:00-21:00"
    assert state.active_slot is None


def test_missing_badge_reflects_slot_terminal_state():
    assert missing_status_badge("体育课占用：该时段全部场地未开放，已停止抢该时段", True) == (
        "已停止该时段", "negative"
    )
    assert missing_status_badge("部分体育课占用，继续抢剩余开放场地", True) == (
        "继续抢场", "warning"
    )
    assert missing_status_badge("当前暂无空场", False) == ("监测已停止", "grey")


def test_success_copy_distinguishes_partial_and_complete_booking():
    assert success_message(1, 1) == "恭喜！已抢到一个场次，正在继续寻找剩余时段。"
    assert success_message(2, 0) == "恭喜！目标场次均已成功预约，请在倒计时内完成支付。"
