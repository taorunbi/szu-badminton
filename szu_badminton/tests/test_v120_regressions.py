import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
import pytest

from booking.engine import BookingEngine
from booking.models import BookingRecord, CandidatePlan, CourtSlot
from booking.order_monitor import OrderMonitor
from booking.ranking import build_candidates
from booking.reserver import Reserver
from config.preferences import court_order_from_groups, load_court_groups, save_court_groups
from config.settings import AppSettings, CHINA_TZ
from ui.presentation import payment_order_display, success_message
from config import preferences


class Logger:
    def info(self, *args): pass
    def warning(self, *args): pass


def slot(time, court):
    start, end = time.split('-')
    return CourtSlot(court + time, time, start, end, court, '粤海', 'venue')


def record(time='19:00-20:00', status='未支付', oid='1'):
    now = datetime.now(CHINA_TZ)
    return BookingRecord(time, 'B6', oid, status, now, payment_deadline=now - timedelta(seconds=1),
                         role='预约人',owner_id='offline-user',role_evidence='fixture confirmed owner')


def test_excluded_courts_never_enter_dual_or_single_candidates():
    a, b = '19:00-20:00', '20:00-21:00'
    plans = build_candidates({a: [slot(a, 'B6'), slot(a, 'C6')], b: [slot(b, 'B6')]},
                             (a, b), ['B6', 'C6'], allow_single_fallback=True,
                             excluded_courts={'B6'})
    assert plans
    assert all(s.court_name != 'B6' for p in plans for s in p.slots)


def test_exclusion_persists_and_does_not_overwrite_other_preferences():
    path = Path(__file__).with_name('_v120_preferences.json')
    try:
        path.write_text(json.dumps({'booking_settings': {'time_slots': ['19:00-20:00']}}), encoding='utf-8')
        groups = save_court_groups({'high': ['C6'], 'excluded': ['B6']}, path)
        assert load_court_groups(path) == groups
        assert 'B6' not in court_order_from_groups(groups)
        assert json.loads(path.read_text(encoding='utf-8'))['booking_settings']['time_slots'] == ['19:00-20:00']
        assert sum(map(len, groups.values())) == 32
    finally:
        path.unlink(missing_ok=True)


def test_local_deadline_does_not_mark_unpaid_order_released():
    class Verifier:
        calls = 0
        async def refresh_one(self, order):
            self.calls += 1
            if self.calls == 2: order.status = '取消预约'
            return order
    async def scenario():
        verifier = Verifier()
        order = record()
        statuses = []
        monitor = OrderMonitor(order, verifier, Logger(), lambda r: statuses.append(r.status), poll_interval=.001)
        monitor.start()
        await asyncio.wait_for(monitor._task, 1)
        assert verifier.calls == 2
        assert '已超时/已释放' not in statuses
    asyncio.run(scenario())


def test_cancelled_order_prompts_once_per_order_even_after_decision():
    updates = []
    engine = BookingEngine(AppSettings(), result_callback=updates.append)
    order = record(status='取消预约')
    engine._records_by_slot = {order.time_slot: order}
    engine._active_result = {'monitoring': True, 'records': []}
    engine._monitor_deadline = float('inf')
    engine._on_order_update(order)
    engine.set_rebook_after_cancel(order.time_slot, False)
    engine._on_order_update(order)
    assert sum(bool(r.get('cancel_decision_required')) for r in updates) == 1


def test_stopped_partial_success_copy_does_not_claim_continuing():
    assert '继续' not in success_message(1, 1, monitoring=False)
    assert '释放' not in payment_order_display('未支付', 0, False)['headline']
    assert '学校' in payment_order_display('未支付', 0, False)['headline']


def test_new_default_enables_single_fallback():
    assert AppSettings().allow_single_fallback is True


def test_submission_enforces_latest_exclusion_between_two_slots():
    async def scenario():
        settings = AppSettings()
        reserver = Reserver(None, 'https://example.test', '', '', Logger(), settings=settings)
        calls = []
        async def submit(date, s):
            calls.append(s.court_name)
            settings.excluded_courts.add('C6')
            return record(s.time_slot)
        reserver.submit = submit
        a, b = slot('19:00-20:00', 'B6'), slot('20:00-21:00', 'C6')
        records, attempts = await reserver.execute_candidates('2026-10-12', [CandidatePlan((a,b),0,(0,), '')], 12, True)
        assert calls == ['B6']
        assert attempts == 1
        assert len(records) == 1
    asyncio.run(scenario())


