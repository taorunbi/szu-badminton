"""审查修复回归测试：覆盖 Windows 核验恢复、终态判定、冷却边界与 004 平台 RPC。"""
import asyncio
import logging
from datetime import datetime
from types import SimpleNamespace

from booking.engine import BookingEngine
from booking.models import BookingRecord, CandidatePlan, CourtSlot
from booking.reserver import Reserver, SubmissionUncertainError
from config.settings import AppSettings, CHINA_TZ, TIME_SLOTS


def test_publish_final_result_never_marks_ok_when_error_flags_present():
    for flag in ("submission_uncertain", "submission_rejected", "quota_unverified", "quota_reached", "error"):
        engine = BookingEngine(AppSettings(time_slots=("19:00-20:00",)))
        record = BookingRecord("19:00-20:00", "B6", "2030111200000001", "已支付", datetime.now(CHINA_TZ))
        engine._records_by_slot["19:00-20:00"] = record
        result = {flag: True, "records": []}
        engine._publish_final_result(result)
        assert result["ok"] is False, f"{flag} 为 True 时 ok 不应为 True"


def test_reserver_accepts_empty_or_uppercase_msg_and_zero_monotonic(monkeypatch):
    import booking.reserver as reserver_mod

    monkeypatch.setattr(reserver_mod, "monotonic", lambda: 0.5)
    calls = []

    class FakePage:
        async def evaluate(self, _script, arg):
            calls.append(arg["payload"])
            msg = "" if len(calls) == 1 else "SUCCESS"
            return {
                "status": 200,
                "url": arg["url"],
                "contentType": "application/json",
                "serverDate": "",
                "text": f'{{"code": "0", "msg": "{msg}", "data": {{"DHID": "203011120000000{len(calls)}"}}}}',
            }

    async def scenario():
        reserver = Reserver(FakePage(), "https://example.test", "2020123456", "测试", logging.getLogger("test"))
        slot1 = CourtSlot("w1", "19:00-20:00", "19:00", "20:00", "B6", "东馆", "v1")
        slot2 = CourtSlot("w2", "20:00-21:00", "20:00", "21:00", "B6", "东馆", "v1")
        plan = CandidatePlan((slot1, slot2), 0, (0, 0, 0, 0), "same")
        records, attempts = await reserver.execute_candidates("2030-11-12", [plan], 4, True)
        assert attempts == 2 and len(records) == 2

    asyncio.run(scenario())


def test_submission_uncertain_recovery_reads_all_time_slots(monkeypatch, tmp_path):
    import booking.engine as engine_mod
    from booking.availability import AvailabilityState

    seen_time_slots = []

    class Browser:
        def __init__(self, *_args):
            self.page = SimpleNamespace(context=self, url="https://ehall.szu.edu.cn/qljfwapp/sys/lwSzuCgyy/")
        async def start(self): return self.page
        async def new_page(self): return object()
        async def save_state(self): pass
        def return_to_platform_after_login(self, *_args): pass
        async def close(self): pass

    class Login:
        def __init__(self, *_args, **_kwargs): pass
        async def ensure_login(self, _page): pass

    class Navigator:
        def __init__(self, *_args): pass
        async def enter_booking_page(self, _page): pass
        async def capture_runtime_profile(self, _page): return {}

    class Availability:
        last_notice = ""
        def __init__(self, *_args): pass
        async def fetch_slots(self, _date, slot):
            a, b = slot.split("-")
            return [CourtSlot("w1", slot, a, b, "B6", "东馆", "v1")]
        def state_for(self, _slot): return AvailabilityState()

    class Verifier:
        def __init__(self, *_args): pass
        async def find_existing(self, _date, slots):
            seen_time_slots.append(tuple(slots))
            return []

    class Monitors:
        def __init__(self, *_args): pass
        def start(self, _record): pass
        async def shutdown(self): pass

    async def fake_identity(*_args):
        return "2020123456"

    async def uncertain_submit(*_args):
        raise SubmissionUncertainError("网络超时，提交结果待核验")

    for name, obj in {
        "BrowserManager": Browser, "LoginManager": Login, "Navigator": Navigator,
        "AvailabilityClient": Availability, "Verifier": Verifier,
        "OrderMonitorManager": Monitors, "resolve_current_user_id": fake_identity,
    }.items():
        monkeypatch.setattr(engine_mod, name, obj)
    monkeypatch.setattr(engine_mod, "DATA_DIR", tmp_path)
    monkeypatch.setattr(Reserver, "submit", uncertain_submit)

    async def scenario():
        settings = AppSettings(operation_mode="scavenge", time_slots=("19:00-20:00",), display_name="测试")
        engine = engine_mod.BookingEngine(settings)
        outcome = await engine.run()
        assert outcome.get("submission_uncertain") is True
        assert outcome.get("ok") is False
        assert len(seen_time_slots) == 2
        assert seen_time_slots[1] == tuple(TIME_SLOTS)

    asyncio.run(scenario())


