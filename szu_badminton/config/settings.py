from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

try:
    from dotenv import load_dotenv
except ImportError:  # 允许纯算法测试在尚未安装依赖时运行
    def load_dotenv(*_args, **_kwargs) -> bool:
        return False


ROOT = Path(__file__).resolve().parents[1]
from utils.desktop_runtime import state_root
STATE_ROOT = state_root(ROOT)
DATA_DIR = STATE_ROOT / "data"
LOG_DIR = STATE_ROOT / "logs"
try:
    CHINA_TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # Windows 精简 Python 可能没有 IANA tzdata；中国大陆无夏令时
    CHINA_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def tomorrow() -> date:
    return datetime.now(CHINA_TZ).date() + timedelta(days=1)


def today() -> date:
    return datetime.now(CHINA_TZ).date()


def expected_release_at(target: date) -> datetime:
    """学校通常在前一天 12:30 开放目标日期；真实触发仍以资源接口为准。"""
    return datetime.combine(target - timedelta(days=1), time(12, 30), tzinfo=CHINA_TZ)


def default_court_order() -> list[str]:
    # 最高优先级使用用户指定顺序；其他等级仍按编号、区域稳定排序。
    high = ["B6", "B7", "C6", "C7", "A6", "A7", "D6", "D7"]
    normal = ["B3", "B5", "B1", "B2", "C3", "C5", "C1", "C2", "A3", "A5", "D3", "D5", "D1", "D2", "A1", "A2"]
    low = [f"{area}{number}" for number in (4, 8) for area in "ABCD"]
    return high + normal + low


def default_court_groups() -> dict[str, list[str]]:
    order = default_court_order()
    return {"high": order[:8], "normal": order[8:24], "low": order[24:]}


def default_court_tiers() -> dict[str, int]:
    groups = default_court_groups()
    return {
        court: tier
        for tier, key in enumerate(("high", "normal", "low"))
        for court in groups[key]
    }


@dataclass(slots=True)
class AppSettings:
    username: str = ""
    password: str = ""
    display_name: str = ""
    base_url: str = "https://ehall.szu.edu.cn"
    app_path: str = "/qljfwapp/sys/lwSzuCgyy/index.do#/sportVenue"
    operation_mode: str = "release"
    headless: bool = False
    time_slots: tuple[str, ...] = ("19:00-20:00", "20:00-21:00")
    allow_different_courts: bool = True
    allow_single_fallback: bool = True
    excluded_courts: set[str] = field(default_factory=set)
    court_order: list[str] = field(default_factory=default_court_order)
    court_tiers: dict[str, int] = field(default_factory=default_court_tiers)
    probe_interval_ms: int = 500
    monitor_start: str = "12:29:00"
    monitor_duration_seconds: int = 3600
    scavenge_interval_seconds: float = 0.8
    max_submit_attempts: int = 12
    target_date: date = field(default_factory=tomorrow)

    @property
    def app_url(self) -> str:
        return f"{self.base_url.rstrip('/')}{self.app_path}"

    @property
    def storage_state_path(self) -> Path:
        return DATA_DIR / "storage_state.json"

    @property
    def user_data_dir(self) -> Path:
        return DATA_DIR / "browser_profile"

    @classmethod
    def from_env(cls) -> "AppSettings":
        load_dotenv(STATE_ROOT / ".env")
        base = os.getenv("SZU_BASE_URL", "https://ehall.szu.edu.cn")
        return cls(
            username=clean_config_value(os.getenv("SZU_USERNAME", "")),
            password=clean_config_value(os.getenv("SZU_PASSWORD", "")),
            display_name=clean_config_value(os.getenv("SZU_DISPLAY_NAME", "")),
            base_url=base,
            probe_interval_ms=max(250, min(1000, int(os.getenv("PROBE_INTERVAL_MS", "500")))),
        )


TIME_SLOTS = [f"{hour:02d}:00-{hour + 1:02d}:00" for hour in range(8, 22)]
MONITOR_DURATION_OPTIONS = {
    "15 分钟": 15 * 60,
    "30 分钟": 30 * 60,
    "45 分钟": 45 * 60,
    "60 分钟": 60 * 60,
    "90 分钟": 90 * 60,
    "120 分钟": 120 * 60,
    "180 分钟": 180 * 60,
    "240 分钟": 240 * 60,
}


def future_time_slots(now: datetime | None = None) -> list[str]:
    """当天捡漏只保留尚未开场的场次；恰好到开场边界即排除。"""
    now = now or datetime.now(CHINA_TZ)
    if now.tzinfo is None:
        now = now.replace(tzinfo=CHINA_TZ)
    result = []
    for slot in TIME_SLOTS:
        hour, minute = map(int, slot.split("-", 1)[0].split(":"))
        starts_at = datetime.combine(now.date(), time(hour, minute), tzinfo=CHINA_TZ)
        if starts_at > now:
            result.append(slot)
    return result


def second_slot_options(first_slot: str, available: list[str] | None = None) -> list[str]:
    """时间段二不能重复选择时间段一。"""
    source = available if available is not None else TIME_SLOTS
    return [slot for slot in source if slot != first_slot]


def preferred_second_slot(
    first_slot: str,
    current: str | None = None,
    available: list[str] | None = None,
) -> str | None:
    """保留合法选择；冲突时优先选择紧邻的下一个小时。"""
    source = available if available is not None else TIME_SLOTS
    options = second_slot_options(first_slot, source)
    if not options:
        return None
    if current in options:
        return current
    try:
        next_index = source.index(first_slot) + 1
    except ValueError:
        next_index = 0
    if next_index < len(source):
        return source[next_index]
    return options[0]


_PLACEHOLDER_VALUES = {
    "你的学号",
    "你的统一认证密码",
    "你的姓名",
    "your username",
    "your password",
    "your name",
}


def clean_config_value(value: str | None) -> str:
    """示例占位文字永远不能被当作真实账号数据。"""
    cleaned = (value or "").strip()
    return "" if cleaned.lower() in _PLACEHOLDER_VALUES else cleaned
SPORT_CODE = "001"
CAMPUS_CODE = "1"
BOOKING_TYPE = "1.0"