def test_failed_first_slot_does_not_proactively_submit_second_when_no_fallback():
    async def scenario():
        reserver = Reserver(None, 'https://example.test', '', '', Logger(), settings=AppSettings())
        calls = []
        async def submit(date, s):
            calls.append(s.time_slot)
            return None
        reserver.submit = submit
        a, b = slot('19:00-20:00', 'B6'), slot('20:00-21:00', 'C6')
        await reserver.execute_candidates('2026-10-12', [CandidatePlan((a,b),0,(0,), '')], 12, True)
        assert calls == ['19:00-20:00']
    asyncio.run(scenario())


def test_partial_success_keeps_second_slot_after_payment_callback_and_stops_honestly():
    updates = []
    engine = BookingEngine(AppSettings(), result_callback=updates.append)
    engine._booking_loop_active = True
    order = record()
    engine._records_by_slot = {order.time_slot: order}
    engine._active_result = {'records': [], 'missing_reasons': {'20:00-21:00': '正在继续监测'}}
    engine._publish_payment_progress(engine._active_result, engine._records_by_slot, 1)
    assert updates[-1]['missing'] == ['20:00-21:00']
    assert updates[-1]['monitoring'] is True
    assert updates[-1]['ok'] is False
    engine._on_order_update(order)
    assert engine._scannable_missing(engine._records_by_slot) == ['20:00-21:00']
    engine.stop_event.set()
    engine._publish_payment_progress(engine._active_result, engine._records_by_slot, 1)
    assert updates[-1]['monitoring'] is False
    assert '继续' not in updates[-1]['missing_reasons']['20:00-21:00']


def test_default_settings_restore_saved_single_selection_and_never_credentials():
    settings = AppSettings()
    preferences.apply_booking_preferences(settings, {'time_slots': ['13:00-14:00'],
        'allow_single_fallback': True, 'operation_mode': 'scavenge', 'password': 'must-not-load'})
    assert settings.time_slots == ('13:00-14:00',)
    assert settings.allow_single_fallback is True
    assert settings.operation_mode == 'scavenge'
    assert settings.password == ''


def test_paid_partial_order_does_not_claim_all_targets_completed():
    from ui.presentation import result_heading, merge_verified_record
    result = {'records': [{'time_slot': '19:00-20:00', 'order_id': '1', 'status': '已支付'}],
              'missing': ['20:00-21:00'], 'monitoring': False, 'payment_monitoring': True}
    assert '预约完成' not in result_heading(result)
    changed = merge_verified_record(result, {'time_slot': '19:00-20:00', 'order_id': '1', 'status': '取消预约'})
    assert set(changed['missing']) == {'19:00-20:00', '20:00-21:00'}
    assert changed['ok'] is False


def test_suppressed_slot_badge_never_claims_scanning_due_to_other_slot():
    from ui.presentation import missing_status_badge
    assert missing_status_badge('原订单已取消，已选择不再抢该时段', True)[0] == '已停止该时段'
    assert missing_status_badge('原订单已取消，等待选择是否继续抢', True)[0] == '等待确认'


def test_cooldown_failed_first_slot_cannot_leak_into_single_second_submission():
    async def scenario():
        reserver = Reserver(None, 'https://example.test', '', '', Logger(), settings=AppSettings())
        a, b = slot('19:00-20:00', 'B6'), slot('20:00-21:00', 'B6')
        calls = []
        async def submit(date, s):
            calls.append(s.time_slot)
            return None
        reserver.submit = submit
        plan = CandidatePlan((a,b), 0, (0,), '')
        await reserver.execute_candidates('2026-10-12', [plan], 12, True)
        await reserver.execute_candidates('2026-10-12', [plan], 12, True)
        assert calls == ['19:00-20:00']
    asyncio.run(scenario())


