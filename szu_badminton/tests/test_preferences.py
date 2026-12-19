from pathlib import Path

import config.preferences as preferences
from config.preferences import load_court_order, normalize_court_order, save_court_order
from config.settings import default_court_order


def test_normalize_order_deduplicates_and_completes():
    result = normalize_court_order(["D8", "B6", "D8", "bad"])
    assert result[:2] == ["D8", "B6"]
    assert len(result) == 32
    assert len(set(result)) == 32


def test_court_order_persists():
    path = Path(__file__).with_name("_test_preferences.json")
    changed = default_court_order()
    changed[0], changed[1] = changed[1], changed[0]
    try:
        save_court_order(changed, path)
        assert load_court_order(path) == changed
    finally:
        path.unlink(missing_ok=True)


def test_cross_group_membership_persists_without_fixed_group_sizes():
    """跨组拖拽后，场地必须保留新的优先级归属。"""
    assert hasattr(preferences, "save_court_groups")
    assert hasattr(preferences, "load_court_groups")
    path = Path(__file__).with_name("_test_group_preferences.json")
    groups = {
        "high": ["D8", "B6"],
        "normal": ["B3"],
        "low": [court for court in default_court_order() if court not in {"D8", "B6", "B3"}],
    }
    try:
        saved = preferences.save_court_groups(groups, path)
        loaded = preferences.load_court_groups(path)
        assert loaded == saved
        assert loaded["high"] == ["D8", "B6"]
        assert "D8" not in loaded["low"]
        assert sum(len(values) for values in loaded.values()) == 32
    finally:
        path.unlink(missing_ok=True)
