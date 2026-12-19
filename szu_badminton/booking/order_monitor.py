from __future__ import annotations

import asyncio
from time import perf_counter
from typing import Callable

from booking.models import BookingRecord
from booking.payment import (
    is_monitor_terminal_status,
    is_pending_status,
    should_monitor_status,
)


RecordCallback = Callable[[BookingRecord], None]


class OrderMonitor:
    """一个订单一个控制器：倒计时、轮询和清理互不干扰。"""

    def __init__(
        self,
        record: BookingRecord,
        verifier,
        logger,
        on_update: RecordCallback,
        poll_interval: float = 5.0,
    ) -> None:
        self.record = record
        self.verifier = verifier
        self.logger = logger
        self.on_update = on_update
        self.poll_interval = poll_interval
        self._task: asyncio.Task | None = None
        self._request_lock = asyncio.Lock()
        self._stop_event = asyncio.Event()

    @property
    def key(self) -> str:
        return self.record.order_id or self.record.time_slot

    @property
    def done(self) -> bool:
        return is_monitor_terminal_status(self.record.status) or (
            self._task is not None and self._task.done()
        )

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._run(), name=f"payment-{self.key}")
        self._notify()

    async def _run(self) -> None:
        try:
            while not self._stop_event.is_set() and should_monitor_status(self.record.status):
                started = perf_counter()
                # 本地截止时间仅用于提醒，不能据此释放订单或重抢时段。
                # 支付、取消、超时全部由下一次真实状态核验确定。
                try:
                    # 同一订单上一次请求未返回时，锁会阻止重复请求。
                    previous_status = self.record.status
                    await self._refresh()
                    # 已支付订单保持后台静默轮询；仅在状态变化（尤其取消）时刷新前端。
                    if is_pending_status(previous_status) or self.record.status != previous_status:
                        self._notify()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.logger.warning("订单 %s 支付状态轮询暂时失败，5秒后继续：%s", self.key, exc)

                if is_monitor_terminal_status(self.record.status):
                    break
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=max(0.01, self.poll_interval - (perf_counter() - started)))
                except asyncio.TimeoutError:
                    pass
        finally:
            self._notify()

    async def _refresh(self) -> BookingRecord:
        async with self._request_lock:
            return await self.verifier.refresh_one(self.record)

    async def refresh_now(self) -> BookingRecord:
        """用户确认已支付时立即核验，并与后台轮询共用同一把请求锁。"""
        await self._refresh()
        self._notify()
        return self.record

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task and not self._task.done():
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    def _notify(self) -> None:
        try:
            self.on_update(self.record)
        except Exception:
            pass


class OrderMonitorManager:
    def __init__(self, verifier, logger, on_update: RecordCallback) -> None:
        self.verifier = verifier
        self.logger = logger
        self.on_update = on_update
        self.monitors: dict[str, OrderMonitor] = {}

    def start(self, record: BookingRecord) -> OrderMonitor:
        # 只移除已经结束的任务，不遗留在途请求；已支付但仍静默监测的订单保留。
        for old_key, old in list(self.monitors.items()):
            if old._task is not None and old._task.done():
                self.monitors.pop(old_key)
        key = record.order_id or record.time_slot
        monitor = self.monitors.get(key)
        if monitor is None:
            monitor = OrderMonitor(record, self.verifier, self.logger, self.on_update)
            self.monitors[key] = monitor
        monitor.start()
        return monitor

    async def refresh_now(self, order_id: str) -> BookingRecord | None:
        monitor = self.monitors.get(order_id)
        return await monitor.refresh_now() if monitor else None

    async def shutdown(self) -> None:
        await asyncio.gather(*(monitor.stop() for monitor in self.monitors.values()), return_exceptions=True)
        self.monitors.clear()
