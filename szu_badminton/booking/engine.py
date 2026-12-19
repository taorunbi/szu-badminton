from __future__ import annotations

import asyncio
from dataclasses import replace
import json
import random
from datetime import datetime, time, timedelta
from pathlib import Path
from time import perf_counter
from typing import Callable

from booking.availability import (
    AVAILABILITY_FULL_CLASS,
    AVAILABILITY_PARTIAL_CLASS,
    AvailabilityClient,
)
from booking.browser import BrowserLaunchError, BrowserManager, BrowserNetworkAccessError
from booking.identity import resolve_current_user_id
from booking.login import LoginManager
from booking.models import BookingRecord, RunMetrics
from booking.navigator import Navigator
from booking.notifications import notify_payment_due_soon, notify_quota_reached, notify_windows
from booking.order_monitor import OrderMonitorManager
from booking.payment import (
    CANCELLED_MARKERS,
    EXPIRED_MARKERS,
    is_paid_status,
    is_pending_status,
    should_monitor_status,
)
from booking.ranking import build_candidates, summarize
from booking.reserver import BookingQuotaReachedError, Reserver, SubmissionRejectedError, SubmissionUncertainError
from booking.verifier import Verifier
from config.settings import AppSettings, CHINA_TZ, DATA_DIR, LOG_DIR, TIME_SLOTS, expected_release_at
from utils.logging import build_logger
from booking.quota import evaluate_quota,QuotaUnverifiedError


StatusCallback = Callable[[str], None]
ResultCallback = Callable[[dict], None]


