from __future__ import annotations

from dataclasses import dataclass

from booking.payment import EXPIRED_MARKERS, is_paid_status, is_pending_status


_INFO_EVENTS: tuple[tuple[str, str], ...] = (
    ("订单已创建", "✅"),
    ("已重新抢到", "✅"),
    ("预约成功", "✅"),
    ("发现可预约资源", "🔎"),
    ("尝试提交", "🎫"),
    ("登录", "🔐"),
    ("状态：", "ℹ️"),
    ("核验", "🔄"),
    ("监测", "🔎"),
)

_HIDDEN_INFO = (
    "浏览器已初始化",
    "已启动浏览器",
    "场地优先级已即时更新",
    "捡漏监测进行中：",
)


def format_user_log(line: str) -> str | None:
    """把完整文件日志压缩为普通用户能看懂的关键事件。"""
    parts = [part.strip() for part in line.split("|", 2)]
    if len(parts) != 3:
        return None
    timestamp, level, message = parts
    message = message.splitlines()[0].strip()
    clock = timestamp.rsplit(" ", 1)[-1]
    if level == "INFO":
        if any(marker in message for marker in _HIDDEN_INFO):
            return None
        icon = next((icon for marker, icon in _INFO_EVENTS if marker in message), None)
        if icon is None:
            return None
    elif level == "WARNING":
        icon = "⚠️"
    elif level in {"ERROR", "CRITICAL"}:
        icon = "❌"
    else:
        return None
    return f"{icon} {clock}  {message}"


def format_payment_line(time_slot: str, status: str, remaining_seconds: int) -> str:
    """支付轮询时间属于后台实现细节，前端只展示用户需要的信息。"""
    remaining = max(0, remaining_seconds)
    return f"{time_slot} · {status}：{remaining // 60:02d}分 {remaining % 60:02d}秒"


def result_heading(result: dict) -> str:
    if result.get('waiting_login'):
        return '等待重新登录'
    if result.get('quota_unverified'):
        return '预约额度待核验'
    records = result.get("records", [])
    statuses = [record.get("status", "") for record in records]
    active = [s for s in statuses if not any(m in s for m in EXPIRED_MARKERS)]
    if result.get("missing") and active:
        return "已预约一个时段，继续寻找剩余时段" if result.get("monitoring") else "已预约一个时段，监测已停止"
    if active and not result.get("missing"):
        count = "两个" if len(active) == 2 else "一个"
        payment = '已完成' if all(s=='已完成' for s in active) else '已确认' if all(s=='已完成' or is_paid_status(s) for s in active) and any(s=='已完成' for s in active) else "已支付" if all(is_paid_status(s) for s in active) else (
            "待支付" if any(is_pending_status(s) for s in active) else "状态待核验")
        return f"已预约{count}时段，{payment}"
    return "正在监测所选时段" if result.get("monitoring") else "监测已停止"


def merge_verified_record(result: dict, updated_record: dict) -> dict:
    """合并单个真实核验结果，不改变任务已经停止的事实。"""
    merged = dict(result)
    merged["records"] = [
        {**record, **updated_record} if record.get("order_id") == updated_record.get("order_id") else record
        for record in result.get("records", [])
    ]
    slot = updated_record.get("time_slot")
    if slot:
        missing = list(result.get("missing", []))
        if any(m in updated_record.get("status", "") for m in EXPIRED_MARKERS):
            if slot not in missing:
                missing.append(slot)
            merged["missing_reasons"] = {**result.get("missing_reasons", {}), slot: "学校系统已确认订单取消或超时；监测已停止"}
        else:
            missing = [s for s in missing if s != slot]
        merged["missing"] = missing
        merged["ok"] = not missing
        merged["partial"] = bool(missing) and any(not any(m in r.get("status", "") for m in EXPIRED_MARKERS) for r in merged["records"])
    return merged


def payment_sync_message(is_running: bool) -> str:
    if is_running:
        return "正在与学校系统同步订单状态。"
    return "自动同步已停止，当前为最后一次核验状态；请以学校系统为准。"


def payment_order_display(status: str, remaining: int | None, is_running: bool) -> dict:
    """生成订单卡片的稳定展示状态，已支付卡片不会随倒计时一起消失。"""
    if is_paid_status(status):
        return {
            "visible": True,
            "headline": "支付已完成",
            "badge_color": "positive",
            "show_verify_button": False,
            "sync_message": "学校系统已确认支付成功。" if is_running else "学校系统已确认支付成功；自动同步已停止，当前为最后核验结果。",
            "unpaid_feedback": "",
        }
    if is_pending_status(status):
        headline = "等待学校返回支付截止时间" if remaining is None else (
            "支付时限已到，等待学校核验" if remaining <= 0 else f"{remaining // 60:02d}:{remaining % 60:02d}"
        )
        return {
            "visible": True,
            "headline": headline,
            "badge_color": "orange",
            "show_verify_button": True,
            "sync_message": payment_sync_message(is_running),
            "unpaid_feedback": "学校系统尚未确认支付，请稍后重试或查看学校“我的预约”。",
        }
    return {
        "visible": False,
        "headline": status or "订单已结束",
        "badge_color": "grey",
        "show_verify_button": False,
        "sync_message": "",
        "unpaid_feedback": "",
    }


def missing_status_badge(reason: str, monitoring: bool) -> tuple[str, str]:
    if '重新登录' in reason:
        return '等待重新登录', 'warning'
    if "等待选择" in reason:
        return "等待确认", "warning"
    if "不再抢" in reason:
        return "已停止该时段", "grey"
    if reason.startswith("体育课占用："):
        return "已停止该时段", "negative"
    if "部分体育课占用" in reason:
        return ("继续抢场", "warning") if monitoring else ("监测已停止", "grey")
    return ("持续监测中", "warning") if monitoring else ("监测已停止", "grey")


def success_message(record_count: int, missing_count: int, monitoring: bool = True, all_paid: bool = False,
                    waiting_login: bool = False, all_completed: bool = False) -> str:
    if record_count and missing_count:
        if waiting_login:
            return f'已保留 {record_count} 个成功订单；登录恢复后继续寻找剩余时段。'
        if not monitoring:
            return f"已保留 {record_count} 个成功订单；剩余时段监测已停止。"
        return "恭喜！已抢到一个场次，正在继续寻找剩余时段。"
    if record_count:
        if all_completed and not all_paid:
            return '目标场次已完成，订单状态已由学校核验。'
        if all_paid:
            return "恭喜！预约已完成，学校系统已确认支付成功。"
        return "恭喜！目标场次均已成功预约，请在倒计时内完成支付。"
    return ""


@dataclass
class RebookPromptState:
    """用递增令牌隔离连续弹窗，过期定时器不能关闭新弹窗。"""
    generation: int = 0
    active_slot: str | None = None

    def begin(self, time_slot: str) -> int:
        self.generation += 1
        self.active_slot = time_slot
        return self.generation

    def expire(self, generation: int) -> str | None:
        if generation != self.generation or self.active_slot is None:
            return None
        slot = self.active_slot
        self.active_slot = None
        return slot

    def resolve(self) -> str | None:
        slot = self.active_slot
        self.active_slot = None
        return slot