@pytest.mark.parametrize('slow_verification', [False, True])
@pytest.mark.parametrize('single_first, stop_in_query, quota_before_start', [(False, False, False), (True, False, False), (False, True, False), (False, False, True)])
def test_real_engine_loop_continues_second_slot_after_partial_success(monkeypatch, slow_verification, single_first, stop_in_query, quota_before_start):
    """运行真实主循环和候选提交逻辑，仅替换外部网页/接口与通知。"""
    from types import SimpleNamespace
    from tempfile import TemporaryDirectory
    import booking.engine as module
    from booking.availability import AvailabilityState
    calls, queries, results = [], [], []
    second_booked = None
    current_engine = None
    real_monitors = module.OrderMonitorManager

    class Browser:
        def __init__(self, *args): pass
        async def start(self): return SimpleNamespace(context=self)
        async def new_page(self): return object()
        async def save_state(self): pass
        def return_to_platform_after_login(self, *args): pass
        async def close(self): pass

    class Login:
        def __init__(self, *args, **kwargs): pass
        async def ensure_login(self, page): pass

    class Navigator:
        def __init__(self, *args): pass
        async def enter_booking_page(self, page): pass
        async def capture_runtime_profile(self, page): return {}

    class Availability:
        last_notice = ''
        def __init__(self, *args): pass
        async def fetch_slots(self, date, time):
            queries.append(time)
            if stop_in_query:
                current_engine.stop()
            if single_first and len(queries) == 2:
                return []
            # 第二轮只有剩余时段需要查询，换一个场避开失败场的冷却。
            return [slot(time, 'C6' if len(queries) > 2 else 'B6')]
        def state_for(self, time): return AvailabilityState()

    class Verifier:
        def __init__(self, *args): pass
        async def find_existing(self, *args):
            return [record('19:00-20:00',oid='existing-selected'), record('18:00-19:00',oid='existing-other')] if quota_before_start else []
        async def verify(self, records):
            if slow_verification:
                await second_booked.wait()
            for r in records:
                r.status = '未支付'
                r.confirmed_at = datetime.now(CHINA_TZ)
            return records
        async def refresh_one(self, order):
            await second_booked.wait()
            order.status = '未支付'
            order.confirmed_at = datetime.now(CHINA_TZ)
            return order

    class Monitors:
        def __init__(self, *args): pass
        def start(self, order): pass
        async def shutdown(self): pass

    async def identity(*args): return 'offline-user'
    async def submit(self, date, resource):
        calls.append((resource.time_slot, resource.court_name))
        if resource.time_slot == '20:00-21:00' and resource.court_name == 'B6':
            return None
        if resource.time_slot == '20:00-21:00':
            second_booked.set()
        return record(resource.time_slot, oid=str(len(calls)))
    async def finish_payments(self, *args): self.stop_event.set()

    for name, obj in {'BrowserManager': Browser, 'LoginManager': Login, 'Navigator': Navigator,
                      'AvailabilityClient': Availability, 'Verifier': Verifier,
                      'OrderMonitorManager': real_monitors if slow_verification else Monitors,
                      'resolve_current_user_id': identity}.items():
        monkeypatch.setattr(module, name, obj)
    monkeypatch.setattr(module, 'notify_windows', lambda *args: None)
    monkeypatch.setattr(module, 'notify_quota_reached', lambda *args: None)
    monkeypatch.setattr(Reserver, 'submit', submit)
    monkeypatch.setattr(BookingEngine, '_monitor_pending_payments', finish_payments)
    monkeypatch.setattr(BookingEngine, '_current_poll_interval', lambda self: .001)
    async def scenario():
        nonlocal second_booked, current_engine
        second_booked = asyncio.Event()
        engine = BookingEngine(AppSettings(operation_mode='scavenge', display_name='离线测试',
                               monitor_duration_seconds=2, allow_single_fallback=single_first), result_callback=results.append)
        current_engine = engine
        outcome = await asyncio.wait_for(engine.run(), timeout=1)
        if quota_before_start:
            assert outcome['quota_reached']
            assert outcome['records'][0]['order_id'] == 'existing-selected'
            assert outcome['missing'] == ['20:00-21:00']
            assert not queries and not calls
            return
        if stop_in_query:
            assert queries == ['19:00-20:00']
            assert not calls
            assert not outcome['monitoring']
            return
        assert outcome['ok'] is True
        assert len(outcome['records']) == 2
        assert queries == ['19:00-20:00', '20:00-21:00', '20:00-21:00']
        assert calls == ([('19:00-20:00', 'B6'), ('20:00-21:00', 'C6')] if single_first else
                         [('19:00-20:00', 'B6'), ('20:00-21:00', 'B6'), ('20:00-21:00', 'C6')])
        assert any(r.get('missing') == ['20:00-21:00'] and r.get('monitoring') for r in results)
        assert outcome['monitoring'] is False
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        monkeypatch.setattr(module, 'DATA_DIR', Path(folder))
        asyncio.run(scenario())


def test_confirmation_metric_measures_submit_to_real_confirmation_once():
    from booking.models import RunMetrics
    metrics = RunMetrics()
    order = record()
    metrics.record_confirmations([order])
    assert metrics.order_confirmation_ms == []
    order.confirmed_at = order.submitted_at + timedelta(milliseconds=675)
    metrics.record_confirmations([order])
    metrics.record_confirmations([order])
    assert metrics.order_confirmation_ms == [675.0]
    metrics.detected_tick = 10
    metrics.mark_submit(order.submitted_at, 10.017)
    assert metrics.detection_to_submit_ms == 17.0