class BookingEngine:
    _run_lock = asyncio.Lock()

    def __init__(
        self,
        settings: AppSettings,
        log_callback: Callable[[str], None] | None = None,
        status_callback: StatusCallback | None = None,
        result_callback: ResultCallback | None = None,
        login_status_callback: StatusCallback | None = None,
    ) -> None:
        self.settings = settings
        self.logger = build_logger(LOG_DIR, log_callback)
        self.status_callback = status_callback or (lambda _: None)
        self.result_callback = result_callback or (lambda _: None)
        self.login_status_callback = login_status_callback or (lambda _: None)
        self.stop_event = asyncio.Event()
        self.browser = BrowserManager(settings, self.logger)
        self.metrics = RunMetrics()
        self._payment_warning_sent: set[str] = set()
        self._order_monitors: OrderMonitorManager | None = None
        self._records_by_slot: dict[str, BookingRecord] = {}
        self._active_result: dict | None = None
        self._active_attempts = 0
        self._suppressed_slots: set[str] = set()
        self._blocked_slots: set[str] = set()
        self._cancel_decisions_pending: set[str] = set()
        self._cancelled_order_ids: set[str] = set()
        self._rebook_tasks: dict[str, asyncio.Task] = {}
        self._booking_loop_active = False
        self._availability = None
        self._reserver = None
        self._verifier = None
        self._target_date = ""
        self._monitor_deadline = 0.0
        self._preparing = False
        self._run_task: asyncio.Task | None = None
        self._last_status = ""
        self.retain_order_monitoring = False
        self._monitor_started_at = None
        self._monitor_deadline_at = None
        self._session_ready = asyncio.Event()
        self._session_ready.set()
        self._session_task = None
        self._session_operations = set()
        self._session_error = ''
        self._session_attempts = 0
        self._login_manager = None
        self._navigator = None
        self._booking_page = None
        self._daily_orders = None

    def status(self, value: str) -> None:
        if value == self._last_status:
            return
        self._last_status = value
        try:
            self.status_callback(value)
        except Exception:
            pass
        self.logger.info("状态：%s", value)

    def stop(self) -> None:
        self.stop_event.set()
        self.status("正在停止监测")
        # 准备阶段没有预约写请求，可以立即终止登录等待/导航。
        # 预约开始后只设置停止标志，保留在途提交结果并安全汇总。
        if self._preparing and self._run_task and not self._run_task.done():
            self._run_task.cancel()

    def update_court_priorities(self, order: list[str], tiers: dict[str, int], excluded: set[str] | None = None) -> None:
        """界面拖拽后立即更新后续候选排序，不打断当前在途请求。"""
        self.settings.court_order = list(order)
        self.settings.court_tiers = dict(tiers)
        if excluded is not None:
            self.settings.excluded_courts = set(excluded)
        self.logger.info("场地优先级已即时更新")

    async def verify_payment_now(self, order_id: str) -> BookingRecord | None:
        """运行期间复用现有浏览器和订单锁立即核验支付状态。"""
        if not self._order_monitors:
            return None
        return await self._order_monitors.refresh_now(order_id)

    def set_rebook_after_cancel(self, time_slot: str, continue_booking: bool) -> None:
        """检测到学校系统中的取消状态后，由用户决定是否重新加入监测。"""
        if self._active_result is not None:
            self._active_result = dict(self._active_result)
            self._active_result.pop("cancel_decision_required", None)
        if continue_booking and not self.stop_event.is_set():
            self._suppressed_slots.discard(time_slot)
            record = self._records_by_slot.get(time_slot)
            if record and any(marker in record.status for marker in EXPIRED_MARKERS):
                self._records_by_slot.pop(time_slot, None)
            self.logger.info("用户选择继续抢 %s", time_slot)
            self.status(f"继续监测 {time_slot}")
            if self._active_result is not None:
                self._publish_progress(
                    self._active_result,
                    self._records_by_slot,
                    self._active_attempts,
                    f"原订单已取消，正在继续抢 {time_slot}",
                )
            if not self._booking_loop_active and not self._preparing and time_slot not in self._rebook_tasks:
                self._rebook_tasks[time_slot] = asyncio.create_task(
                    self._rebook_cancelled_slot(time_slot), name=f"rebook-{time_slot}"
                )
        else:
            self._suppressed_slots.add(time_slot)
            self.logger.info("用户选择不再抢 %s", time_slot)
        self._cancel_decisions_pending.discard(time_slot)
        if self._active_result is not None:
            self._publish_progress(
                self._active_result, self._records_by_slot, self._active_attempts,
                f"已选择{'继续抢' if continue_booking else '停止抢'} {time_slot}",
                self._active_result.get("missing_reasons"),
            )

    async def _wait_for_monitor_window(self) -> None:
        if self.settings.operation_mode == "scavenge":
            return
        hour, minute, second = map(int, self.settings.monitor_start.split(":"))
        now = datetime.now(CHINA_TZ)
        monitor_at = datetime.combine(now.date(), time(hour, minute, second), tzinfo=CHINA_TZ)
        release_end = datetime.combine(now.date(), time(12, 33), tzinfo=CHINA_TZ)
        if now > release_end or now >= monitor_at:
            return
        self.status(f"等待监测窗口（{self.settings.monitor_start}）")
        precheck_at = monitor_at - timedelta(minutes=2)
        prechecked = now >= precheck_at
        while datetime.now(CHINA_TZ) < monitor_at:
            if self.stop_event.is_set():
                raise asyncio.CancelledError
            if not prechecked and datetime.now(CHINA_TZ) >= precheck_at:
                prechecked = True
                await self._precheck_session_before_release()
            await asyncio.sleep(min(1, max(0.0, (monitor_at - datetime.now(CHINA_TZ)).total_seconds())))

    async def _precheck_session_before_release(self) -> None:
        """长时间等待进入集中放场前，提前核查一次学校登录态，避免临近 12:30 才发现掉线。"""
        page = self._booking_page
        if page is None:
            return
        try:
            url = str(getattr(page, "url", "") or "").lower()
            has_password = False
            if hasattr(page, "evaluate"):
                has_password = bool(await page.evaluate("() => !!document.querySelector('input[type=password]')"))
            if "authserver" in url or has_password:
                self.logger.warning("放场前登录态预检发现会话可能已失效，提前触发登录恢复")
                self._request_session_recovery()
                await self._wait_session()
        except PermissionError:
            self._request_session_recovery()
            await self._wait_session()
        except Exception as exc:
            self.logger.warning("放场前登录态预检跳过：%s", exc)

    async def run(self) -> dict:
        if self._run_lock.locked():
            result = {"ok": False, "message": "已有预约任务运行中"}
            self.result_callback(result)
            return result
        async with self._run_lock:
            return await self._run_locked()

    async def _run_locked(self) -> dict:
        self._preparing = True
        self._run_task = asyncio.current_task()
        self._suppressed_slots.clear()
        self._blocked_slots.clear()
        self._cancelled_order_ids.clear()
        self._payment_warning_sent.clear()
        self.metrics = RunMetrics()
        selectors_path = Path(__file__).resolve().parents[1] / "config" / "selectors.json"
        target_date = self.settings.target_date.isoformat()
        result: dict = {"ok": False, "date": target_date, "records": []}
        self._target_date = target_date
        self._active_result = result
        if self.settings.operation_mode == 'scavenge':
            self._start_monitor_clock()  # 本次任务原始起点，登录/重连不能重置。

        try:
            if self.stop_event.is_set():
                raise asyncio.CancelledError
            self.status("初始化浏览器")
            page = await self.browser.start()
            login = LoginManager(
                self.settings,
                self.logger,
                selectors_path,
                status_callback=self.login_status_callback,
            )
            self._login_manager, self._booking_page = login, page
            await login.ensure_login(page)
            await self.browser.save_state()
            self.status("登录成功，1秒后自动返回抢场平台")
            self.browser.return_to_platform_after_login(1.0)

            navigator = Navigator(self.settings, self.logger)
            self._navigator = navigator
            await navigator.enter_booking_page(page)
            profile = await navigator.capture_runtime_profile(page)
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            (DATA_DIR / "runtime_profile.json").write_text(
                json.dumps(profile, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            page_lock = asyncio.Lock()
            availability = AvailabilityClient(page, self.settings.base_url, self.logger, page_lock)
            availability.check_authenticated = self._require_authenticated
            self._availability = availability

            self.settings.username = await resolve_current_user_id(
                page, self.settings.username, self.logger
            )
            if not self.settings.username:
                raise ValueError("无法从当前登录会话识别学工号，请重新登录后再试")
            if not self.settings.display_name:
                raise ValueError("正式预约前请在界面填写真实姓名")

            # 复用同一浏览器上下文/登录态，但订单查询导航在独立页面进行，
            # 不持有抢场页面锁，也不会破坏在途fetch与提交。
            order_page = await page.context.new_page()
            verifier = Verifier(order_page, self.settings.base_url, selectors_path, self.logger, asyncio.Lock())
            verifier.metrics = self.metrics
            self._verifier = verifier
            verifier.wait_authenticated = self._wait_session
            verifier.check_authenticated = self._require_authenticated
            verifier.on_session_expired = self._request_session_recovery
            verifier.current_user_id = self.settings.username
            # 只按本人预约人的唯一有效订单计数；同行和角色未知不能当作已完成。
            try:
                all_existing = await verifier.find_existing(target_date, tuple(TIME_SLOTS))
            except PermissionError:
                self._request_session_recovery()
                await self._wait_session()
                all_existing = await verifier.find_existing(target_date, tuple(TIME_SLOTS))
            owned_existing = self._set_daily_orders(all_existing)
            occupied_slots = {record.time_slot for record in owned_existing}
            requested_new = [slot for slot in self.settings.time_slots if slot not in occupied_slots]
            remaining_quota = self._quota_snapshot().remaining
            existing_records = [record for record in owned_existing if record.time_slot in self.settings.time_slots]
            records_by_slot = {record.time_slot: record for record in existing_records}
            self._records_by_slot = records_by_slot
            self._active_result = result
            self._order_monitors = OrderMonitorManager(verifier, self.logger, self._on_order_update)
            for record in existing_records:
                if should_monitor_status(record.status):
                    self._order_monitors.start(record)
            if requested_new:self._quota_snapshot().require_verified()
            if requested_new and remaining_quota==0:
                occupied_text = "、".join(sorted(occupied_slots)) or "无"
                raise BookingQuotaReachedError(
                    f"{target_date} 已作为预约人创建 {self._quota_snapshot().used} 个有效订单（{occupied_text}）；"
                    f"学校规则每天最多两个时段，当前最多还能预约 {remaining_quota} 个"
                )
            if requested_new and len(requested_new)>remaining_quota and not self.settings.allow_single_fallback:
                raise QuotaUnverifiedError(f'目标日期仅剩{remaining_quota}个预约人额度，无法同时预约所选时段；未开启单时段保底')
            reserver = Reserver(
                page, self.settings.base_url, self.settings.username, self.settings.display_name, self.logger, page_lock,
                settings=self.settings, stop_event=self.stop_event,
                on_created=self._accept_created_record, metrics=self.metrics,
            )
            self._reserver = reserver
            reserver.wait_authenticated = self._wait_session
            reserver.can_submit = self._can_submit_slot
            self._target_date = target_date
            # 先完成订单识别/配额与selector准备，再等待12:29监测窗口。
            self.status("已准备就绪")
            await self._wait_for_monitor_window()

            if not self._monitor_deadline:
                self._start_monitor_clock()
            monitor_deadline = self._monitor_deadline
            total_attempts = 0
            polls = 0
            consecutive_errors = 0
            last_status_at = 0.0
            last_reason = {slot: "尚未出现可预约场地" for slot in self.settings.time_slots}
            availability_kinds: dict[str, str] = {}
            stopped_by_user = False

            self.status("正在监测所选时段")
            if records_by_slot and self._missing_slots(records_by_slot):
                self._publish_progress(
                    result,
                    records_by_slot,
                    total_attempts,
                    "已识别现有订单，继续监测剩余时段",
                    last_reason,
                )

            self._booking_loop_active = True
            self._preparing = False
            self._publish_progress(result, records_by_slot, total_attempts, "正在监测所选时段", last_reason)
            while self._scannable_missing(records_by_slot) or self._cancel_decisions_pending:
                now_tick = perf_counter()
                if self.stop_event.is_set():
                    stopped_by_user = True
                    break
                if now_tick >= monitor_deadline:
                    break

                # 超时或已取消的时段不再视为已抢到，重新参与监测。
                expired_slots = [
                    slot
                    for slot, record in records_by_slot.items()
                    if any(marker in record.status for marker in EXPIRED_MARKERS)
                ]
                for slot in expired_slots:
                    if slot not in self._suppressed_slots:
                        records_by_slot.pop(slot)
                        last_reason[slot] = "原订单已取消或超时释放，重新进入监测"

                missing = self._scannable_missing(records_by_slot)
                if not missing:
                    await self._wait_or_stop(0.1)
                    continue
                active_time_slots = tuple(missing)
                slots_by_time = {slot: [] for slot in active_time_slots}
                availability_changed = False
                try:
                    await self._wait_session()
                    if len(missing) > 1 and hasattr(availability, "fetch_slots_batch"):
                        query_started = perf_counter()
                        batch_result = await availability.fetch_slots_batch(target_date, tuple(missing))
                        self.metrics.query_ms.append((perf_counter() - query_started) * 1000)
                        for time_slot in missing:
                            slots_by_time[time_slot] = batch_result.get(time_slot, [])
                            if slots_by_time[time_slot] and self.metrics.release_detected_at is None:
                                self.metrics.release_detected_at = datetime.now(CHINA_TZ)
                                self.metrics.detected_tick = perf_counter()
                            state = availability.state_for(time_slot)
                            previous_kind = availability_kinds.get(time_slot)
                            availability_kinds[time_slot] = state.kind
                            availability_changed = availability_changed or self._availability_state_changed(
                                previous_kind, state.kind
                            )
                            if state.kind == AVAILABILITY_FULL_CLASS:
                                self._blocked_slots.add(time_slot)
                                slots_by_time[time_slot] = []
                                last_reason[time_slot] = "体育课占用：该时段全部场地未开放，已停止抢该时段"
                            elif state.kind == AVAILABILITY_PARTIAL_CLASS:
                                last_reason[time_slot] = "部分体育课占用，继续抢剩余开放场地"
                    else:
                        for time_slot in missing:
                            if self.stop_event.is_set():
                                break
                            await self._wait_session()
                            query_started = perf_counter()
                            slots_by_time[time_slot] = await availability.fetch_slots(target_date, time_slot)
                            self.metrics.query_ms.append((perf_counter() - query_started) * 1000)
                            if slots_by_time[time_slot] and self.metrics.release_detected_at is None:
                                self.metrics.release_detected_at = datetime.now(CHINA_TZ)
                                self.metrics.detected_tick = perf_counter()
                            state = availability.state_for(time_slot)
                            previous_kind = availability_kinds.get(time_slot)
                            availability_kinds[time_slot] = state.kind
                            availability_changed = availability_changed or self._availability_state_changed(
                                previous_kind, state.kind
                            )
                            if state.kind == AVAILABILITY_FULL_CLASS:
                                self._blocked_slots.add(time_slot)
                                slots_by_time[time_slot] = []
                                last_reason[time_slot] = "体育课占用：该时段全部场地未开放，已停止抢该时段"
                            elif state.kind == AVAILABILITY_PARTIAL_CLASS:
                                last_reason[time_slot] = "部分体育课占用，继续抢剩余开放场地"
                    consecutive_errors = 0
                    polls += 1
                    self.metrics.probes = polls
                except PermissionError:
                    if self._session_error:
                        raise
                    self._request_session_recovery()
                    await self._wait_session()
                    continue  # 恢复后的旧资源/候选全部作废，重新只查尚缺时段。
                except (QuotaUnverifiedError,BookingQuotaReachedError,SubmissionRejectedError,SubmissionUncertainError):
                    raise
                except Exception as exc:
                    consecutive_errors += 1
                    if consecutive_errors == 1 or consecutive_errors % 5 == 0:
                        self.logger.warning("捡漏查询暂时失败（第 %d 次）：%s", consecutive_errors, exc)
                    backoff = min(15.0, self.settings.scavenge_interval_seconds * (2 ** min(consecutive_errors, 3)))
                    await self._wait_or_stop(min(backoff, max(0.0, monitor_deadline - perf_counter())))
                    continue

                newly_blocked = [slot for slot in missing if slot in self._blocked_slots]
                if self.stop_event.is_set():
                    stopped_by_user = True
                    break
                if newly_blocked or availability_changed:
                    if newly_blocked:
                        self.status("体育课占用时段已停止，继续处理其他目标时段")
                    else:
                        self.status("检测到部分体育课占用，继续抢开放场地")
                    self._publish_progress(
                        result,
                        records_by_slot,
                        total_attempts,
                        "已识别学校场地开放状态",
                        last_reason,
                    )

                missing = self._scannable_missing(records_by_slot)
                active_time_slots = tuple(missing)
                slots_by_time = {slot: slots_by_time.get(slot, []) for slot in active_time_slots}

                valid_records = [r for r in records_by_slot.values() if not any(m in r.status for m in EXPIRED_MARKERS)]
                if valid_records and not self.settings.allow_different_courts:
                    booked_court = valid_records[0].court_name
                    for time_slot in missing:
                        slots_by_time[time_slot] = [
                            slot for slot in slots_by_time[time_slot] if slot.court_name in booked_court
                        ]

                ranked_candidates = build_candidates(
                    slots_by_time,
                    active_time_slots,
                    self.settings.court_order,
                    self.settings.allow_different_courts,
                    self.settings.allow_single_fallback or bool(valid_records),
                    court_tiers=self.settings.court_tiers,
                    excluded_courts=self.settings.excluded_courts,
                )
                candidates = reserver.ready_candidates(ranked_candidates)

                if candidates:
                    self.logger.info("发现可预约资源，候选 %d 个；首选：%s", len(candidates), summarize(candidates, 1)[0])
                    self.status("发现空场，立即尝试预约")
                    try:
                        await self._wait_session()
                        new_records, attempts = await reserver.execute_candidates(
                            target_date,candidates,self.settings.max_submit_attempts,
                            self.settings.allow_different_courts,
                        )
                    except PermissionError:
                        self._request_session_recovery()
                        await self._wait_session()
                        continue
                    total_attempts += attempts
                    self._active_attempts = total_attempts
                    if new_records:
                        # on_created 已启动独立页面核验。不要在此等待导航回显，
                        # 否则部分成功后会阻塞剩余场次查询数秒。
                        self.status("新订单已创建，后台核验支付状态")
                        for record in new_records:
                            records_by_slot[record.time_slot] = record
                            last_reason[record.time_slot] = "已预约成功"
                            if self._order_monitors and should_monitor_status(record.status):
                                self._order_monitors.start(record)
                        notify_windows(target_date, new_records, self.logger)
                        if self._missing_slots(records_by_slot):
                            self.status("已抢到一个时段，继续监测剩余时段")
                            self._publish_progress(
                                result,
                                records_by_slot,
                                total_attempts,
                                "成功订单已保留，继续寻找剩余时段",
                                last_reason,
                            )
                    elif attempts:
                        for time_slot in missing:
                            last_reason[time_slot] = reserver.failure_reasons.get(time_slot, "预约未成功，场地可能已被占用")
                else:
                    for time_slot in missing:
                        state = availability.state_for(time_slot)
                        if ranked_candidates:
                            last_reason[time_slot] = "检测到空场，等待失败候选的安全重试窗口"
                        elif slots_by_time.get(time_slot):
                            last_reason[time_slot] = "该时段有空场，等待另一目标时段组成符合配置的双时段方案"
                        elif state.kind == AVAILABILITY_PARTIAL_CLASS:
                            last_reason[time_slot] = "部分体育课占用，当前开放场地暂无空位，继续抢场"
                        else:
                            last_reason[time_slot] = self._no_availability_message(availability)
                    displayed_reasons = (self._active_result or {}).get("missing_reasons", {})
                    if polls == 1 or any(displayed_reasons.get(s) != last_reason[s] for s in missing):
                        message = "等待失败候选的安全重试窗口，仍在监测" if ranked_candidates else self._no_availability_message(availability)
                        self.status(message)
                        self._publish_progress(
                            result, records_by_slot, total_attempts, message, last_reason
                        )

                if perf_counter() - last_status_at >= 30:
                    remaining_seconds = max(0, int(monitor_deadline - perf_counter()))
                    self.logger.info(
                        "捡漏监测进行中：尚缺 %s；剩余 %d 分 %02d 秒；查询轮次=%d",
                        "、".join(self._missing_slots(records_by_slot)),
                        remaining_seconds // 60,
                        remaining_seconds % 60,
                        polls,
                    )
                    last_status_at = perf_counter()

                interval = self._current_poll_interval()
                # 周期按每轮起点计算，避免查询耗时再叠加一个完整sleep；
                # 慢请求仍串行完成，不启动重叠查询。
                await self._wait_or_stop(min(max(0.0, interval - (perf_counter() - now_tick)), max(0.0, monitor_deadline - perf_counter())))
            self._booking_loop_active = False

            records = [records_by_slot[slot] for slot in self.settings.time_slots if slot in records_by_slot]
            missing = self._missing_slots(records_by_slot)
            completed = not missing and not self._suppressed_slots
            if not missing:
                message = "所有目标场次均已预约成功"
                self.status("目标时段均已预约，学校已确认支付" if all(is_paid_status(r.status) for r in records)
                            else '目标时段均已预约，学校订单已完成' if all(r.status=='已完成' or is_paid_status(r.status) for r in records)
                            else "目标时段均已预约，待支付" if any(is_pending_status(r.status) for r in records)
                            else '目标时段均已预约，状态待核验')
                if not self.retain_order_monitoring:
                    await self._monitor_pending_payments(result, records_by_slot, total_attempts)
                records = [records_by_slot[slot] for slot in self.settings.time_slots if slot in records_by_slot]
                missing = self._missing_slots(records_by_slot)
                if missing:
                    completed = False
                    message = "继续抢场的监测时长已结束"
                expired_slots = [
                    record.time_slot
                    for record in records
                    if any(marker in record.status for marker in EXPIRED_MARKERS)
                    and record.time_slot not in self._suppressed_slots
                ]
                if expired_slots:
                    completed = False
                    missing = expired_slots
                    for slot in expired_slots:
                        last_reason[slot] = "学校系统确认订单已取消或超时"
                    message = "学校系统已确认订单取消或超时，请查看订单状态"
                elif missing:
                    for slot in missing:
                        last_reason[slot] = "取消后选择继续抢，但监测时限内未抢到"
                else:
                    message = self._payment_completion_message(records, monitoring=self.retain_order_monitoring)
                if self._suppressed_slots:
                    completed = False
                    for slot in sorted(self._suppressed_slots):
                        if slot not in missing:
                            missing.append(slot)
                        last_reason[slot] = "原订单已取消，用户选择不再抢该时段"
                    message = "已按用户选择停止重抢：" + "、".join(sorted(self._suppressed_slots))
            elif missing and all(slot in self._blocked_slots for slot in missing):
                message = "目标时段均因体育课占用停止抢场"
                self.status("体育课占用时段已停止")
            elif stopped_by_user or self.stop_event.is_set():
                message = "用户已停止捡漏监测"
                self.status("已停止；正在汇总结果")
            elif not self._scannable_missing(records_by_slot):
                message = "已按用户选择停止抢剩余时段"
                self.status("剩余时段已停止")
            else:
                message = "已到达设定的监测时长，自动停止"
                self.status("监测超时；正在汇总结果")
            if missing:
                last_reason = {
                    slot: self._final_missing_reason(reason)
                    for slot, reason in last_reason.items()
                }
                message += "；未抢到：" + "；".join(f"{slot}（{last_reason[slot]}）" for slot in missing)

            active_record_count = sum(
                not any(marker in record.status for marker in EXPIRED_MARKERS)
                for record in records
            )
            result.update(
                ok=completed,
                partial=0 < active_record_count < len(self.settings.time_slots),
                monitoring=False,
                records=[self._record_dict(record) for record in records],
                missing=missing,
                missing_reasons={slot: last_reason[slot] for slot in missing},
                message=message,
                attempts=total_attempts,
                polls=polls,
                critical_path_ms=self.metrics.detection_to_submit_ms,
                metrics=self.metrics.as_dict(),
            )
            return result
        except asyncio.CancelledError:
            result["message"] = "任务已停止"
            self.status("已停止")
            return result
        except SubmissionUncertainError as exc:
            self.logger.warning("提交结果待核验：%s", exc)
            result["message"] = str(exc)
            result["submission_uncertain"] = True
            self.status("提交结果待核验，已暂停新预约")
            try:
                existing = await self._verifier.find_existing(target_date, tuple(TIME_SLOTS))
                for record in evaluate_quota(existing,self.settings.username,target_date).owned:
                    self._records_by_slot.setdefault(record.time_slot, record)
            except Exception as verify_error:
                self.logger.warning("恢复核验未完成：%s", verify_error)
            return result
        except BrowserLaunchError as exc:
            # 启动失败通常是 Windows 安全策略或误用了旧的受限进程；UI 只显示可操作提示。
            self.logger.error("浏览器启动失败：%s", exc)
            result["message"] = str(exc)
            result["error"] = True
            try:
                self.login_status_callback("登录失败")
            except Exception:
                pass
            self.status("浏览器启动失败")
            return result
        except BrowserNetworkAccessError as exc:
            self.logger.error("自动化浏览器网络访问被拒绝：%s", exc)
            result["message"] = str(exc)
            result["error"] = True
            try:
                self.login_status_callback("登录失败")
            except Exception:
                pass
            self.status("浏览器网络访问受阻")
            return result
        except QuotaUnverifiedError as exc:
            result.update(quota_unverified=True,message=str(exc),missing=self._missing_slots(self._records_by_slot),
                          records=[self._record_dict(r) for r in self._records_by_slot.values()])
            self.logger.warning('预约额度待核验：%s',exc)
            self.status('预约额度待核验，已暂停新预约')
            return result
        except BookingQuotaReachedError as exc:
            message = f"目标日期（{self.settings.target_date}）的预约额度已达上限：{exc}"
            self.logger.warning(message)
            quota_records = [
                self._records_by_slot[slot]
                for slot in self.settings.time_slots
                if slot in self._records_by_slot
            ]
            missing = self._missing_slots(self._records_by_slot)
            result.update(
                quota_reached=True,
                partial=bool(quota_records) and bool(missing),
                records=[self._record_dict(record) for record in quota_records],
                message=message,
                missing=missing,
                missing_reasons={slot: "目标日期的预约额度已达上限" for slot in missing},
            )
            notify_quota_reached(str(exc), self.logger)
            self.status("目标日期的预约额度已达上限，监测已停止")
            return result
        except SubmissionRejectedError as exc:
            self.logger.error("服务器拒绝提交，已立即停止：%s", exc)
            result["message"] = f"服务器拒绝提交：{exc}"
            result["submission_rejected"] = True
            self.status("身份校验失败")
            return result
        except PermissionError as exc:
            self.logger.error("登录会话已失效：%s", exc)
            result["message"] = str(exc)
            result["error"] = True
            result['missing_reasons'] = {slot:str(exc) for slot in self._missing_slots(self._records_by_slot)}
            try:
                self.login_status_callback("未登录")
            except Exception:
                pass
            self.status("登录会话已失效")
            return result
        except Exception as exc:
            self.logger.exception("任务失败：%s", exc)
            result["message"] = str(exc)
            result["error"] = True
            self.status("失败")
            return result
        finally:
            if self._session_task and not self._session_task.done():
                self._session_task.cancel()
                await asyncio.gather(self._session_task,return_exceptions=True)
            self._preparing = False
            self._booking_loop_active = False
            for task in list(self._rebook_tasks.values()):
                if not task.done():
                    task.cancel()
            if self._rebook_tasks:
                await asyncio.gather(*list(self._rebook_tasks.values()), return_exceptions=True)
            self._rebook_tasks.clear()
            result.setdefault("metrics", self.metrics.as_dict())
            self._publish_final_result(result)
            if not (self.retain_order_monitoring and self._records_by_slot and self._order_monitors):
                await self.shutdown()
            self._run_task = None

    async def shutdown(self) -> None:
        """应用退出或开始新任务时清理订单资源；页面断开不会调用。"""
        self._active_result = None
        if self._session_task and not self._session_task.done():
            self._session_task.cancel()
            await asyncio.gather(self._session_task,return_exceptions=True)
        for task in list(self._rebook_tasks.values()):
            if not task.done():
                task.cancel()
        if self._rebook_tasks:
            await asyncio.gather(*self._rebook_tasks.values(), return_exceptions=True)
        self._rebook_tasks.clear()
        if self._order_monitors:
            await self._order_monitors.shutdown()
        self._order_monitors = None
        await self.browser.close()

    def _publish_final_result(self, result: dict) -> None:
        """发布终态并先切断订单回调，防止关闭轮询时旧状态覆盖界面。"""
        result["monitoring"] = False
        result["payment_monitoring"] = bool(self.retain_order_monitoring and self._order_monitors and
            self._session_ready.is_set() and not self._session_error and
            any(should_monitor_status(r.status) for r in self._records_by_slot.values()))
        result.pop("cancel_decision_required", None)
        if self._records_by_slot:
            result["records"] = [self._record_dict(r) for r in self._records_by_slot.values()]
        result["missing"] = self._missing_slots(self._records_by_slot)
        has_failure = any(
            result.get(flag)
            for flag in ("submission_uncertain", "submission_rejected", "quota_unverified", "quota_reached", "error")
        )
        result["ok"] = not result["missing"] and bool(result.get("records")) and not has_failure
        result["missing_reasons"] = {
            slot: self._final_missing_reason(result.get("missing_reasons", {}).get(slot, "监测已停止，尚未预约成功"))
            for slot in result["missing"]
        }
        result["partial"] = bool([r for r in result.get("records", []) if not any(m in r.get("status", "") for m in EXPIRED_MARKERS)]) and bool(result["missing"])
        result["metrics"] = self.metrics.as_dict()
        result.update(monitor_started_at=self._monitor_started_at,monitor_deadline_at=self._monitor_deadline_at,
                      waiting_login=False)
        self._active_result = dict(result) if self.retain_order_monitoring else None
        try:
            self.result_callback(result)
        except Exception:
            pass

    @staticmethod
    def _record_dict(record: BookingRecord) -> dict:
        return {
            "time_slot": record.time_slot,
            "court_name": record.court_name,
            "order_id": record.order_id,
            "status": record.status,
            "submitted_at": record.submitted_at.isoformat(timespec="milliseconds"),
            "confirmed_at": record.confirmed_at.isoformat(timespec="milliseconds") if record.confirmed_at else None,
            "payment_deadline": record.payment_deadline.isoformat(timespec="seconds") if record.payment_deadline else None,
            "origin": record.origin,
            "status_checked_at": record.status_checked_at.isoformat(timespec="seconds") if record.status_checked_at else None,
            "server_time_at_submit": record.server_time_at_submit.isoformat(timespec="seconds") if record.server_time_at_submit else None,
            "reservation_date": record.reservation_date,
            "payment_deadline_source": record.payment_deadline_source,
            "role": record.role,
            "role_evidence": record.role_evidence,
        }

    @staticmethod
    def _payment_completion_message(records: list[BookingRecord], monitoring: bool = False) -> str:
        if records and all(is_paid_status(record.status) for record in records):
            return "所有订单已由学校系统确认为已支付"
        if records and all(r.status=='已完成' or is_paid_status(r.status) for r in records):
            return '学校订单已完成，当前无待支付订单'
        if monitoring:
            return "目标时段订单已创建，正在独立同步支付状态"
        return "预约已创建；自动状态同步已停止，当前显示最后核验结果，请以学校系统为准"

    def _on_order_update(self, _record: BookingRecord) -> None:
        """任一订单更新都立即向 UI 发布，不等待其他订单。"""
        if self._active_result is None:
            return
        current = self._records_by_slot.get(_record.time_slot)
        if current is not _record:
            return
        self.metrics.record_confirmations([_record])
        self._warn_payment_due_soon([_record])
        cancellation_key = _record.order_id or f"{_record.time_slot}:{_record.submitted_at}"
        cancel_required = any(marker in _record.status for marker in CANCELLED_MARKERS)
        new_cancel = cancel_required and cancellation_key not in self._cancelled_order_ids and not self.stop_event.is_set() and perf_counter() < self._monitor_deadline
        if new_cancel:
            self._cancelled_order_ids.add(cancellation_key)
            # 用户在学校系统取消后先暂停重抢，等待界面询问。
            self._suppressed_slots.add(_record.time_slot)
            self._cancel_decisions_pending.add(_record.time_slot)
        progress = dict(self._active_result)
        progress.pop("cancel_decision_required", None)
        progress.update(
            records=[
                self._record_dict(self._records_by_slot[slot])
                for slot in self.settings.time_slots
                if slot in self._records_by_slot
            ],
            payment_status_checked_at=datetime.now(CHINA_TZ).isoformat(timespec="seconds"),
            attempts=self._active_attempts,
        )
        self._apply_task_state(progress, self._records_by_slot)
        if new_cancel:
            progress["cancel_decision_required"] = {
                "time_slot": _record.time_slot,
                "order_id": _record.order_id,
            }
        active_records = list(self._records_by_slot.values())
        if active_records and all(is_paid_status(record.status) for record in active_records) and not any(
            progress.get(flag) for flag in ('submission_uncertain','submission_rejected','quota_reached','quota_unverified','error')):
            progress["message"] = "订单已由学校系统确认为已支付"
        self._active_result = progress
        try:
            self.result_callback(progress)
        except Exception:
            pass

    def _publish_progress(
        self,
        result: dict,
        records_by_slot: dict[str, BookingRecord],
        attempts: int,
        message: str,
        missing_reasons: dict[str, str] | None = None,
    ) -> None:
        missing = self._missing_slots(records_by_slot)
        progress = dict(result)
        progress.update(
            records=[
                self._record_dict(records_by_slot[slot])
                for slot in self.settings.time_slots
                if slot in records_by_slot
            ],
            missing=missing,
            missing_reasons={
                slot: (missing_reasons or {}).get(slot, "尚未出现可预约场地")
                for slot in missing
            },
            attempts=attempts,
            message=message,
            metrics=self.metrics.as_dict(),
        )
        progress.pop("cancel_decision_required", None)
        self._apply_task_state(progress, records_by_slot)
        # 后续支付状态回调必须以这份实时结果为底稿，不能丢失尚未抢到的场次。
        self._active_result = progress
        try:
            self.result_callback(progress)
        except Exception:
            pass

    def _missing_slots(self, records_by_slot: dict[str, BookingRecord]) -> list[str]:
        return [
            slot
            for slot in self.settings.time_slots
            if slot not in records_by_slot or any(m in records_by_slot[slot].status for m in EXPIRED_MARKERS)
        ]

    def _scannable_missing(self, records_by_slot: dict[str, BookingRecord]) -> list[str]:
        return [slot for slot in self._missing_slots(records_by_slot) if slot not in self._blocked_slots and slot not in self._suppressed_slots]

    def _accept_created_record(self, record: BookingRecord) -> None:
        # 接口订单号是创建证据，必须先保留；后续核验异常不能丢掉部分成功。
        if self._daily_orders is not None:
            # 独立于目标时段字典保存引用；取消/释放后也不能凭移除操作推断额度返还。
            self._daily_orders = [r for r in self._daily_orders if r.order_id != record.order_id]
            self._daily_orders.append(record)
        self._records_by_slot[record.time_slot] = record
        if self._order_monitors:
            self._order_monitors.start(record)
        if self._active_result is not None:
            self._publish_progress(self._active_result, self._records_by_slot, self._active_attempts,
                                   "已创建订单，正在核验；成功订单已保留", self._active_result.get("missing_reasons"))

    def _apply_task_state(self, result: dict, records: dict[str, BookingRecord]) -> None:
        """统一任务/订单状态来源；订单轮询不等同于空场扫描。"""
        missing = self._missing_slots(records)
        active = not self.stop_event.is_set()
        authenticated = self._session_ready.is_set() and not self._session_error
        scanning = active and authenticated and bool(self._scannable_missing(records)) and (
            self._booking_loop_active or any(not t.done() for t in self._rebook_tasks.values())
        )
        result.update(ok=not missing, missing=missing, partial=bool(len(records) - sum(
            any(m in r.status for m in EXPIRED_MARKERS) for r in records.values()
        )) and bool(missing), monitoring=scanning,
            payment_monitoring=bool(authenticated and (active or self.retain_order_monitoring) and self._order_monitors and any(should_monitor_status(r.status) for r in records.values())),
            waiting_login=not self._session_ready.is_set() and not self._session_error,
            monitor_started_at=self._monitor_started_at,monitor_deadline_at=self._monitor_deadline_at)
        reasons = dict(result.get("missing_reasons", {}))
        for slot in missing:
            if not authenticated:
                reasons[slot] = self._session_error or '登录已失效，等待重新登录；已暂停查询与预约'
            elif slot in self._cancel_decisions_pending:
                reasons[slot] = "原订单已取消，等待选择是否继续抢"
            elif slot in self._suppressed_slots:
                reasons[slot] = "原订单已取消，已选择不再抢该时段"
            elif not scanning:
                reasons[slot] = self._final_missing_reason(reasons.get(slot, "监测已停止，尚未预约成功"))
        result["missing_reasons"] = {s: reasons.get(s, "尚未出现可预约场地") for s in missing}

    @staticmethod
    def _final_missing_reason(reason: str) -> str:
        if "部分体育课占用" in reason and ("继续抢" in reason or "持续监测" in reason):
            return "部分体育课占用；监测已停止，未抢到可预约场地"
        if "仍在持续监测" in reason or "继续监测" in reason or "倒计时等待" in reason:
            return "监测已停止，未发现可预约场地"
        return reason

    @staticmethod
    def _availability_state_changed(previous: str | None, current: str) -> bool:
        return current in {AVAILABILITY_FULL_CLASS, AVAILABILITY_PARTIAL_CLASS} and previous != current

    async def _rebook_cancelled_slot(self, time_slot: str) -> None:
        """主抢场循环结束后，用户选择“继续抢”时单独恢复该时段。"""
        try:
            while (
                not self.stop_event.is_set()
                and perf_counter() < self._monitor_deadline
                and time_slot not in self._records_by_slot
                and time_slot not in self._suppressed_slots
            ):
                round_started = perf_counter()
                try:
                    await self._wait_session()
                    query_started = perf_counter()
                    slots = await self._availability.fetch_slots(self._target_date, time_slot)
                    self.metrics.query_ms.append((perf_counter() - query_started) * 1000)
                    if not self.settings.allow_different_courts:
                        other = next((r for s, r in self._records_by_slot.items() if s != time_slot and not any(m in r.status for m in EXPIRED_MARKERS)), None)
                        if other:
                            slots = [s for s in slots if s.court_name in other.court_name]
                    state = self._availability.state_for(time_slot)
                    if state.kind == AVAILABILITY_FULL_CLASS:
                        self._blocked_slots.add(time_slot)
                        if self._active_result is not None:
                            self._publish_progress(
                                self._active_result,
                                self._records_by_slot,
                                self._active_attempts,
                                "体育课占用，该时段已停止抢场",
                                {time_slot: "体育课占用：该时段全部场地未开放，已停止抢该时段"},
                            )
                        return
                    plans = self._reserver.ready_candidates(build_candidates(
                        {time_slot: slots},
                        (time_slot,),
                        self.settings.court_order,
                        True,
                        True,
                        court_tiers=self.settings.court_tiers,
                        excluded_courts=self.settings.excluded_courts,
                    ))
                    if plans:
                        records, attempts = await self._reserver.execute_candidates(
                            self._target_date,
                            plans,
                            self.settings.max_submit_attempts,
                            True,
                        )
                        self._active_attempts += attempts
                        if records:
                            verified = records  # 独立订单监测器已立即启动真实核验。
                            record = verified[0]
                            self._records_by_slot[time_slot] = record
                            if self._order_monitors and should_monitor_status(record.status):
                                self._order_monitors.start(record)
                            notify_windows(self._target_date, verified, self.logger)
                            self.logger.info("已重新抢到 %s %s", time_slot, record.court_name)
                            if self._active_result is not None:
                                self._publish_payment_progress(self._active_result, self._records_by_slot, self._active_attempts)
                            return
                except asyncio.CancelledError:
                    raise
                except PermissionError:
                    if self._session_error:
                        self.stop_event.set()
                        return
                    self._request_session_recovery()
                    await self._wait_session()
                except (SubmissionUncertainError, SubmissionRejectedError, BookingQuotaReachedError, QuotaUnverifiedError) as exc:
                    self.stop_event.set()
                    if self._active_result is not None:
                        self._active_result["message"] = str(exc)
                        flag = "submission_uncertain" if isinstance(exc, SubmissionUncertainError) else (
                            "quota_reached" if isinstance(exc, BookingQuotaReachedError) else
                            "quota_unverified" if isinstance(exc,QuotaUnverifiedError) else "submission_rejected")
                        self._active_result[flag] = True
                        self._active_result["missing_reasons"] = {
                            s: str(exc) for s in self._missing_slots(self._records_by_slot)}
                    self.logger.warning("补齐时段已暂停：%s", exc)
                    if isinstance(exc, BookingQuotaReachedError):
                        notify_quota_reached(f"{self._target_date}：{exc}", self.logger)
                    self.status("提交已暂停，请检查学校订单")
                    return
                except Exception as exc:
                    self.logger.warning("继续抢 %s 时查询暂时失败：%s", time_slot, exc)
                await self._wait_or_stop(max(0, self._current_poll_interval() - (perf_counter() - round_started)))
        finally:
            self._rebook_tasks.pop(time_slot, None)
            if self._active_result is not None:
                self._publish_payment_progress(self._active_result, self._records_by_slot, self._active_attempts)

    def _current_poll_interval(self, now: datetime | None = None) -> float:
        if self.settings.operation_mode == "scavenge":
            return max(0.8, min(10.0, self.settings.scavenge_interval_seconds))
        now = now or datetime.now(CHINA_TZ)
        wall_time = now.timetz().replace(tzinfo=None)
        if time(12, 29, 55) <= wall_time <= time(12, 30, 5):
            # 黄金 10 秒与 Android 对齐为 250-300ms 随机抖动，避免 50 人齐发触发学校限流。
            return round(random.uniform(0.25, 0.30), 3)
        if time(12, 29) <= wall_time <= time(12, 32):
            return max(0.25, min(1.0, self.settings.probe_interval_ms / 1000))
        return max(0.8, min(10.0, self.settings.scavenge_interval_seconds))

    def _can_submit_slot(self, slot) -> bool:
        # 锁内最终检查：恢复会话后发现的订单立即阻止旧候选重复预约。
        self._require_authenticated()
        if slot.time_slot not in self._scannable_missing(self._records_by_slot):
            return False
        if self._daily_orders is not None and self._quota_snapshot().require_verified()==0:
            raise BookingQuotaReachedError('本人作为预约人的有效订单已达两场，已阻止重复提交')
        if not self.settings.allow_different_courts:
            existing = [r for r in self._records_by_slot.values() if not any(m in r.status for m in EXPIRED_MARKERS)]
            if any(slot.court_name not in r.court_name for r in existing):
                return False
        return True

    def _set_daily_orders(self,records):
        fresh=list(records)
        ids={r.order_id for r in fresh}
        absent=[r for r in self._daily_orders or [] if r.order_id not in ids]
        self._daily_orders=fresh+absent
        self._missing_daily_order_ids={r.order_id for r in absent if r.role=='预约人'}
        report=self._quota_snapshot()
        if self._active_result is not None:
            self._active_result['participation_records']=[self._record_dict(r) for r in report.companions]
        return list(report.owned)

    def _quota_snapshot(self):
        # 在途成功订单马上纳入，不能补齐第二场时漏掉第一场；同订单用最新核验状态覆盖。
        base=evaluate_quota(self._daily_orders or [],self.settings.username,self._target_date)
        if base.remaining is None:return base
        if getattr(self,'_missing_daily_order_ids',set()):
            return replace(base,remaining=None,reason='已知本人订单未在学校列表完整回显，已暂停新预约并保留订单')
        values=list(self._daily_orders or [])
        for r in self._records_by_slot.values():
            values=[old for old in values if old.order_id!=r.order_id]
            values.append(r)
        return evaluate_quota(values,self.settings.username,self._target_date)

    def _require_authenticated(self) -> None:
        # 已排队请求获得导航锁后再同步检查；不能持锁等待，否则恢复核验会死锁。
        if asyncio.current_task() is self._session_task or asyncio.current_task() in self._session_operations:
            return
        if not self._session_ready.is_set() or self._session_error:
            raise PermissionError(self._session_error or '登录已失效，查询与预约已暂停')

    def _start_monitor_clock(self) -> None:
        if self._monitor_deadline:
            return
        started = datetime.now(CHINA_TZ)
        self._monitor_deadline = perf_counter() + self.settings.monitor_duration_seconds
        self._monitor_started_at = started.isoformat(timespec='seconds')
        self._monitor_deadline_at = (started+timedelta(seconds=self.settings.monitor_duration_seconds)).isoformat(timespec='seconds')

    def _request_session_recovery(self) -> None:
        """资源页与订单页共用一次恢复；先关闭认证闸门，不在订单导航锁内登录。"""
        if self._session_task and not self._session_task.done():
            return
        if self._session_error:
            return
        self._session_ready.clear()
        self.login_status_callback('未登录')
        self.status('等待重新登录：查询与预约已暂停，请在学校登录窗口完成验证')
        if self._active_result is not None:
            self._publish_payment_progress(self._active_result,self._records_by_slot,self._active_attempts)
        self._session_task = asyncio.create_task(self._recover_session(),name='szu-session-recovery')

    async def _wait_session(self) -> None:
        if asyncio.current_task() is self._session_task or asyncio.current_task() in self._session_operations:
            return  # 恢复任务自己可正常核验订单，其他查询仍被闸门阻止。
        if not self._session_ready.is_set():
            opened = asyncio.create_task(self._session_ready.wait())
            stopped = asyncio.create_task(self.stop_event.wait())
            try:
                await asyncio.wait([opened,stopped],timeout=self._recovery_remaining(),
                                   return_when=asyncio.FIRST_COMPLETED)
            finally:
                opened.cancel(); stopped.cancel()
                await asyncio.gather(opened,stopped,return_exceptions=True)
            if self.stop_event.is_set():
                raise asyncio.CancelledError
            if not self._session_ready.is_set():
                raise PermissionError('监测时长已到，登录尚未恢复；成功订单已保留')
        if self._session_error:
            raise getattr(self,'_session_failure',None) or PermissionError(self._session_error)

    async def _bounded_recovery(self, operation):
        """人工登录、导航、核验均受原截止时间和用户停止约束。"""
        task = asyncio.create_task(operation)
        self._session_operations.add(task)
        stopped = asyncio.create_task(self.stop_event.wait())
        try:
            done,_ = await asyncio.wait([task,stopped],timeout=self._recovery_remaining(),
                                        return_when=asyncio.FIRST_COMPLETED)
            if self.stop_event.is_set():
                raise asyncio.CancelledError
            if task not in done or (self._monitor_deadline and perf_counter() >= self._monitor_deadline):
                raise TimeoutError('监测时长已到，登录尚未恢复')
            return await task
        finally:
            if not task.done(): task.cancel()
            stopped.cancel()
            await asyncio.gather(task,stopped,return_exceptions=True)
            self._session_operations.discard(task)

    def _recovery_remaining(self) -> float:
        if self._monitor_deadline:
            return max(0,self._monitor_deadline-perf_counter())
        # 集中抢场预热期还未进入原有监测窗口，不改变它的计时起点。
        return max(0,(expected_release_at(self.settings.target_date)-datetime.now(CHINA_TZ)).total_seconds()) + self.settings.monitor_duration_seconds

    async def _recover_session(self) -> None:
        try:
            # 每次任务最多三次普通登录恢复，验证码/短信验证仍只等待人工。
            while self._session_attempts < 3:
                self._session_attempts += 1
                try:
                    self.status('等待重新登录：请在学校登录窗口完成验证，原监测截止时间不变')
                    if hasattr(self.browser,'show_login_window'):
                        await self._bounded_recovery(self.browser.show_login_window())
                    await self._bounded_recovery(self._navigator.enter_booking_page(self._booking_page))
                    await self._bounded_recovery(self._login_manager.ensure_login(self._booking_page))
                    await self._bounded_recovery(self._navigator.enter_booking_page(self._booking_page))
                    identity = await self._bounded_recovery(resolve_current_user_id(
                        self._booking_page,'',self.logger))
                    if not identity:
                        raise SubmissionRejectedError('重新登录后无法确认当前账号身份，已停止预约；请重新登录后再试')
                    if identity != self.settings.username:
                        raise SubmissionRejectedError('重新登录的账号与本次任务账号不同，已停止预约')
                    existing = await self._bounded_recovery(self._verifier.find_existing(
                        self._target_date,tuple(TIME_SLOTS)))
                    existing = self._set_daily_orders(existing)
                    occupied = {r.time_slot for r in existing}
                    for record in existing:
                        if record.time_slot not in self.settings.time_slots: continue
                        old = self._records_by_slot.get(record.time_slot)
                        if old and old.order_id == record.order_id:
                            old.status,old.status_checked_at = record.status,record.status_checked_at
                            if record.payment_deadline: old.payment_deadline = record.payment_deadline
                            self._on_order_update(old)
                        else:
                            self._records_by_slot[record.time_slot] = record
                            if self._order_monitors: self._order_monitors.start(record)
                    # 缺少回显不能删除已创建订单；逐订单核验其真实终态。
                    for record in list(self._records_by_slot.values()):
                        if record.time_slot not in occupied:
                            try:
                                await self._bounded_recovery(self._verifier.refresh_one(record))
                                self._on_order_update(record)
                            except LookupError:
                                self.logger.warning('已创建订单暂未回显，保留订单并继续核验')
                    needed = [s for s in self._scannable_missing(self._records_by_slot) if s not in occupied]
                    if needed:self._quota_snapshot().require_verified()
                    if needed and self._quota_snapshot().remaining==0:
                        raise BookingQuotaReachedError('目标日期的预约额度已达上限，恢复登录后已重新核验')
                    await self._bounded_recovery(self.browser.save_state())
                    self._session_ready.set()
                    self.login_status_callback('已登录')
                    self.browser.return_to_platform_after_login(1.0)
                    self.status('正在监测所选时段：登录已恢复，继续处理尚未预约的时段')
                    if self._active_result is not None:
                        self._publish_payment_progress(self._active_result,self._records_by_slot,self._active_attempts)
                    return
                except (TimeoutError,BookingQuotaReachedError,SubmissionRejectedError,QuotaUnverifiedError):
                    raise
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.logger.warning('正常登录恢复未完成（%d/3）：%s',self._session_attempts,exc)
                    if self._session_attempts < 3:
                        await self._wait_or_stop(min(5.0,2.0*self._session_attempts))
            raise PermissionError('登录恢复未成功，已暂停认证请求；请重新启动并完成学校登录')
        except asyncio.CancelledError:
            self._session_error = '重新登录已中止，成功订单已保留'
        except Exception as exc:
            self._session_error = f'登录恢复未完成：{exc}'
            self._session_failure = exc if isinstance(exc,(BookingQuotaReachedError,SubmissionRejectedError,QuotaUnverifiedError)) else PermissionError(self._session_error)
            self.login_status_callback('已登录' if isinstance(exc,QuotaUnverifiedError) else '登录失败')
        finally:
            if self._session_error:
                if self._order_monitors: await self._order_monitors.shutdown()
                self._session_ready.set()
                if self._active_result is not None:
                    self._publish_payment_progress(self._active_result,self._records_by_slot,self._active_attempts)


    def _no_availability_message(self, availability: AvailabilityClient) -> str:
        release_at = expected_release_at(self.settings.target_date)
        now = datetime.now(CHINA_TZ)
        label = "明天场次" if self.settings.target_date > now.date() else "当天场次"
        expected = release_at.strftime("%m月%d日 %H:%M")
        if now < release_at:
            return f"{label}尚未放出，预计 {expected} 开放，程序正在倒计时等待"
        if availability.last_notice:
            return f"当前暂无可预约场地（{availability.last_notice}）"
        return "当前暂无可预约场地"

    async def _wait_or_stop(self, seconds: float) -> None:
        if seconds <= 0:
            return
        try:
            await asyncio.wait_for(self.stop_event.wait(), timeout=seconds)
        except asyncio.TimeoutError:
            pass

    async def _monitor_pending_payments(
        self,
        result: dict,
        records_by_slot: dict[str, BookingRecord],
        attempts: int,
    ) -> None:
        """预约完成后继续监测订单；已支付订单每 5 秒静默核验后续取消。"""
        while not self.stop_event.is_set() and perf_counter() < self._monitor_deadline:
            records = list(records_by_slot.values())
            active_rebook = any(not task.done() for task in self._rebook_tasks.values())
            if (
                not any(should_monitor_status(record.status) for record in records)
                and not self._cancel_decisions_pending
                and not active_rebook
            ):
                break
            self._warn_payment_due_soon(records)
            # 已支付订单仍在后台轮询，但前端只展示待支付倒计时。
            self._publish_payment_progress(result, records_by_slot, self._active_attempts)
            await self._wait_or_stop(1.0)
        if all(not is_pending_status(record.status) for record in records_by_slot.values()):
            self.status("订单后台监测已结束")

    def _publish_payment_progress(
        self,
        result: dict,
        records_by_slot: dict[str, BookingRecord],
        attempts: int,
    ) -> None:
        progress = dict(self._active_result or result)
        progress.pop("cancel_decision_required", None)
        progress.update(
            records=[
                self._record_dict(records_by_slot[slot])
                for slot in self.settings.time_slots
                if slot in records_by_slot
            ],
            attempts=attempts,
            message="正在同步学校订单状态；成功订单不会重复提交",
            metrics=self.metrics.as_dict(),
        )
        self._apply_task_state(progress, records_by_slot)
        if not progress["monitoring"] and not progress["payment_monitoring"]:
            progress["message"] = "监测已停止，成功订单已保留；支付状态以学校系统为准"
        elif progress["monitoring"]:
            progress["message"] = "成功订单已保留，继续寻找尚未预约的时段"
        if any(progress.get(flag) for flag in ("submission_uncertain", "quota_reached", "quota_unverified", "submission_rejected", "error")):
            progress["message"] = (self._active_result or result).get("message", progress["message"])
        self._active_result = progress
        try:
            self.result_callback(progress)
        except Exception:
            pass

    def _warn_payment_due_soon(self, records: list[BookingRecord]) -> None:
        now = datetime.now(CHINA_TZ)
        for record in records:
            if not is_pending_status(record.status) or not record.payment_deadline:
                continue
            remaining = (record.payment_deadline - now).total_seconds()
            key = record.order_id or record.time_slot
            if 0 < remaining < 10 * 60 and key not in self._payment_warning_sent:
                self._payment_warning_sent.add(key)
                self.logger.warning("%s 支付剩余不足10分钟，请尽快支付", record.time_slot)
                notify_payment_due_soon(record, self.logger)
