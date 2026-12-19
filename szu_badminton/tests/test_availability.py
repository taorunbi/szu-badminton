from booking.availability import (
    AVAILABILITY_FULL_CLASS,
    AVAILABILITY_NORMAL,
    AVAILABILITY_PARTIAL_CLASS,
    classify_availability,
    extract_html_notice,
    is_login_response,
    normalize_court_name,
    parse_slots,
)


def test_parse_available_rows() -> None:
    data = {
        "code": "0",
        "datas": {
            "getOpeningRoom": {
                "rows": [
                    {"WID": "w1", "CGBM": "g1", "CGBM_DISPLAY": "粤海羽毛球馆", "CDMC": "B6", "text": "可预约"},
                    {"WID": "w2", "CGBM": "g1", "CDMC": "C7号场", "text": "2/4"},
                    {"WID": "w3", "CGBM": "g1", "CDMC": "A1", "text": "0/4"},
                    {"WID": "w4", "CGBM": "g1", "CDMC": "D8", "text": "可预约", "disabled": True},
                ]
            }
        },
    }
    slots = parse_slots(data, "19:00-20:00")
    assert [slot.court_name for slot in slots] == ["B6", "C7"]
    assert slots[0].start_time == "19:00"


def test_normalize_name() -> None:
    assert normalize_court_name("B 6号场", "粤海") == "B6"


def test_business_html_is_not_misreported_as_expired_session() -> None:
    response = {
        "status": 200,
        "url": "https://ehall.szu.edu.cn/qljfwapp/error.do",
        "text": "<h4>出错信息：</h4><div>明天场次尚未开放</div>",
    }
    assert not is_login_response(response)
    assert "尚未开放" in extract_html_notice(response["text"])


def test_authentication_html_is_session_expired() -> None:
    assert is_login_response({
        "status": 200,
        "url": "https://authserver.szu.edu.cn/authserver/login",
        "text": '<input name="username">',
    })


def test_explicit_full_sports_class_status_stops_the_slot() -> None:
    data = {
        "code": "0",
        "msg": "体育课占用",
        "datas": {"getOpeningRoom": {"rows": [{"text": "体育课占用", "CDMC": "B6"}]}},
    }
    state = classify_availability(data)
    assert state.kind == AVAILABILITY_FULL_CLASS
    assert state.available_count == 0


def test_explicit_partial_sports_class_status_keeps_scanning() -> None:
    data = {
        "code": "0",
        "message": "部分体育课占用",
        "datas": {"getOpeningRoom": {"rows": [
            {"text": "体育课占用", "CDMC": "B6"},
            {"text": "可预约", "CDMC": "C6"},
        ]}},
    }
    state = classify_availability(data)
    assert state.kind == AVAILABILITY_PARTIAL_CLASS
    assert state.available_count == 1


def test_mixed_unavailable_reasons_are_not_full_sports_class() -> None:
    data = {
        "code": "0",
        "datas": {"getOpeningRoom": {"rows": [
            {"text": "体育课占用", "CDMC": "B6"},
            {"text": "已预约", "CDMC": "C6"},
        ]}},
    }
    assert classify_availability(data).kind == AVAILABILITY_NORMAL


def test_explicit_status_nested_in_response_metadata_is_respected() -> None:
    data = {
        "code": "0",
        "datas": {
            "getOpeningRoom": {
                "statusText": "体育课占用",
                "rows": [{"text": "不可预约", "CDMC": "B6"}],
            }
        },
    }
    assert classify_availability(data).kind == AVAILABILITY_FULL_CLASS
