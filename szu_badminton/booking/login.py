from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Callable

from playwright.async_api import Page

from config.settings import AppSettings


class LoginManager:
    def __init__(
        self,
        settings: AppSettings,
        logger,
        selectors_path: Path,
        status_callback: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings
        self.logger = logger
        self.selectors = json.loads(selectors_path.read_text(encoding="utf-8"))
        self.status_callback = status_callback or (lambda _: None)

    def _status(self, value: str) -> None:
        try:
            self.status_callback(value)
        except Exception:
            pass

    async def _first_visible(self, page: Page, selectors: list[str]):
        for selector in selectors:
            locator = page.locator(selector).first
            try:
                if await locator.is_visible(timeout=500):
                    return locator
            except Exception:
                continue
        return None

    async def is_authenticated(self, page: Page) -> bool:
        auth = self.selectors["authenticated"]
        if auth["url_contains"] not in page.url or "authserver" in page.url:
            return False
        body = await page.locator("body").inner_text(timeout=5_000)
        return any(text in body for text in auth["page_text_any"])

    async def ensure_login(self, page: Page) -> None:
        self._status("检测中")
        try:
            # BrowserManager 已完成首次网络检查并打开目标页；仅兼容外部传入空白页。
            if page.url in ("", "about:blank"):
                await page.goto(self.settings.app_url, wait_until="domcontentloaded")
            if await self.is_authenticated(page):
                self.logger.info("已恢复登录状态")
                self._status("已登录")
                return

            body = await page.locator("body").inner_text(timeout=8_000)
            verification = self.selectors["login"]["verification_text"]
            has_verification = any(text in body for text in verification)

            username = await self._first_visible(page, self.selectors["login"]["username"])
            password = await self._first_visible(page, self.selectors["login"]["password"])
            submit = await self._first_visible(page, self.selectors["login"]["submit"])

            self._status("未登录")
            if username and password and self.settings.username and self.settings.password and not has_verification:
            # 仅填充普通统一认证表单；验证码/二次认证绝不自动处理。
                await username.fill(self.settings.username)
                await password.fill(self.settings.password)
                if submit:
                    await submit.click()
                    self.logger.info("已提交统一认证表单，等待登录结果")
            else:
                reason = "检测到验证码或二次认证" if has_verification else "需要人工登录或未配置账号环境变量"
                self.logger.warning("%s，请在浏览器中完成；程序正在等待", reason)

            deadline = asyncio.get_running_loop().time() + 600
            while asyncio.get_running_loop().time() < deadline:
                await asyncio.sleep(1)
                try:
                    if await self.is_authenticated(page):
                    # 一旦确认登录立即落盘，避免 UI 客户端断线使后续流程来不及保存。
                        self.settings.storage_state_path.parent.mkdir(parents=True, exist_ok=True)
                        await page.context.storage_state(path=str(self.settings.storage_state_path))
                        self.logger.info("人工/自动登录完成")
                        self._status("已登录")
                        return
                except Exception:
                    pass
            raise TimeoutError("10 分钟内未检测到登录完成")
        except Exception:
            self._status("登录失败")
            raise
