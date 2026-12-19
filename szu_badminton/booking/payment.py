from __future__ import annotations

from datetime import datetime, timedelta

from config.settings import CHINA_TZ

PENDING_MARKERS = ("未支付", "待支付", "待核验支付状态", "支付状态同步中")
EXPIRED_MARKERS = ("已超时", "已释放", "已取消", "取消预约", "取消成功", "已退订", "已失效", "已过期")
CANCELLED_MARKERS = ("已取消", "取消预约", "取消成功", "已退订")
PAID_MARKERS = ("已支付", "支付成功")


def is_pending_status(status: str) -> bool:
    return any(marker in (status or "") for marker in PENDING_MARKERS)


def is_paid_status(status: str) -> bool:
    return any(marker in (status or "") for marker in PAID_MARKERS)


def should_monitor_status(status: str) -> bool:
    """待支付和已支付都要监测；已支付监测用于发现学校页面中的后续取消。"""
    return is_pending_status(status) or is_paid_status(status)


def is_monitor_terminal_status(status: str) -> bool:
    """订单监测只在取消、超时或释放后结束，已支付仍保持静默监测。"""
    return any(marker in (status or "") for marker in EXPIRED_MARKERS)


def is_terminal_status(status: str) -> bool:
    text = status or ""
    return any(marker in text for marker in (*PAID_MARKERS, *EXPIRED_MARKERS))


def payment_seconds_remaining(deadline: datetime, now: datetime) -> int:
    """支付倒计时不返回负数；归零后仍等待服务器确认最终状态。"""
    return max(0, int((deadline - now).total_seconds()))


def cancellation_allowed(reservation_date: str, time_slot: str, now: datetime | None = None) -> bool:
    """学校规则：距离开场 30 分钟内不能取消。"""
    if not reservation_date or not time_slot:
        return False
    now = now or datetime.now(CHINA_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=CHINA_TZ)
    try:
        starts_at = datetime.strptime(
            f"{reservation_date} {time_slot.split('-', 1)[0]}", "%Y-%m-%d %H:%M"
        ).replace(tzinfo=CHINA_TZ)
    except ValueError:
        return False
    return now < starts_at - timedelta(minutes=30)
