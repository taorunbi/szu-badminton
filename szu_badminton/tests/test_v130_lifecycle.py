import asyncio
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from booking.models import CourtSlot, CandidatePlan
from booking.ranking import build_candidates
from booking.reserver import Reserver
from config.settings import AppSettings, CHINA_TZ
from config.preferences import apply_booking_preferences
from ui.presentation import result_heading, payment_order_display


def resource(time, court):
    start, end = time.split('-')
    return CourtSlot(time + court, time, start, end, court, '粤海', 'venue')


def test_new_preferences_allow_single_but_explicit_false_survives():
    settings = AppSettings()
    apply_booking_preferences(settings, {})
    a, b = settings.time_slots
    assert build_candidates({a: [resource(a, 'B6')], b: []}, (a,b), settings.court_order,
                            allow_single_fallback=settings.allow_single_fallback)
    apply_booking_preferences(settings, {'allow_single_fallback': False})
    assert not build_candidates({a: [resource(a, 'B6')], b: []}, (a,b), settings.court_order,
                                allow_single_fallback=settings.allow_single_fallback)


def test_absent_legacy_priority_list_loads_true_defaults():
    from config.preferences import load_court_groups, court_order_from_groups, court_tiers_from_groups
    groups = load_court_groups(Path(__file__).with_name('_v130_new_user.json'))
    a = '19:00-20:00'
    plans = build_candidates({a: [resource(a,'A1'),resource(a,'B6')]}, (a,), court_order_from_groups(groups),
                             court_tiers=court_tiers_from_groups(groups))
    assert plans[0].slots[0].court_name == 'B6'
    assert groups['high'] == ['B6','B7','C6','C7','A6','A7','D6','D7']


def test_retained_order_monitor_updates_payment_after_booking_stop():
    from booking.engine import BookingEngine
    from booking.models import BookingRecord
    from booking.order_monitor import OrderMonitorManager
    async def scenario():
        updates = []
        engine = BookingEngine(AppSettings(), result_callback=updates.append)
        now = datetime.now(CHINA_TZ)
        order = BookingRecord('19:00-20:00','B6','order','未支付',now,payment_deadline=now+timedelta(minutes=45))
        class Verifier:
            async def refresh_one(self, record):
                record.status = '已支付'
                record.confirmed_at = datetime.now(CHINA_TZ)
                return record
        engine.retain_order_monitoring = True
        engine._order_monitors = OrderMonitorManager(Verifier(), engine.logger, engine._on_order_update)
        engine._records_by_slot = {order.time_slot: order}
        engine._active_result = {}
        engine.stop_event.set()
        engine._publish_final_result({})
        monitor = engine._order_monitors.start(order)
        await asyncio.sleep(0)
        assert updates[-1]['records'][0]['status'] == '已支付'
        assert updates[-1]['payment_monitoring'] is True
        assert updates[-1]['monitoring'] is False
        assert updates[-1]['missing'] == ['20:00-21:00']
        await engine.shutdown()
        assert monitor._task.done()
    asyncio.run(scenario())


def test_stop_before_engine_coroutine_first_runs_is_not_lost():
    from booking.engine import BookingEngine
    async def scenario():
        engine = BookingEngine(AppSettings())
        starts = []
        async def browser_start():
            starts.append(True)
            raise AssertionError('已经停止，不应启动浏览器')
        engine.browser.start = browser_start
        engine.stop()
        outcome = await engine.run()
        assert not starts
        assert outcome['monitoring'] is False
        assert engine.stop_event.is_set()
    asyncio.run(scenario())


def test_rebook_deadline_publishes_stopped_state_without_an_order_callback():
    from booking.engine import BookingEngine
    async def scenario():
        updates = []
        engine = BookingEngine(AppSettings(), result_callback=updates.append)
        engine._active_result = {'records': [], 'missing': list(engine.settings.time_slots), 'monitoring': True}
        # 时限已到，循环无需任何网络请求，也必须发布实际终态。
        task = asyncio.create_task(engine._rebook_cancelled_slot('19:00-20:00'))
        engine._rebook_tasks['19:00-20:00'] = task
        await task
        assert updates and updates[-1]['monitoring'] is False
        assert '监测已停止' in updates[-1]['missing_reasons']['19:00-20:00']
    asyncio.run(scenario())


@pytest.mark.parametrize('failure_kind', ['uncertain','quota','rejected'])
def test_fatal_rebook_reason_is_preserved_alongside_successful_order(failure_kind, monkeypatch):
    from booking.engine import BookingEngine
    from booking.models import BookingRecord
    from booking.reserver import SubmissionUncertainError, BookingQuotaReachedError, SubmissionRejectedError
    from booking.availability import AvailabilityState
    from time import perf_counter
    monkeypatch.setattr('booking.engine.notify_quota_reached', lambda *args: None)
    async def scenario():
        updates = []
        engine = BookingEngine(AppSettings(), result_callback=updates.append)
        class Availability:
            async def fetch_slots(self, date, time): return [resource(time,'B6')]
            def state_for(self, time): return AvailabilityState()
        class Reserving:
            def ready_candidates(self, plans): return plans
            async def execute_candidates(self, *args):
                raise {'uncertain': SubmissionUncertainError, 'quota': BookingQuotaReachedError,
                       'rejected': SubmissionRejectedError}[failure_kind]('离线真实拒绝原因')
        order = BookingRecord('19:00-20:00','B6','first','已支付',datetime.now(CHINA_TZ))
        engine._records_by_slot = {order.time_slot: order}
        engine._availability, engine._reserver = Availability(), Reserving()
        engine._active_result = {'records': [], 'monitoring': True}
        engine._monitor_deadline = perf_counter()+1
        await engine._rebook_cancelled_slot('20:00-21:00')
        assert '离线真实拒绝原因' in updates[-1]['message']
        assert '离线真实拒绝原因' in updates[-1]['missing_reasons']['20:00-21:00']
        assert updates[-1][{'uncertain':'submission_uncertain','quota':'quota_reached','rejected':'submission_rejected'}[failure_kind]]
        assert updates[-1]['records'][0]['order_id'] == 'first'
        assert updates[-1]['monitoring'] is False
    asyncio.run(scenario())


