from __future__ import annotations

import json
import re
import asyncio
from email.utils import parsedate_to_datetime
from datetime import datetime, timedelta
from time import monotonic, perf_counter
from typing import Any

from playwright.async_api import Page

from booking.models import BookingRecord, CandidatePlan, CourtSlot
from booking.availability import is_login_response
from config.settings import AppSettings, BOOKING_TYPE, CAMPUS_CODE, CHINA_TZ, SPORT_CODE


class SubmissionUncertainError(RuntimeError):
    """在途提交结果未知，必须停止新提交并核验订单，避免重复预约。"""


SUBMIT_PATH = "/qljfwapp/sys/lwSzuCgyy/sportVenue/insertVenueBookingInfo.do"


class SubmissionRejectedError(RuntimeError):
    """身份、权限或参数错误；继续换场地没有意义。"""


class BookingQuotaReachedError(RuntimeError):
    """学校系统确认账号当天已达到该项目预约上限。"""


def is_non_retryable_message(message: str) -> bool:
    markers = ("学工号不是当前登录人", "预约人学工号", "登录已失效", "没有权限", "无权限")
    return any(marker in message for marker in markers)


def is_quota_message(message: str) -> bool:
    markers = ("只能预订2次", "只能预约2次", "已预订2次", "已预约2次", "预约上限")
    return any(marker in message.replace(" ", "") for marker in markers)


