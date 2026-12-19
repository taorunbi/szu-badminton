from __future__ import annotations

import re

from playwright.async_api import Page

from config.settings import clean_config_value


def _is_date_token(value: str) -> bool:
    if len(value) != 8 or not value.isdigit():
        return False
    year, month, day = int(value[:4]), int(value[4:6]), int(value[6:])
    return 1990 <= year <= 2100 and 1 <= month <= 12 and 1 <= day <= 31


def extract_user_id(text: str, configured: str = "") -> str:
    """从当前登录页面提取学工号；排除日期，优先十位数字学号。"""
    candidates = re.findall(
        r"(?<![A-Za-z0-9])(?:\d{10}|[A-Za-z]\d{7,11}|\d{8})(?![A-Za-z0-9])",
        text or "",
    )
    candidates = list(dict.fromkeys(x for x in candidates if not _is_date_token(x)))
    candidates.sort(key=lambda value: (0 if len(value) == 10 and value.isdigit() else 1, -len(value)))
    if candidates:
        return candidates[0]
    fallback = clean_config_value(configured)
    return fallback if re.fullmatch(r"[A-Za-z0-9]{6,20}", fallback) else ""


async def resolve_current_user_id(page: Page, configured: str, logger) -> str:
    """只读取当前登录页面，不向额外服务器发送请求。"""
    try:
        snapshot = await page.evaluate(
            """() => {
                const values = [];
                const add = value => {
                    if (typeof value === 'string' || typeof value === 'number') values.push(String(value));
                };
                const inspect = obj => {
                    if (!obj || typeof obj !== 'object') return;
                    for (const [key, value] of Object.entries(obj)) {
                        if (/user|account|login|xh|gh|工号|学号/i.test(key)) add(value);
                    }
                };
                for (const key of ['USER_INFO', 'userInfo', 'currentUser', '_USER_INFO_', '$USER']) {
                    try { inspect(window[key]); } catch (_) {}
                }
                document.querySelectorAll('input[type="hidden"], [data-user], [data-userid], [data-account]')
                    .forEach(el => {
                        add(el.value);
                        for (const attr of ['data-user', 'data-userid', 'data-account']) add(el.getAttribute(attr));
                    });
                return { structured: values, body: document.body.innerText };
            }"""
        )
        structured = " ".join(str(value) for value in snapshot.get("structured", []))
        body = snapshot.get("body", "")
    except Exception as exc:
        # 页面脚本环境变化时退回普通 DOM 读取，身份识别不能因此中断预约。
        logger.warning("结构化身份读取失败，改用页面文本识别：%s", str(exc).splitlines()[0])
        structured = ""
        body = await page.locator("body").inner_text(timeout=5_000)

    user_id = extract_user_id(structured) or extract_user_id(body, configured)
    if user_id:
        logger.info("已从当前登录会话确认预约人学工号")
    return user_id
