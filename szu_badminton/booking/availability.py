from __future__ import annotations

import json
import re
import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from playwright.async_api import Page

from booking.models import CourtSlot
from config.settings import BOOKING_TYPE, CAMPUS_CODE, SPORT_CODE


OPENING_PATH = "/qljfwapp/sys/lwSzuCgyy/modules/sportVenue/getOpeningRoom.do"
AVAILABILITY_NORMAL = "normal"
AVAILABILITY_FULL_CLASS = "full_sports_class"
AVAILABILITY_PARTIAL_CLASS = "partial_sports_class"


@dataclass(frozen=True)
class AvailabilityState:
    kind: str = AVAILABILITY_NORMAL
    notice: str = ""
    available_count: int = 0
    total_count: int = 0


def _opening_rows(data: dict[str, Any]) -> list[dict[str, Any]]:
    return data.get("datas", {}).get("getOpeningRoom", {}).get("rows", []) or []


def classify_availability(data: dict[str, Any]) -> AvailabilityState:
    """优先使用学校的明确状态，再用完整场地行做保守兼容判断。"""
    rows = _opening_rows(data)
    available_count = sum(_is_available(row) for row in rows)
    top_notice = " ".join(
        str(data.get(key) or "").strip() for key in ("msg", "message", "text", "status")
    ).strip()
    opening = data.get("datas", {}).get("getOpeningRoom", {}) or {}
    metadata_notice = " ".join(
        str(value).strip()
        for key, value in opening.items()
        if key != "rows" and isinstance(value, (str, int, float))
    )
    row_notices = [
        " ".join(str(row.get(key) or "").strip() for key in ("text", "ZT_DISPLAY", "STATUS_DISPLAY"))
        for row in rows
    ]
    combined = " ".join([top_notice, metadata_notice, *row_notices])
    if "部分体育课占用" in combined:
        kind = AVAILABILITY_PARTIAL_CLASS
    elif "体育课占用" in (top_notice, metadata_notice):
        kind = AVAILABILITY_FULL_CLASS
    elif rows and available_count == 0 and all("体育课占用" in notice for notice in row_notices):
        kind = AVAILABILITY_FULL_CLASS
    elif available_count > 0 and any("体育课占用" in notice for notice in row_notices):
        kind = AVAILABILITY_PARTIAL_CLASS
    else:
        kind = AVAILABILITY_NORMAL
    notice = "部分体育课占用" if kind == AVAILABILITY_PARTIAL_CLASS else (
        "体育课占用" if kind == AVAILABILITY_FULL_CLASS else top_notice
    )
    return AvailabilityState(kind, notice, available_count, len(rows))


def is_login_response(response: dict[str, Any]) -> bool:
    """只有明确返回认证页时才判定会话失效，避免把未放场误报为掉线。"""
    if response.get("status") in (401, 403):
        return True
    url = str(response.get("url", "")).lower()
    text = str(response.get("text", "")).lower()
    strong_markers = (
        "authserver",
        'name="username"',
        "id=\"login_submit\"",
        "统一身份认证",
        "登录已失效",
        "请先登录",
    )
    return "authserver" in url or any(marker in text for marker in strong_markers)


def extract_html_notice(text: str) -> str:
    match = re.search(r"出错信息：[\s\S]{0,300}?>([^<>]{2,100})<", text or "")
    if match:
        return re.sub(r"\s+", " ", match.group(1)).strip()
    return "目标日期场次尚未放出"


def _is_available(room: dict[str, Any]) -> bool:
    if str(room.get("disabled", "false")).lower() == "true":
        return False
    text = str(room.get("text", "")).strip()
    if text == "可预约":
        return True
    match = re.fullmatch(r"(\d+)\s*/\s*(\d+)", text)
    return bool(match and 0 < int(match.group(1)) <= int(match.group(2)))


def normalize_court_name(*values: str) -> str:
    joined = " ".join(x for x in values if x)
    match = re.search(r"(?<![A-Z0-9])([A-D])\s*[-_]?\s*([1-8])(?!\d)", joined, re.I)
    if match:
        return f"{match.group(1).upper()}{match.group(2)}"
    return next((x.strip() for x in values if x and x.strip()), "未知场地")


def parse_slots(data: dict[str, Any], time_slot: str) -> list[CourtSlot]:
    if str(data.get("code")) != "0":
        return []
    rows = _opening_rows(data)
    start, end = time_slot.split("-", 1)
    result: list[CourtSlot] = []
    for room in rows:
        if not _is_available(room):
            continue
        venue = str(room.get("CGBM_DISPLAY") or "").strip()
        raw_name = str(room.get("CDMC") or "").strip()
        result.append(
            CourtSlot(
                wid=str(room.get("WID") or ""),
                time_slot=time_slot,
                start_time=start,
                end_time=end,
                court_name=normalize_court_name(raw_name, venue),
                venue_name=venue,
                venue_code=str(room.get("CGBM") or ""),
                raw=room,
            )
        )
    return result


