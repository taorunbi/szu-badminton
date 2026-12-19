import inspect

from booking.models import CourtSlot
from booking.ranking import build_candidates, court_tier


def slot(time_slot: str, court: str) -> CourtSlot:
    start, end = time_slot.split("-")
    return CourtSlot(court + time_slot, time_slot, start, end, court, "粤海", "venue")


def test_same_high_court_is_first() -> None:
    t1, t2 = "19:00-20:00", "20:00-21:00"
    available = {
        t1: [slot(t1, "B6"), slot(t1, "A1"), slot(t1, "C7")],
        t2: [slot(t2, "B6"), slot(t2, "A1"), slot(t2, "D7")],
    }
    plans = build_candidates(available, (t1, t2), ["B6", "C7", "D7", "A1"])
    assert [x.court_name for x in plans[0].slots] == ["B6", "B6"]
    assert plans[0].category == 0


def test_same_normal_beats_two_different_high() -> None:
    t1, t2 = "19:00-20:00", "20:00-21:00"
    available = {t1: [slot(t1, "A1"), slot(t1, "B6")], t2: [slot(t2, "A1"), slot(t2, "C7")]}
    plans = build_candidates(available, (t1, t2), ["B6", "C7", "A1"])
    assert [x.court_name for x in plans[0].slots] == ["A1", "A1"]
    assert plans[0].category == 1


def test_disallow_different_and_single_fallback() -> None:
    t1, t2 = "19:00-20:00", "20:00-21:00"
    available = {t1: [slot(t1, "B6")], t2: [slot(t2, "C7")]}
    assert build_candidates(available, (t1, t2), ["B6", "C7"], False, False) == []
    plans = build_candidates(available, (t1, t2), ["B6", "C7"], False, True)
    assert all(len(plan.slots) == 1 for plan in plans)


def test_single_selected_scavenge_slot_is_supported() -> None:
    t1 = "19:00-20:00"
    plans = build_candidates({t1: [slot(t1, "B6"), slot(t1, "A1")]}, (t1,), ["B6", "A1"])
    assert [plan.slots[0].court_name for plan in plans] == ["B6", "A1"]


def test_moving_low_suffix_court_to_high_group_changes_real_ranking_tier() -> None:
    """跨组后候选排序必须使用新分组，不能继续只看场地尾号。"""
    assert "tier_map" in inspect.signature(court_tier).parameters
    tier_map = {"D8": 0, "B6": 2}
    assert court_tier("D8", tier_map) == 0
    assert court_tier("B6", tier_map) == 2
    time_slot = "19:00-20:00"
    plans = build_candidates(
        {time_slot: [slot(time_slot, "B6"), slot(time_slot, "D8")]},
        (time_slot,),
        ["D8", "B6"],
        court_tiers=tier_map,
    )
    assert plans[0].slots[0].court_name == "D8"
