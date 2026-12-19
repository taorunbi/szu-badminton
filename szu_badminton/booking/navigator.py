from __future__ import annotations

from playwright.async_api import Page

from config.settings import AppSettings


class Navigator:
    def __init__(self, settings: AppSettings, logger) -> None:
        self.settings = settings
        self.logger = logger

    async def enter_booking_page(self, page: Page) -> None:
        if "/qljfwapp/sys/lwSzuCgyy/" not in page.url:
            await page.goto(self.settings.app_url, wait_until="domcontentloaded")
        await page.wait_for_load_state("domcontentloaded")
        self.logger.info("已进入体育场馆预约应用：%s", page.url)

    async def capture_runtime_profile(self, page: Page) -> dict:
        """只读采集页面结构，供 Selector 维护，不截屏、不写大量日志。"""
        return await page.evaluate(
            """() => ({
                url: location.href,
                title: document.title,
                buttons: [...document.querySelectorAll('button')].slice(0, 30).map(x => x.innerText.trim()),
                inputs: [...document.querySelectorAll('input,select')].slice(0, 40).map(x => ({
                    tag: x.tagName, id: x.id, name: x.name, type: x.type,
                    placeholder: x.placeholder || '', aria: x.getAttribute('aria-label') || ''
                })),
                bodyMarkers: document.body.innerText.slice(0, 3000)
            })"""
        )