class AvailabilityClient:
    def __init__(self, page: Page, base_url: str, logger, page_lock: asyncio.Lock | None = None) -> None:
        self.page = page
        self.url = f"{base_url.rstrip('/')}{OPENING_PATH}"
        self.logger = logger
        self.page_lock = page_lock or asyncio.Lock()
        self.last_notice = ""
        self.slot_states: dict[str, AvailabilityState] = {}
        self.check_authenticated = None

    def _payload(self, target_date: str, time_slot: str) -> dict[str, str]:
        start, end = time_slot.split("-", 1)
        return {
            "XMDM": SPORT_CODE,
            "YYRQ": target_date,
            "YYLX": BOOKING_TYPE,
            "KSSJ": start,
            "JSSJ": end,
            "XQDM": CAMPUS_CODE,
        }

    def _decode_response(self, response: dict[str, Any]) -> dict[str, Any]:
        if is_login_response(response):
            raise PermissionError("预约接口会话失效，请重新登录")
        if "text/html" in response.get("contentType", ""):
            # 学校系统在未放场时可能返回 HTML 业务提示，它不等于掉线。
            self.last_notice = extract_html_notice(response.get("text", ""))
            return {"code": "0", "datas": {"getOpeningRoom": {"rows": []}}}
        if response.get("status") != 200:
            raise RuntimeError(f"场地接口 HTTP {response.get('status')}")
        try:
            data = json.loads(response["text"])
            message = str(data.get("msg") or data.get("message") or "")
            if str(data.get("code")) != "0" and any(
                marker in message for marker in ("未登录", "请先登录", "会话失效", "认证失效")
            ):
                raise PermissionError("预约接口会话失效，请重新登录")
            self.last_notice = message if str(data.get("code")) != "0" else ""
            return data
        except json.JSONDecodeError as exc:
            raise RuntimeError("场地接口未返回 JSON") from exc

    async def fetch_raw(self, target_date: str, time_slot: str) -> dict[str, Any]:
        payload = self._payload(target_date, time_slot)
        async with self.page_lock:
            if self.check_authenticated: self.check_authenticated()
            response = await self.page.evaluate(
                """async ({url, payload}) => {
                const body = new URLSearchParams(payload);
                const controller = new AbortController();
                const timer = setTimeout(() => controller.abort(), 8000);
                try {
                    const res = await fetch(url, {
                        method: 'POST', credentials: 'same-origin', cache: 'no-store',
                        headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'},
                        body, signal: controller.signal
                    });
                    return {
                        status: res.status,
                        url: res.url,
                        redirected: res.redirected,
                        contentType: res.headers.get('content-type') || '',
                        text: await res.text()
                    };
                } finally { clearTimeout(timer); }
                }""",
                {"url": self.url, "payload": payload},
            )
        return self._decode_response(response)

    async def fetch_slots(self, target_date: str, time_slot: str) -> list[CourtSlot]:
        data = await self.fetch_raw(target_date, time_slot)
        state = classify_availability(data)
        self.slot_states[time_slot] = state
        if state.notice:
            self.last_notice = state.notice
        return parse_slots(data, time_slot)

    async def fetch_slots_batch(self, target_date: str, time_slots: tuple[str, ...]) -> dict[str, list[CourtSlot]]:
        """双时段只读查场并行执行，减少单轮等待延迟；仍与下单提交共享页面锁防竞态。"""
        if not time_slots:
            return {}
        if len(time_slots) == 1:
            slot = time_slots[0]
            return {slot: await self.fetch_slots(target_date, slot)}
        items = [{"timeSlot": slot, "payload": self._payload(target_date, slot)} for slot in time_slots]
        async with self.page_lock:
            if self.check_authenticated: self.check_authenticated()
            responses = await self.page.evaluate(
                """async ({url, items}) => Promise.all(items.map(async ({timeSlot, payload}) => {
                    const body = new URLSearchParams(payload);
                    const controller = new AbortController();
                    const timer = setTimeout(() => controller.abort(), 8000);
                    try {
                        const res = await fetch(url, {
                            method: 'POST', credentials: 'same-origin', cache: 'no-store',
                            headers: {'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8'},
                            body, signal: controller.signal
                        });
                        return {
                            timeSlot,
                            status: res.status,
                            url: res.url,
                            redirected: res.redirected,
                            contentType: res.headers.get('content-type') || '',
                            text: await res.text()
                        };
                    } finally { clearTimeout(timer); }
                }))""",
                {"url": self.url, "items": items},
            )
        results: dict[str, list[CourtSlot]] = {}
        for response in responses:
            slot = response["timeSlot"]
            data = self._decode_response(response)
            state = classify_availability(data)
            self.slot_states[slot] = state
            if state.notice:
                self.last_notice = state.notice
            results[slot] = parse_slots(data, slot)
        return results

    def state_for(self, time_slot: str) -> AvailabilityState:
        return self.slot_states.get(time_slot, AvailabilityState())
