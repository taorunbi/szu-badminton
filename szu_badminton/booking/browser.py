from __future__ import annotations

import asyncio
import os
from pathlib import Path

from playwright.async_api import Browser, BrowserContext, Page, Playwright, async_playwright

from config.settings import AppSettings, DATA_DIR


def is_network_access_denied(exc: Exception) -> bool:
    return "ERR_NETWORK_ACCESS_DENIED" in str(exc).upper()


def browser_base_url_candidates(base_url: str) -> list[str]:
    normalized = base_url.rstrip("/")
    if normalized.lower() == "https://ehall.szu.edu.cn":
        return [normalized, "https://ehall-443.webvpn.szu.edu.cn"]
    return [normalized]


class BrowserManager:
    """管理唯一浏览器实例；关键路径不会重建浏览器。"""

    def __init__(self, settings: AppSettings, logger) -> None:
        self.settings = settings
        self.logger = logger
        self.playwright: Playwright | None = None
        self.browser: Browser | None = None
        self.context: BrowserContext | None = None
        self.page: Page | None = None
        self._return_task: asyncio.Task | None = None

    @staticmethod
    def _system_browser_candidates() -> list[tuple[str, dict[str, str]]]:
        """返回稳定浏览器候选；显式配置优先，其次 Edge、Chrome，最后 Playwright Chromium。"""
        configured = os.getenv("SZU_BROWSER_EXECUTABLE", "").strip()
        if configured:
            return [("用户指定浏览器", {"executable_path": configured})]

        candidates: list[tuple[str, dict[str, str]]] = []
        if os.name == "nt":
            roots = [
                (
                    "Microsoft Edge",
                    Path(os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)"))
                    / "Microsoft/Edge/Application/msedge.exe",
                ),
                (
                    "Microsoft Edge",
                    Path(os.getenv("ProgramFiles", r"C:\Program Files"))
                    / "Microsoft/Edge/Application/msedge.exe",
                ),
                (
                    "Google Chrome",
                    Path(os.getenv("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
                ),
                (
                    "Google Chrome",
                    Path(os.getenv("ProgramFiles", r"C:\Program Files"))
                    / "Google/Chrome/Application/chrome.exe",
                ),
            ]
            seen: set[str] = set()
            for label, path in roots:
                path_text = str(path)
                if path.is_file() and path_text.lower() not in seen:
                    candidates.append((label, {"executable_path": path_text}))
                    seen.add(path_text.lower())

        # 安装版浏览器更少被 Windows 安全策略拦截；Playwright 自带版本作为最终兜底。
        candidates.append(("Playwright Chromium", {}))
        return candidates

    async def start(self) -> Page:
        # 手机已在本主机完成正常认证时复用此实例，不新建独立登录会话。
        if self.page and not self.page.is_closed() and self.context:
            return self.page
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.playwright = await async_playwright().start()
        launch_args = ["--disable-background-timer-throttling", "--disable-renderer-backgrounding"]
        state: str | None = None
        if self.settings.storage_state_path.exists():
            state = str(self.settings.storage_state_path)

        failures: list[str] = []
        network_denied: list[str] = []
        for label, extra in self._system_browser_candidates():
            try:
                self.browser = await self.playwright.chromium.launch(
                    headless=self.settings.headless,
                    args=launch_args,
                    **extra,
                )
                self.context = await self.browser.new_context(
                    storage_state=state,
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                    viewport={"width": 1440, "height": 920},
                )
                self.context.set_default_timeout(8_000)
                self.context.set_default_navigation_timeout(30_000)
                self.page = await self.context.new_page()
                connected = False
                for base_url in browser_base_url_candidates(self.settings.base_url):
                    target_url = f"{base_url}{self.settings.app_path}"
                    try:
                        await self.page.goto(target_url, wait_until="domcontentloaded")
                    except Exception as exc:
                        if not is_network_access_denied(exc):
                            raise
                        network_denied.append(f"{label}·{base_url}")
                        if "webvpn" not in base_url:
                            self.logger.warning("%s 无法访问校内直连域名，尝试学校 WebVPN", label)
                        continue
                    self.settings.base_url = base_url
                    connected = True
                    if "webvpn" in base_url:
                        self.logger.info("校内直连不可用，已自动切换学校 WebVPN")
                    break
                if not connected:
                    self.logger.warning("%s 的可用入口均被网络策略拒绝，自动尝试下一浏览器", label)
                    await self._discard_candidate()
                    continue
                self.logger.info("已启动浏览器并通过网络检查：%s", label)
                self.logger.info("浏览器已初始化（单实例）")
                return self.page
            except Exception as exc:
                summary = str(exc).splitlines()[0]
                failures.append(f"{label}: {summary}")
                self.logger.warning("无法启动 %s，尝试下一候选：%s", label, summary)
                await self._discard_candidate()

        if network_denied:
            denied = "、".join(network_denied)
            raise BrowserNetworkAccessError(
                f"Windows 网络或安全策略拒绝自动化浏览器访问学校系统（已尝试：{denied}）。"
                "请先确认普通浏览器能打开深圳大学办事大厅，并在 Windows 安全中心/防火墙中允许 Edge、Chrome 或 Chromium 访问网络。"
            )
        detail = "；".join(failures)
        raise BrowserLaunchError(
            "Windows 阻止了所有浏览器启动。请关闭当前页面，从解压后的项目目录双击启动器；"
            "若仍失败，请在 Windows 安全中心允许 Edge/Chrome。"
            f" 候选结果：{detail}"
        )

    async def _discard_candidate(self) -> None:
        """候选浏览器不可用时完整释放，再尝试下一个，避免残留进程和端口。"""
        if self.context:
            try:
                await self.context.close()
            except Exception:
                pass
        if self.browser:
            try:
                await self.browser.close()
            except Exception:
                pass
        self.context = None
        self.browser = None
        self.page = None

    async def save_state(self) -> None:
        if self.context:
            await self.context.storage_state(path=str(self.settings.storage_state_path))
            self.logger.info("登录状态已保存到 data/storage_state.json")

    def return_to_platform_after_login(self, delay_seconds: float = 1.0) -> None:
        """登录后最小化自动化浏览器，让用户回到 NiceGUI 抢场平台。"""
        if self.settings.headless or not self.page:
            return
        if self._return_task and not self._return_task.done():
            self._return_task.cancel()
        self._return_task = asyncio.create_task(
            self._minimize_window(delay_seconds), name="return-to-booking-platform"
        )

    async def show_login_window(self) -> None:
        """会话失效后恢复普通登录窗口，不自动处理验证码。"""
        if self._return_task and not self._return_task.done():
            self._return_task.cancel()
            await asyncio.gather(self._return_task,return_exceptions=True)
        if self.settings.headless or not self.context or not self.page: return
        session = await self.context.new_cdp_session(self.page)
        try:
            window = await session.send('Browser.getWindowForTarget')
            await session.send('Browser.setWindowBounds',{'windowId':window['windowId'],'bounds':{'windowState':'normal'}})
            await self.page.bring_to_front()
        finally:
            await session.detach()

    async def _minimize_window(self, delay_seconds: float) -> None:
        try:
            await asyncio.sleep(delay_seconds)
            if not self.context or not self.page or self.page.is_closed():
                return
            session = await self.context.new_cdp_session(self.page)
            try:
                window = await session.send("Browser.getWindowForTarget")
                await session.send(
                    "Browser.setWindowBounds",
                    {"windowId": window["windowId"], "bounds": {"windowState": "minimized"}},
                )
                self.logger.info("登录完成 %.1f 秒，已自动返回抢场平台", delay_seconds)
            finally:
                await session.detach()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.logger.debug("自动返回抢场平台失败，不影响后续任务：%s", exc)

    async def close(self) -> None:
        if self._return_task and not self._return_task.done():
            self._return_task.cancel()
            await asyncio.gather(self._return_task, return_exceptions=True)
        self._return_task = None
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
        self.browser = None
        self.context = None
        self.page = None


def existing_path(path: Path) -> str | None:
    return str(path) if path.exists() else None


class BrowserLaunchError(RuntimeError):
    """所有安全浏览器候选都无法启动。"""


class BrowserNetworkAccessError(RuntimeError):
    """候选浏览器能启动，但被本机网络或安全策略拒绝访问目标站点。"""