def test_platform_client_allows_acknowledge_review_rpc():
    from utils.platform_client import _RPC_PARAMETERS, _rpc_payload

    assert "platform_acknowledge_review" in _RPC_PARAMETERS
    _rpc_payload("platform_acknowledge_review", {"p_task": "11111111-1111-4111-8111-111111111111"})


def test_availability_batch_fetches_two_slots_in_single_evaluate():
    from booking.availability import AvailabilityClient

    eval_calls = []

    class FakePage:
        async def evaluate(self, _script, arg):
            eval_calls.append(arg)
            return [
                {
                    "timeSlot": item["timeSlot"],
                    "status": 200,
                    "url": arg["url"],
                    "redirected": False,
                    "contentType": "application/json",
                    "text": '{"code":"0","datas":{"getOpeningRoom":{"rows":[{"WID":"w1","CDMC":"B6","CGBM":"1","CGBM_DISPLAY":"东馆","text":"可预约","disabled":"false"}]}}}',
                }
                for item in arg["items"]
            ]

    async def scenario():
        client = AvailabilityClient(FakePage(), "https://ehall.szu.edu.cn", logging.getLogger("test"))
        result = await client.fetch_slots_batch("2030-11-12", ("19:00-20:00", "20:00-21:00"))
        assert len(eval_calls) == 1
        assert set(result.keys()) == {"19:00-20:00", "20:00-21:00"}
        assert result["19:00-20:00"][0].court_name == "B6"
        assert result["20:00-21:00"][0].court_name == "B6"

    asyncio.run(scenario())


def test_platform_binding_lists_and_acknowledges_needs_review_tasks():
    from utils.platform_binding import PlatformBinding

    rpc_calls = []

    class FakeClient:
        owner_id = "11111111-1111-4111-8111-111111111111"
        access_token = "opaque"
        async def sign_in(self, email, password): pass
        async def get_rows(self, table, params=None):
            assert table == "platform_tasks" and params["state"] == "eq.needs_review"
            return [
                {"id": "22222222-2222-4222-8222-222222222222", "owner_id": self.owner_id, "device_id": "dev-1", "state": "needs_review", "target_date": "2030-11-12"},
                {"id": "33333333-3333-4333-8333-333333333333", "owner_id": "other", "device_id": "dev-1", "state": "needs_review"},
            ]
        async def rpc(self, name, payload):
            rpc_calls.append((name, payload))
            return {"id": payload.get("p_task"), "state": "stopped"}
        async def sign_out(self): pass
        async def aclose(self): pass

    class FakeAgent:
        def __init__(self, client, controller, **kw):
            self.bound = True; self.status = "已连接"; self.active_id = None; self.device_id = "dev-1"
        async def bind(self): self.bound = True
        def start(self): pass
        async def close(self): self.bound = False

    async def scenario():
        binding = PlatformBinding(SimpleNamespace(), publishable_key="public", client_factory=lambda *a: FakeClient(), agent_factory=FakeAgent)
        await binding.login("offline@example.test", "not-real")
        reviews = await binding.list_needs_review_tasks()
        assert len(reviews) == 1 and reviews[0]["target_date"] == "2030-11-12"
        cleared = await binding.acknowledge_review(reviews[0]["id"])
        assert cleared["state"] == "stopped"
        assert ("platform_acknowledge_review", {"p_task": "22222222-2222-4222-8222-222222222222"}) in rpc_calls
        await binding.close()

    asyncio.run(scenario())


def test_selectors_max_pages_allows_more_than_60_pages():
    import json
    from pathlib import Path

    selectors = json.loads((Path(__file__).resolve().parents[1] / "config" / "selectors.json").read_text(encoding="utf-8"))
    assert selectors["orders"]["max_pages"] >= 200
