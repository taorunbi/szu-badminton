from time import perf_counter

from booking.availability import parse_slots
from booking.ranking import build_candidates


def test_parser_and_ranking_under_50ms() -> None:
    rows = [
        {"WID": f"w{area}{n}", "CGBM": "g1", "CGBM_DISPLAY": "粤海羽毛球馆", "CDMC": f"{area}{n}", "text": "可预约"}
        for area in "ABCD"
        for n in range(1, 9)
    ]
    data = {"code": "0", "datas": {"getOpeningRoom": {"rows": rows}}}
    started = perf_counter()
    first = parse_slots(data, "19:00-20:00")
    second = parse_slots(data, "20:00-21:00")
    plans = build_candidates(
        {"19:00-20:00": first, "20:00-21:00": second},
        ("19:00-20:00", "20:00-21:00"),
        [f"{area}{n}" for n in (6, 7, 1, 2, 3, 5, 4, 8) for area in "ABCD"],
    )
    elapsed_ms = (perf_counter() - started) * 1000
    assert len(plans) == 1024
    assert elapsed_ms < 50

