from __future__ import annotations

import itertools
import re
from collections.abc import Iterable

from booking.models import CandidatePlan, CourtSlot


HIGH_SUFFIXES = {6, 7}
NORMAL_SUFFIXES = {1, 2, 3, 5}
LOW_SUFFIXES = {4, 8}


def court_suffix(name: str) -> int:
    match = re.search(r"([1-8])\s*$", name)
    return int(match.group(1)) if match else 99


def court_tier(name: str, tier_map: dict[str, int] | None = None) -> int:
    normalized = name.upper().replace(" ", "")
    if tier_map and normalized in tier_map:
        return tier_map[normalized]
    suffix = court_suffix(name)
    if suffix in HIGH_SUFFIXES:
        return 0
    if suffix in NORMAL_SUFFIXES:
        return 1
    return 2


def _category(
    left: CourtSlot, right: CourtSlot, tier_map: dict[str, int] | None = None
) -> tuple[int, str]:
    same = left.court_name == right.court_name
    tiers = sorted((court_tier(left.court_name, tier_map), court_tier(right.court_name, tier_map)))
    if same and tiers[1] == 0:
        return 0, "同一高优先级场地" + ("连续两小时" if left.end_time == right.start_time or right.end_time == left.start_time else "双时段")
    if same and tiers[1] == 1:
        return 1, "同一普通场地" + ("连续两小时" if left.end_time == right.start_time or right.end_time == left.start_time else "双时段")
    if not same and tiers == [0, 0]:
        return 2, "两个不同的高优先级场地"
    if not same and tiers == [0, 1]:
        return 3, "高优先级与普通场地组合"
    if not same and tiers == [1, 1]:
        return 4, "两个不同的普通场地"
    return 5, "包含最低优先级场地的兜底组合"


def build_candidates(
    slots_by_time: dict[str, list[CourtSlot]],
    time_slots: tuple[str, ...],
    court_order: list[str],
    allow_different_courts: bool = True,
    allow_single_fallback: bool = True,
    court_tiers: dict[str, int] | None = None,
    excluded_courts: set[str] | None = None,
) -> list[CandidatePlan]:
    excluded = {court.upper() for court in (excluded_courts or set())}
    slots_by_time = {
        time: [slot for slot in slots if slot.court_name.upper() not in excluded]
        for time, slots in slots_by_time.items()
    }
    plans: list[CandidatePlan] = []
    # 每轮只预计算一次位置，避免1024组合反复规范化整张优先级表。
    indices: dict[str, int] = {}
    for index, court in enumerate(court_order):
        indices.setdefault(court.upper().replace(" ", ""), index)

    def priority(name: str) -> int:
        return indices.get(name.upper().replace(" ", ""), len(court_order) + 100)

    if len(time_slots) == 1:
        for slot in slots_by_time.get(time_slots[0], []):
            score = (10, court_tier(slot.court_name, court_tiers), priority(slot.court_name), 0)
            plans.append(CandidatePlan((slot,), 10, score, "单场次捡漏"))
        plans.sort(key=lambda item: item.score)
        return plans

    first, second = (slots_by_time.get(time, []) for time in time_slots[:2])

    for left, right in itertools.product(first, second):
        same = left.court_name == right.court_name
        if not same and not allow_different_courts:
            continue
        category, description = _category(left, right, court_tiers)
        score = (
            category,
            max(court_tier(left.court_name, court_tiers), court_tier(right.court_name, court_tiers)),
            priority(left.court_name),
            priority(right.court_name),
        )
        plans.append(CandidatePlan((left, right), category, score, description))

    if allow_single_fallback and not plans:
        for slot in itertools.chain(first, second):
            score = (10, court_tier(slot.court_name, court_tiers), priority(slot.court_name), 0)
            plans.append(CandidatePlan((slot,), 10, score, "单时段保底"))

    plans.sort(key=lambda item: item.score)
    return plans


def summarize(plans: Iterable[CandidatePlan], limit: int = 8) -> list[str]:
    result = []
    for index, plan in enumerate(plans):
        if index >= limit:
            break
        detail = " + ".join(f"{x.time_slot} {x.court_name}" for x in plan.slots)
        result.append(f"{index + 1}. {detail}（{plan.description}）")
    return result