def test_single_plans_not_generated_when_different_court_dual_is_available():
    a, b = '19:00-20:00', '20:00-21:00'
    plans = build_candidates({a: [resource(a, 'B6')], b: [resource(b, 'A4')]},
                             (a,b), ['B6','A4'], True, True)
    assert plans and all(len(p.slots) == 2 for p in plans)


def test_nonconsecutive_same_court_description_does_not_claim_continuous():
    a, b = '18:00-19:00', '20:00-21:00'
    plan = build_candidates({a: [resource(a,'B6')], b: [resource(b,'B6')]}, (a,b), ['B6'])[0]
    assert '连续' not in plan.description


@pytest.mark.parametrize('monitoring, statuses, missing, expected', [
    (True, ['未支付'], ['20:00-21:00'], '已预约一个时段，继续寻找剩余时段'),
    (False, ['未支付'], ['20:00-21:00'], '已预约一个时段，监测已停止'),
    (False, ['未支付','已支付'], [], '已预约两个时段，待支付'),
    (False, ['已支付','已支付'], [], '已预约两个时段，已支付'),
])
def test_result_copy_uses_task_and_real_payment_states(monitoring, statuses, missing, expected):
    assert result_heading({'monitoring': monitoring, 'records': [{'status': s} for s in statuses],
                            'missing': missing}) == expected


def test_local_expiry_waits_school_verification_not_release():
    display = payment_order_display('未支付', 0, True)
    assert display['headline'] == '支付时限已到，等待学校核验'
    assert '释放' not in display['headline']


def test_payment_warning_only_below_ten_minutes_and_once_across_callbacks(monkeypatch):
    import booking.engine as module
    from booking.models import BookingRecord
    fixed = datetime(2026,10,11,12,0,tzinfo=CHINA_TZ)
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None): return fixed
    monkeypatch.setattr(module, 'datetime', Clock)
    warnings = []
    monkeypatch.setattr(module, 'notify_payment_due_soon', lambda order, logger: warnings.append(order.order_id))
    engine = module.BookingEngine(AppSettings())
    order = BookingRecord('19:00-20:00','B6','first','未支付',fixed,payment_deadline=fixed+timedelta(seconds=600))
    engine._warn_payment_due_soon([order])
    assert not warnings
    order.payment_deadline = fixed + timedelta(seconds=599)
    engine._warn_payment_due_soon([order])
    engine._warn_payment_due_soon([order])
    assert warnings == ['first']
    order.order_id = 'second'
    order.payment_deadline = fixed
    engine._warn_payment_due_soon([order])
    assert warnings == ['first']


def test_controller_survives_unsubscribe_and_reconnect_and_rejects_duplicate_start():
    from booking.task_service import TaskService
    class Engine:
        def __init__(self, settings, log, status, result, login):
            self.stop_event = asyncio.Event()
            self.settings, self.status, self.result = settings, status, result
        async def run(self):
            self.status('已准备就绪')
            self.result({'monitoring': True, 'records': [], 'missing': list(self.settings.time_slots)})
            await self.stop_event.wait()
            outcome = {'monitoring': False, 'records': [], 'missing': list(self.settings.time_slots)}
            self.result(outcome)
            return outcome
        def stop(self): self.stop_event.set()
        async def shutdown(self): pass

    async def scenario():
        service = TaskService()
        updates = []
        token = service.subscribe(updates.append)
        assert await service.start(AppSettings(), Engine)
        task = service.task
        await asyncio.sleep(0)
        assert service.state == 'monitoring'
        service.unsubscribe(token)
        await asyncio.sleep(0)
        assert not task.done()
        restored = []
        token2 = service.subscribe(restored.append)
        assert restored[-1]['result']['monitoring']
        assert not await service.start(AppSettings(), Engine)
        assert service.task is task
        service.stop()
        assert service.state == 'stopping'
        await task
        assert service.state == 'stopped'
        assert restored[-1]['result']['monitoring'] is False
        service.unsubscribe(token2)
        await service.shutdown()
    asyncio.run(scenario())


def test_cancellation_default_no_is_owned_by_backend_without_a_page():
    from booking.task_service import TaskService
    async def scenario():
        service = TaskService()
        decisions = []
        class Engine:
            stop_event = asyncio.Event()
            def stop(self): self.stop_event.set()
            def set_rebook_after_cancel(self, slot, answer): decisions.append((slot, answer))
        service.engine = Engine()
        service._result({'monitoring': True, 'records': [], 'missing': ['19:00-20:00'],
                         'cancel_decision_required': {'time_slot': '19:00-20:00', 'order_id': 'a'}})
        # 使用同一后台到期路径，不等待15秒，也不依赖前端计时器。
        await service._expire_decision('a', 0)
        assert decisions == [('19:00-20:00', False)]
        assert not service.pending_decisions
        service._result({'cancel_decision_required': {'time_slot': '19:00-20:00', 'order_id': 'a'}})
        assert not service.pending_decisions
        await service.shutdown()
    asyncio.run(scenario())