def test_exclusions_can_be_changed_after_ranking_but_before_submit():
    async def scenario():
        class Page:
            async def evaluate(self, *args):
                raise AssertionError('排除场地不应发出真实提交')
        settings = AppSettings(excluded_courts={'B6'})
        reserver = Reserver(Page(), 'https://example.test', '', '', Logger(), settings=settings)
        assert await reserver.submit('2026-10-12', slot('19:00-20:00', 'B6')) is None
    asyncio.run(scenario())


def test_shared_failed_first_court_does_not_submit_second_from_next_dual_plan():
    async def scenario():
        reserver = Reserver(None, 'https://example.test', '', '', Logger(), settings=AppSettings())
        a = slot('19:00-20:00', 'B6')
        b, c = slot('20:00-21:00', 'B6'), slot('20:00-21:00', 'C6')
        calls = []
        async def submit(date, s):
            calls.append(s.time_slot)
            return None
        reserver.submit = submit
        await reserver.execute_candidates('2026-10-12', [CandidatePlan((a,b), 0, (0,), ''),
              CandidatePlan((a,c), 2, (2,), '')], 12, True)
        assert calls == ['19:00-20:00']
    asyncio.run(scenario())


def test_ready_candidates_respect_cooldown_without_claiming_no_empty_courts():
    from time import monotonic
    reserver = Reserver(None, 'https://example.test', '', '', Logger(), settings=AppSettings())
    a, b = slot('19:00-20:00', 'B6'), slot('20:00-21:00', 'B6')
    dual = CandidatePlan((a,b), 0, (0,), '')
    single = CandidatePlan((b,), 10, (10,), '')
    reserver._last_attempt[(a.time_slot, a.wid)] = monotonic()
    assert reserver.ready_candidates([dual]) == []
    assert reserver.ready_candidates([single]) == [single]
    reserver.settings.allow_single_fallback = True
    assert reserver.ready_candidates([dual]) == []  # 保底不能把仍存在的双场候选拆成单场。


def test_explicit_creation_column_not_confused_with_later_session_start():
    from booking.verifier import parse_existing_row
    text = '202610110000000001 2026-10-11 19:00-20:00 2026-10-11 18:20:00 羽毛球场B6 未支付'
    parsed = parse_existing_row(text, '2026-10-11', ('19:00-20:00',), '未支付', '2026-10-11 18:20:00')
    assert parsed[-1].hour == 18 and parsed[-1].minute == 20
    assert parse_existing_row(text, '2026-10-11', ('19:00-20:00',), '未支付', '')[-1] is None


def test_submission_attempt_cap_is_respected_and_not_silently_four():
    async def scenario():
        reserver = Reserver(None, 'https://example.test', '', '', Logger(), settings=AppSettings())
        calls = []
        async def submit(date, s):
            calls.append(s.court_name)
            return None
        reserver.submit = submit
        plans = [CandidatePlan((slot('19:00-20:00', c),), 10, (10,), '') for c in ['B6','B7','C6','C7','A6','A7']]
        records, attempts = await reserver.execute_candidates('2026-10-12', plans, 5, True)
        assert len(calls) == attempts == 5
        assert not records
    asyncio.run(scenario())


def test_same_court_only_keeps_first_and_does_not_submit_different_second():
    async def scenario():
        reserver = Reserver(None, 'https://example.test', '', '', Logger(), settings=AppSettings(allow_different_courts=False))
        calls = []
        async def submit(date, s):
            calls.append((s.time_slot, s.court_name))
            return record(s.time_slot) if s.time_slot == '19:00-20:00' else None
        reserver.submit = submit
        a = slot('19:00-20:00', 'B6')
        b, c = slot('20:00-21:00', 'B6'), slot('20:00-21:00', 'C6')
        records, attempts = await reserver.execute_candidates('2026-10-12', [CandidatePlan((a,b),0,(0,),''),
                               CandidatePlan((a,c),2,(2,),'')], 12, False)
        assert calls == [('19:00-20:00', 'B6'), ('20:00-21:00', 'B6')]
        assert len(records) == 1
    asyncio.run(scenario())


def test_stop_during_preparation_cancels_login_wait_without_submitting():
    async def scenario():
        engine = BookingEngine(AppSettings())
        waiting = asyncio.Event()
        task = asyncio.create_task(waiting.wait())
        engine._run_task = task
        engine._preparing = True
        engine.stop()
        await asyncio.gather(task, return_exceptions=True)
        assert task.cancelled()
        assert engine.stop_event.is_set()
    asyncio.run(scenario())
