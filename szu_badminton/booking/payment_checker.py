from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Callable

from booking.browser import BrowserManager
from booking.login import LoginManager
from booking.models import BookingRecord
from booking.verifier import Verifier
from config.settings import AppSettings


class PaymentStatusChecker:
    """任务停止后重新打开学校系统，对单个订单执行一次真实状态核验。"""
    _browser_lock = asyncio.Lock()

    def __init__(
        self,
        settings: AppSettings,
        logger,
        login_status_callback: Callable[[str], None] | None = None,
        browser_factory=BrowserManager,
        login_factory=LoginManager,
        verifier_factory=Verifier,
    ) -> None:
        self.settings = settings
        self.logger = logger
        self.login_status_callback = login_status_callback or (lambda _value: None)
        self.browser_factory = browser_factory
        self.login_factory = login_factory
        self.verifier_factory = verifier_factory

    async def check(self, record: BookingRecord) -> BookingRecord:
        # 多订单同时点核验时顺序复用工作流，避免同时启动多个浏览器。
        async with self._browser_lock:
            return await self._check_locked(record)

    async def _check_locked(self, record: BookingRecord) -> BookingRecord:
        selectors_path = Path(__file__).resolve().parents[1] / "config" / "selectors.json"
        browser = self.browser_factory(self.settings, self.logger)
        try:
            page = await browser.start()
            login = self.login_factory(
                self.settings,
                self.logger,
                selectors_path,
                self.login_status_callback,
            )
            await login.ensure_login(page)
            await browser.save_state()
            verifier = self.verifier_factory(
                page,
                self.settings.base_url,
                selectors_path,
                self.logger,
                asyncio.Lock(),
            )
            await verifier.refresh_one(record)
            self.logger.info("已重新打开学校系统核验订单 %s：%s", record.order_id, record.status)
            return record
        finally:
            await browser.close()