class Reserver:
    def __init__(
        self, page: Page, base_url: str, username: str, display_name: str, logger,
        page_lock: asyncio.Lock | None = None,
        settings: AppSettings | None = None,
        stop_event: asyncio.Event | None = None,
        on_created=None,
        metrics=None,
    ) -> None:
        self.page = page
        self.url = f"{base_url.rstrip('/')}{SUBMIT_PATH}"
        self.username = username
        self.display_name = display_name
        self.logger = logger
        self.page_lock = page_lock or asyncio.Lock()
        self._last_attempt: dict[tuple[str, str], float] = {}
        self.retry_cooldown_seconds = 10.0
        self.settings = settings
        self.stop_event = stop_event
        self.on_created = on_created
        self.metrics = metrics
        self.failure_reasons: dict[str, str] = {}
        self.wait_authenticated = None
        self.can_submit = None

    def ready_candidates(self, candidates: list[CandidatePlan]) -> list[CandidatePlan]:
        """不发请求：过滤仍处冷却期的候选，双时段默认要求两场均可尝试。"""
        now = monotonic()
        result = []
        for plan in candidates:
            ready = [
                (s.court_name not in self.settings.excluded_courts if self.settings else True)
                and (now - self._last_attempt.get((s.time_slot, s.wid), float('-inf')) >= self.retry_cooldown_seconds)
                for s in plan.slots
            ]
            if all(ready):
                result.append(plan)
        return result

    async def submit(self, target_date: str, slot: CourtSlot) -> BookingRecord | None:
        if self.wait_authenticated:
            await self.wait_authenticated()
        self.failure_reasons.pop(slot.time_slot, None)
        payload = {
            "DHID": "",
            "YYRGH": self.username,
            "CYRS": "",
            "YYRXM": self.display_name,
            "CGDM": slot.venue_code,
            "CDWID": slot.wid,
            "XMDM": SPORT_CODE,
            "XQWID": CAMPUS_CODE,
            "KYYSJD": slot.time_slot,
            "YYRQ": target_date,
            "YYLX": BOOKING_TYPE,
            "YYKS": f"{target_date} {slot.start_time}",
            "YYJS": f"{target_date} {slot.end_time}",
            "PC_OR_PHONE": "pc",
        }
        async with self.page_lock:
            if self.stop_event and self.stop_event.is_set():
                return None
            if self.can_submit and not self.can_submit(slot):
                return None
            if self.settings and slot.court_name in self.settings.excluded_courts:
                return None
            submitted_at = datetime.now(CHINA_TZ)
            if self.metrics:
                self.metrics.mark_submit(submitted_at, perf_counter())
            response = await self.page.evaluate(
                """async ({url, payload}) => {
                const controller = new AbortController();
                const timer = setTimeout(() => controller.abort(), 8000);
                try {
                const res = await fetch(url, {
                    method:'POST', credentials:'same-origin', cache:'no-store',
                    headers:{'Content-Type':'application/x-www-form-urlencoded; charset=UTF-8'},
                    body:new URLSearchParams(payload), signal:controller.signal
                });
                return {
                    status:res.status,
                    url:res.url,
                    contentType:res.headers.get('content-type') || '',
                    serverDate:res.headers.get('date') || '',
                    text:await res.text()
                };
                } finally { clearTimeout(timer); }
                }""",
                {"url": self.url, "payload": payload},
            )
        text = response["text"]
        if is_login_response(response):
            raise PermissionError("预约登录已失效，需恢复登录并核验已有订单")
        if response["status"] != 200:
            raise SubmissionUncertainError(f"提交返回 HTTP {response['status']}，需核验学校订单")
        if "text/html" in response["contentType"]:
            match = re.search(r"出错信息：[\s\S]*?bh-color-caption[^>]*>\s*(.*?)\s*</div>", text)
            message = re.sub(r"<[^>]+>", "", match.group(1)).strip() if match else "系统返回 HTML 错误页"
            if is_quota_message(message):
                raise BookingQuotaReachedError(message)
            if is_non_retryable_message(message):
                raise SubmissionRejectedError(message)
            self.logger.warning("%s %s 竞态失败：%s", slot.time_slot, slot.court_name, message)
            if match:
                self.failure_reasons[slot.time_slot] = message
                return None
            raise SubmissionUncertainError("提交返回未知HTML页面，需核验学校订单")
        try:
            data: dict[str, Any] = json.loads(text)
        except json.JSONDecodeError:
            self.logger.warning("提交接口返回无法解析的内容")
            raise SubmissionUncertainError("提交响应无法解析，需核验学校订单")
        msg_value = data.get("msg")
        msg_ok = msg_value is None or str(msg_value).strip().lower() in ("", "成功", "success")
        if str(data.get("code")) != "0" or not msg_ok:
            message = str(data.get("msg", data))
            if any(marker in message for marker in ('未登录','登录已失效','会话失效','认证失效','请先登录')):
                raise PermissionError("预约登录已失效，需恢复登录并核验已有订单")
            if is_quota_message(message):
                raise BookingQuotaReachedError(message)
            if is_non_retryable_message(message):
                raise SubmissionRejectedError(message)
            self.logger.warning("%s %s 提交失败：%s", slot.time_slot, slot.court_name, message)
            self.failure_reasons[slot.time_slot] = message
            return None
        response_data = data.get("data") or {}
        order_id = str(response_data.get("DHID") or "")
        if not order_id:
            raise SubmissionUncertainError("提交响应未提供订单号，需核验学校订单")
        server_time = None
        try:
            parsed = parsedate_to_datetime(response.get("serverDate", ""))
            server_time = parsed.astimezone(CHINA_TZ)
        except (TypeError, ValueError, OverflowError):
            pass
        # 如服务端未直接返回截止时间，使用 HTTP Date 校准 45 分钟。
        # 倒计时运行在本地时钟上：HTTP Date用于记录服务端时间，不能直接
        # 与未校准的本地时钟相减。默认45分钟，明确到期时间换算为本地差值。
        deadline = submitted_at + timedelta(minutes=45)
        deadline_source = "estimated"
        for key in ("paymentDeadline", "expireTime", "GQSJ"):
            value = response_data.get(key)
            if not value:
                continue
            try:
                expires = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=CHINA_TZ)
                deadline = submitted_at + (expires - (server_time or submitted_at))
                deadline_source = "server"
                break
            except ValueError:
                continue
        return BookingRecord(
            time_slot=slot.time_slot,
            court_name=slot.display_name,
            order_id=order_id,
            status="订单已创建，支付状态同步中",
            submitted_at=submitted_at,
            payment_deadline=deadline,
            payment_deadline_source=deadline_source,
            server_time_at_submit=server_time,
            reservation_date=target_date,
            role="预约人", owner_id=self.username,
            role_evidence="学校接受当前登录人的YYRGH并返回唯一DHID",
        )

    async def execute_candidates(
        self,
        target_date: str,
        candidates: list[CandidatePlan],
        max_attempts: int,
        allow_different: bool,
    ) -> tuple[list[BookingRecord], int]:
        records: dict[str, BookingRecord] = {}
        attempted: set[tuple[str, str]] = set()
        attempts = 0
        locked_court: str | None = None

        for plan in candidates:
            if attempts >= max_attempts or len(records) >= 2:
                break
            if not records and self.settings and any(s.court_name in self.settings.excluded_courts for s in plan.slots):
                continue
            for slot in plan.slots:
                if self.stop_event and self.stop_event.is_set():
                    return list(records.values()), attempts
                if self.settings and slot.court_name in self.settings.excluded_courts:
                    if not records and len(plan.slots) > 1:
                        break
                    continue
                if slot.time_slot in records:
                    continue
                if self.can_submit and not self.can_submit(slot):
                    continue
                if (slot.time_slot, slot.wid) in attempted:
                    if not records and len(plan.slots) > 1:
                        break
                    continue
                key = (slot.time_slot, slot.wid)
                last_attempt = self._last_attempt.get(key, float("-inf"))
                if monotonic() - last_attempt < self.retry_cooldown_seconds:
                    if not records and len(plan.slots) > 1:
                        break
                    continue
                if locked_court and not allow_different and slot.court_name != locked_court:
                    continue
                attempted.add(key)
                self._last_attempt[key] = monotonic()
                attempts += 1
                self.logger.info("尝试提交 #%d：%s %s", attempts, slot.time_slot, slot.court_name)
                try:
                    record = await self.submit(target_date, slot)
                except (PermissionError, SubmissionRejectedError, BookingQuotaReachedError, SubmissionUncertainError):
                    raise
                except Exception as exc:
                    raise SubmissionUncertainError(
                        f"{slot.time_slot} {slot.court_name} 提交结果未知，已停止继续提交，请核验学校订单"
                    ) from exc
                if record:
                    records[slot.time_slot] = record
                    locked_court = locked_court or slot.court_name
                    self.logger.info("订单已创建：%s %s，DHID=%s", slot.time_slot, slot.court_name, record.order_id)
                    if self.on_created:
                        self.on_created(record)
                elif len(plan.slots) > 1 and not records:
                    # 首时段失败时不主动预约第二时段；切换下一完整组合。
                    break
                if attempts >= max_attempts:
                    break
        return [records[key] for key in sorted(records)], attempts
