import asyncio

import booking.browser as browser_module
from booking.browser import BrowserManager, browser_base_url_candidates, is_network_access_denied
from config.settings import AppSettings


def test_network_access_denied_is_a_browser_candidate_failure() -> None:
    assert is_network_access_denied(
        RuntimeError("Page.goto: net::ERR_NETWORK_ACCESS_DENIED at https://ehall.szu.edu.cn")
    )
    assert not is_network_access_denied(RuntimeError("Timeout 30000ms exceeded"))


def test_direct_szu_url_has_single_webvpn_fallback() -> None:
    assert browser_base_url_candidates("https://ehall.szu.edu.cn") == [
        "https://ehall.szu.edu.cn",
        "https://ehall-443.webvpn.szu.edu.cn",
    ]
    assert browser_base_url_candidates("https://ehall-443.webvpn.szu.edu.cn") == [
        "https://ehall-443.webvpn.szu.edu.cn"
    ]


class _Logger:
    def info(self, *_args):
        pass

    def warning(self, *_args):
        pass


class _Page:
    def __init__(self, denied: bool):
        self.denied = denied
        self.url = "about:blank"

    async def goto(self, url, wait_until):
        if self.denied:
            raise RuntimeError("Page.goto: net::ERR_NETWORK_ACCESS_DENIED")
        self.url = url


class _Context:
    def __init__(self, page):
        self.page = page
        self.closed = False

    def set_default_timeout(self, _value):
        pass

    def set_default_navigation_timeout(self, _value):
        pass

    async def new_page(self):
        return self.page

    async def close(self):
        self.closed = True


class _Browser:
    def __init__(self, denied):
        self.context = _Context(_Page(denied))
        self.closed = False

    async def new_context(self, **_kwargs):
        return self.context

    async def close(self):
        self.closed = True


class _Chromium:
    def __init__(self):
        self.browsers = []

    async def launch(self, **kwargs):
        browser = _Browser(kwargs.get("executable_path") == "edge")
        self.browsers.append(browser)
        return browser


class _Playwright:
    def __init__(self):
        self.chromium = _Chromium()

    async def stop(self):
        pass


class _Starter:
    def __init__(self, playwright):
        self.playwright = playwright

    async def start(self):
        return self.playwright


def test_browser_manager_falls_back_after_edge_network_denial(monkeypatch) -> None:
    playwright = _Playwright()
    monkeypatch.setattr(browser_module, "async_playwright", lambda: _Starter(playwright))
    monkeypatch.setattr(
        BrowserManager,
        "_system_browser_candidates",
        staticmethod(lambda: [("Edge", {"executable_path": "edge"}), ("Chromium", {})]),
    )
    settings = AppSettings()
    manager = BrowserManager(settings, _Logger())

    page = asyncio.run(manager.start())

    assert page.url == settings.app_url
    assert len(playwright.chromium.browsers) == 2
    assert playwright.chromium.browsers[0].closed is True
    asyncio.run(manager.close())
