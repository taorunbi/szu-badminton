from __future__ import annotations

from booking.models import BookingRecord


def notify_windows(target_date: str, records: list[BookingRecord], logger) -> None:
    if not records:
        return
    lines = [f"{record.time_slot} {record.court_name} · {record.status}" for record in records]
    message = f"{target_date}\n" + "\n".join(lines) + "\n待支付订单请前往企业微信或内部网办事大厅的“我的预约”完成支付"
    try:
        from winotify import Notification

        Notification(app_id="深羽有约", title="预约订单已创建", msg=message).show()
    except Exception as exc:
        logger.warning("Windows 桌面通知发送失败：%s", exc)


def notify_payment_expired(records: list[BookingRecord], logger) -> None:
    if not records:
        return
    message = "\n".join(f"{record.time_slot} {record.court_name}" for record in records)
    try:
        from winotify import Notification

        Notification(
            app_id="深羽有约",
            title="学校订单状态已更新",
            msg=message + "\n" + "、".join(record.status for record in records),
        ).show()
    except Exception as exc:
        logger.warning("支付超时桌面通知发送失败：%s", exc)


def notify_payment_due_soon(record: BookingRecord, logger) -> None:
    try:
        from winotify import Notification

        Notification(
            app_id="深羽有约",
            title="支付剩余不足10分钟",
            msg=f"{record.time_slot} {record.court_name}\n请前往企业微信或内部网办事大厅的“我的预约”完成支付",
        ).show()
    except Exception as exc:
        logger.warning("支付临期桌面通知发送失败：%s", exc)


def notify_quota_reached(message: str, logger) -> None:
    try:
        from winotify import Notification

        Notification(
            app_id="深羽有约",
            title="目标日期的预约额度已达上限",
            msg=message + "\n程序已停止继续提交，请检查学校“我的预约”。",
        ).show()
    except Exception as exc:
        logger.warning("预约上限桌面通知发送失败：%s", exc)
