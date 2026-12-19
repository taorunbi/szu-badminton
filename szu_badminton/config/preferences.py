from __future__ import annotations

import json
from pathlib import Path

from config.settings import AppSettings, DATA_DIR, MONITOR_DURATION_OPTIONS, TIME_SLOTS, default_court_groups


PREFERENCES_PATH = DATA_DIR / "user_preferences.json"
GROUP_KEYS = ("high", "normal", "low")
ALL_GROUP_KEYS = (*GROUP_KEYS, "excluded")


def _all_courts() -> list[str]:
    return [f"{area}{number}" for number in range(1, 9) for area in "ABCD"]


def normalize_court_order(values: list[str]) -> list[str]:
    """只保留合法且不重复的场地，并自动补齐遗漏场地。"""
    legal = _all_courts()
    order = list(dict.fromkeys(value.upper() for value in values if value.upper() in legal))
    order.extend(value for value in legal if value not in order)
    return order


def normalize_court_groups(values: dict[str, list[str]]) -> dict[str, list[str]]:
    """确保32个场地只属于一个分组，同时保留用户设置的可变分组大小。"""
    legal = set(_all_courts())
    groups = {key: [] for key in ALL_GROUP_KEYS}
    used: set[str] = set()
    # 排除名单优先去重，旧配置不存在此键时自动补为空组。
    for key in ("excluded", *GROUP_KEYS):
        raw = values.get(key, [])
        if not isinstance(raw, list):
            continue
        for value in raw:
            court = str(value).upper()
            if court in legal and court not in used:
                groups[key].append(court)
                used.add(court)
    defaults = default_court_groups()
    for key in GROUP_KEYS:
        groups[key].extend(court for court in defaults[key] if court not in used)
        used.update(groups[key])
    return groups


def court_order_from_groups(groups: dict[str, list[str]]) -> list[str]:
    normalized = normalize_court_groups(groups)
    return [court for key in GROUP_KEYS for court in normalized[key]]


def court_tiers_from_groups(groups: dict[str, list[str]]) -> dict[str, int]:
    normalized = normalize_court_groups(groups)
    return {
        court: tier
        for tier, key in enumerate(GROUP_KEYS)
        for court in normalized[key]
    }


def load_court_groups(path: Path = PREFERENCES_PATH) -> dict[str, list[str]]:
    try:
        data = _read_preferences(path)
        values = data.get("court_groups")
        if isinstance(values, dict):
            return normalize_court_groups(values)
        # 自动迁移旧版单列表配置，保持原三档边界。
        legacy = data.get("court_order", [])
        if isinstance(legacy, list) and legacy:
            order = normalize_court_order([str(value) for value in legacy])
            return normalize_court_groups(
                {"high": order[:8], "normal": order[8:24], "low": order[24:]}
            )
    except (OSError, ValueError, TypeError):
        pass
    return normalize_court_groups(default_court_groups())


def save_court_groups(
    values: dict[str, list[str]], path: Path = PREFERENCES_PATH
) -> dict[str, list[str]]:
    groups = normalize_court_groups(values)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    data = _read_preferences(path)
    data["court_groups"] = groups
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    temporary.replace(path)
    return groups


def _read_preferences(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def load_booking_settings(path: Path = PREFERENCES_PATH) -> dict:
    values = _read_preferences(path).get("booking_settings", {})
    return values if isinstance(values, dict) else {}


def save_booking_settings(values: dict, path: Path = PREFERENCES_PATH) -> None:
    """只保存预约偏好，不保存密码或认证信息，并保留旧文件未知键。"""
    data = _read_preferences(path)
    allowed = {"operation_mode", "date_choice", "time_slots", "display_name", "allow_different_courts", "allow_single_fallback", "monitor_duration_seconds"}
    previous = data.get("booking_settings", {})
    data["booking_settings"] = {**(previous if isinstance(previous, dict) else {}), **{k: v for k, v in values.items() if k in allowed}}
    for key in ("username", "password", "cookie", "session"):
        data["booking_settings"].pop(key, None)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def apply_booking_preferences(settings: AppSettings, values: dict) -> None:
    """迁移旧设置只读取合法预约偏好，绝不从偏好文件恢复认证数据。"""
    slots = values.get("time_slots")
    if isinstance(slots, list):
        selected = list(dict.fromkeys(s for s in slots if isinstance(s, str) and s in TIME_SLOTS))[:2]
        if selected:
            settings.time_slots = tuple(selected)
    for key in ("allow_different_courts", "allow_single_fallback"):
        if isinstance(values.get(key), bool):
            setattr(settings, key, values[key])
    if values.get("operation_mode") in ("release", "scavenge"):
        settings.operation_mode = values["operation_mode"]
    duration = values.get("monitor_duration_seconds")
    if isinstance(duration, int) and duration in MONITOR_DURATION_OPTIONS.values():
        settings.monitor_duration_seconds = duration
    if isinstance(values.get("display_name"), str):
        settings.display_name = values["display_name"].strip()


def load_court_order(path: Path = PREFERENCES_PATH) -> list[str]:
    return court_order_from_groups(load_court_groups(path))


def save_court_order(values: list[str], path: Path = PREFERENCES_PATH) -> list[str]:
    order = normalize_court_order(values)
    groups = save_court_groups(
        {"high": order[:8], "normal": order[8:24], "low": order[24:]}, path
    )
    return court_order_from_groups(groups)
