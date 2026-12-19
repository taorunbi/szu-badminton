import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from tempfile import TemporaryDirectory

import pytest

from booking.models import BookingRecord, CourtSlot, RunMetrics
from config.settings import AppSettings, CHINA_TZ
from config.preferences import save_booking_settings, load_booking_settings, apply_booking_preferences


@pytest.fixture
def tmp_path():
    # 隔离在项目测试目录，避免 Windows 全局 pytest 临时目录权限影响测试。
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        yield Path(folder)


@pytest.mark.parametrize('minutes', [180, 240])
def test_long_duration_survives_saved_preferences(minutes, tmp_path):
    path = tmp_path / 'preferences.json'
    save_booking_settings({'monitor_duration_seconds': minutes * 60}, path)
    settings = AppSettings()
    apply_booking_preferences(settings, load_booking_settings(path))
    assert settings.monitor_duration_seconds == minutes * 60


def test_long_monitor_metrics_are_bounded_but_report_all_queries():
    metrics = RunMetrics()
    for value in range(2000):
        metrics.query_ms.append(float(value))
        metrics.verification_query_ms.append(float(value))
    assert len(metrics.query_ms) <= 512
    assert len(metrics.verification_query_ms) <= 512
    summary = metrics.as_dict()
    assert summary['query_count'] == 2000
    assert summary['query_mean_ms'] == 999.5
    assert summary['query_max_ms'] == 1999


def test_long_monitor_log_storage_and_handler_replacement_are_bounded(tmp_path):
    from logging.handlers import RotatingFileHandler
    from utils.logging import build_logger
    first = build_logger(tmp_path)
    old = first.handlers[0]
    assert isinstance(old,RotatingFileHandler)
    old.maxBytes = 1000  # 用小文件实际触发轮换，不写无关大日志。
    for i in range(150): first.info('离线轮换验证 %s %s',i,'测试'*30)
    assert len(list(tmp_path.glob('booking-*.log*'))) <= 3
    build_logger(tmp_path)
    assert old.stream is None


def test_waiting_login_is_truthful_in_all_result_summaries():
    from ui.presentation import result_heading,missing_status_badge,success_message
    partial = {'records':[{'status':'未支付'}],'missing':['20:00-21:00'],
               'monitoring':False,'waiting_login':True}
    assert result_heading(partial) == '等待重新登录'
    assert missing_status_badge('等待重新登录：查询已暂停',False)[0] == '等待重新登录'
    assert '恢复后继续' in success_message(1,1,False,waiting_login=True)


@pytest.mark.parametrize('minutes',[180,240])
def test_monitor_clock_not_reset_by_login_or_reconnection(monkeypatch,minutes):
    import booking.engine as mod
    import logging
    monkeypatch.setattr(mod,'build_logger',lambda *args:logging.getLogger('offline'))
    tick = [100.0]
    monkeypatch.setattr(mod,'perf_counter',lambda:tick[0])
    engine = mod.BookingEngine(AppSettings(operation_mode='scavenge',monitor_duration_seconds=minutes*60))
    engine._start_monitor_clock()
    start,deadline = engine._monitor_started_at,engine._monitor_deadline_at
    tick[0] += 60
    engine._start_monitor_clock()  # 重连/恢复初始化不能改写任务原始时钟。
    assert engine._monitor_deadline == 100.0+minutes*60
    assert (engine._monitor_started_at,engine._monitor_deadline_at) == (start,deadline)
    tick[0] = engine._monitor_deadline
    assert engine._recovery_remaining() == 0


def test_stopped_main_task_can_stop_pending_login_recovery():
    from booking.task_service import TaskService
    async def run():
        service = TaskService()
        service.task = asyncio.create_task(asyncio.sleep(0))
        await service.task
        stopped = asyncio.Event()
        recovery = asyncio.create_task(stopped.wait())
        service.engine = SimpleNamespace(stop=stopped.set,stop_event=stopped,_session_task=recovery)
        service._result({'waiting_login':True,'monitoring':False,'records':[]})
        assert service.busy and service.stop()
        await asyncio.sleep(.01)
        assert recovery.done() and service.state == 'stopped'
    asyncio.run(run())


def test_login_return_waits_exactly_one_second_and_closed_page_is_safe(monkeypatch):
    import booking.browser as mod
    import logging
    sleeps, calls = [],[]
    async def sleep(delay): sleeps.append(delay)
    class Session:
        async def send(self,command,*args):
            calls.append(command)
            return {'windowId':1}
        async def detach(self): calls.append('detach')
    class Context:
        async def new_cdp_session(self,page): return Session()
    monkeypatch.setattr(mod.asyncio,'sleep',sleep)
    async def run():
        browser = mod.BrowserManager(AppSettings(headless=False),logging.getLogger('offline'))
        browser.context = Context()
        browser.page = SimpleNamespace(is_closed=lambda:False)
        browser.return_to_platform_after_login()
        await browser._return_task
        assert sleeps == [1.0]
        assert calls == ['Browser.getWindowForTarget','Browser.setWindowBounds','detach']
        browser.page = SimpleNamespace(is_closed=lambda:True)
        browser.return_to_platform_after_login()
        await browser._return_task
        assert len(calls) == 3
    asyncio.run(run())


@pytest.mark.parametrize('recovery', ['success', 'manual', 'failure', 'deadline', 'stop', 'initial','wrong_account','unknown_identity','rediscovered','background_quota_unknown'])
def test_real_loop_session_recovery_keeps_first_order_and_original_deadline(monkeypatch, tmp_path, recovery):
    """真实引擎/排序/提交循环；只替代外部浏览器、登录网络及订单接口。"""
    import booking.engine as mod
    from booking.availability import AvailabilityState
    from booking.reserver import Reserver
    events, queries, submits, snapshots = [], [], [], []
    current = None
    clock = [100.0]
    first, second = '19:00-20:00', '20:00-21:00'
    now = datetime.now(CHINA_TZ)
    order = BookingRecord(first, 'B6', 'existing-first', '未支付', now,
                          payment_deadline=now+timedelta(minutes=45),role='预约人',owner_id='offline-user')
    def slot(time):
        a,b = time.split('-')
        return CourtSlot(time+'C7', time, a,b,'C7','粤海','venue')
    class Browser:
        def __init__(self,*args): self.page = SimpleNamespace(context=self)
        async def start(self): return self.page
        async def new_page(self): return object()
        async def save_state(self): events.append('saved')
        def return_to_platform_after_login(self, delay=1.5): events.append(('return',delay))
        async def close(self): pass
    class Login:
        def __init__(self,*args,**kwargs): pass
        async def ensure_login(self,page):
            events.append('login')
            if events.count('login') > 1:
                assert current._monitor_deadline == 14500.0
                if recovery == 'failure': raise RuntimeError('离线登录失败')
                if recovery == 'deadline':
                    clock[0] = 14501
                    await asyncio.sleep(0)
                if recovery == 'stop': current.stop()
                if recovery == 'manual':
                    assert not current._session_ready.is_set()
                    await asyncio.sleep(.01)  # 模拟人工验证，不替代真实认证判断
    class Navigator:
        def __init__(self,*args): pass
        async def enter_booking_page(self,page): events.append('navigate')
        async def capture_runtime_profile(self,page): return {}
    class Availability:
        last_notice = ''
        def __init__(self,*args): pass
        async def fetch_slots(self,date,time):
            queries.append(time)
            if recovery=='background_quota_unknown':
                from booking.quota import QuotaUnverifiedError
                current._session_error='额度待核验'
                raise QuotaUnverifiedError('角色待核验')
            if len(queries) == 1 and recovery != 'initial': raise PermissionError('Session 已过期')
            return [slot(time)]
        def state_for(self,time): return AvailabilityState()
    class Verifier:
        def __init__(self,*args): pass
        async def find_existing(self,date,times):
            if getattr(self,'wait_authenticated',None): await self.wait_authenticated()
            events.append(('existing',date))
            if recovery == 'initial' and sum(isinstance(e,tuple) and e[0]=='existing' for e in events) == 1:
                raise PermissionError('准备阶段登录失效')
            if recovery == 'rediscovered' and events.count('login') > 1:
                return [order,BookingRecord(second,'C7','existing-second','已支付',now,role='预约人',owner_id='offline-user')]
            return [order]
        async def refresh_one(self,record):
            if getattr(self,'wait_authenticated',None): await self.wait_authenticated()
            return record
    class Monitors:
        def __init__(self,*args): pass
        def start(self,record): pass
        async def shutdown(self): pass
    async def identity(page,configured,logger):
        if events.count('login') > 1:
            assert configured == '', '恢复时必须确认当前真实身份，不得回退到配置中的学号'
            if recovery == 'wrong_account': return 'another-user'
            if recovery == 'unknown_identity': return ''
        return 'offline-user'
    async def submit(self,date,resource):
        submits.append(resource.time_slot)
        return BookingRecord(resource.time_slot,'C7','new-second','未支付',now,role='预约人',owner_id='offline-user')
    async def finish_payments(self,*args): self.stop_event.set()
    async def fast_wait(self,*args): await asyncio.sleep(0)
    for name,obj in {'BrowserManager':Browser,'LoginManager':Login,'Navigator':Navigator,
                     'AvailabilityClient':Availability,'Verifier':Verifier,'OrderMonitorManager':Monitors,
                     'resolve_current_user_id':identity}.items(): monkeypatch.setattr(mod,name,obj)
    monkeypatch.setattr(mod,'DATA_DIR',tmp_path)
    monkeypatch.setattr(mod,'perf_counter',lambda:clock[0])
    monkeypatch.setattr(mod,'notify_windows',lambda *args:None)
    monkeypatch.setattr(Reserver,'submit',submit)
    monkeypatch.setattr(mod.BookingEngine,'_monitor_pending_payments',finish_payments)
    monkeypatch.setattr(mod.BookingEngine,'_current_poll_interval',lambda self:.001)
    monkeypatch.setattr(mod.BookingEngine,'_wait_or_stop',fast_wait)
    async def run():
        nonlocal current
        current = mod.BookingEngine(AppSettings(operation_mode='scavenge',display_name='离线测试',
                                  monitor_duration_seconds=14400),result_callback=snapshots.append)
        outcome = await asyncio.wait_for(current.run(),timeout=2)
        assert ('return',1.0) in events
        assert current._monitor_deadline == 14500.0
        assert outcome['records'][0]['order_id'] == 'existing-first'
        if recovery in ('success','manual','initial','rediscovered'):
            assert outcome['ok']
            assert queries == ([second] if recovery in ('initial','rediscovered') else [second,second])
            assert submits == ([] if recovery == 'rediscovered' else [second])
            assert len([e for e in events if isinstance(e,tuple) and e[0]=='existing']) == (3 if recovery == 'initial' else 2)
            assert any(s.get('waiting_login') and not s.get('monitoring') for s in snapshots)
        else:
            assert not submits
            assert not outcome['monitoring']
            assert outcome['missing'] == [second]
            if recovery == 'failure':
                assert events.count('login') <= 4
                assert '登录' in outcome['missing_reasons'][second]
            if recovery in ('wrong_account','unknown_identity'):
                assert outcome.get('submission_rejected')
            if recovery=='background_quota_unknown':
                assert outcome.get('quota_unverified') and len(queries)==1
        await current.shutdown()
    asyncio.run(run())


def test_submission_auth_failure_is_recoverable_not_unknown_order():
    from booking.reserver import Reserver
    class Page:
        async def evaluate(self,*args): return {'status':401,'contentType':'text/html','text':'请先登录'}
    class Logger:
        def info(self,*args): pass
    async def run():
        reserver = Reserver(Page(),'https://example.test','offline-user','离线',Logger())
        from booking.models import CandidatePlan
        slot = CourtSlot('one','19:00-20:00','19:00','20:00','B6','粤海','venue')
        with pytest.raises(PermissionError):
            await reserver.execute_candidates('2026-10-12',[CandidatePlan((slot,),0,(0,),'')],12,True)
    asyncio.run(run())


def test_recovered_existing_order_never_reaches_actual_submission():
    from booking.reserver import Reserver
    import logging
    async def run():
        calls = []
        class Page:
            async def evaluate(self,*args):
                calls.append('posted')
                return {'status':200,'contentType':'application/json','text':'{"code":"1","msg":"模拟拒绝"}'}
        occupied = set()
        reserver = Reserver(Page(),'https://example.test','offline-user','离线',logging.getLogger('offline'))
        async def restored(): occupied.add('19:00-20:00')
        reserver.wait_authenticated = restored
        reserver.can_submit = lambda slot:slot.time_slot not in occupied
        slot = CourtSlot('one','19:00-20:00','19:00','20:00','B6','粤海','venue')
        assert await reserver.submit('2026-10-12',slot) is None
        assert not calls, '恢复登录重新识别出的订单，不得再次发送预约请求'
    asyncio.run(run())


def test_queued_order_query_does_not_navigate_after_session_gate_closes():
    from booking.verifier import Verifier
    import logging
    async def run():
        verifier = Verifier(None,'http://offline.invalid',Path('config/selectors.json'),logging.getLogger('offline'))
        ready,opened = asyncio.Event(),asyncio.Event()
        ready.set()
        calls = []
        async def before_lock():
            await ready.wait()
            await asyncio.sleep(0)
        def in_lock():
            if not ready.is_set(): raise PermissionError('会话恢复中')
        async def navigate(record):
            calls.append('navigated')
            opened.set()
            await asyncio.sleep(.01)
            raise PermissionError('登录页')
        verifier.wait_authenticated = before_lock
        verifier.check_authenticated = in_lock
        verifier.on_session_expired = ready.clear
        verifier._refresh_one_unlocked = navigate
        first = asyncio.create_task(verifier.refresh_one(object()))
        await opened.wait()
        second = asyncio.create_task(verifier.refresh_one(object()))
        outcomes = await asyncio.gather(first,second,return_exceptions=True)
        assert all(isinstance(o,PermissionError) for o in outcomes)
        assert calls == ['navigated'], '已排队的认证查询也必须暂停，但不得持锁等待恢复'
    asyncio.run(run())


def test_queued_availability_query_checks_gate_inside_page_lock():
    from booking.availability import AvailabilityClient
    import logging
    async def run():
        calls = []
        class Page:
            async def evaluate(self,*args): calls.append('queried')
        lock = asyncio.Lock()
        await lock.acquire()
        client = AvailabilityClient(Page(),'http://offline.invalid',logging.getLogger('offline'),lock)
        def closed(): raise PermissionError('登录恢复中')
        task = asyncio.create_task(client.fetch_raw('2026-10-12','19:00-20:00'))
        await asyncio.sleep(0)
        client.check_authenticated = closed
        lock.release()
        with pytest.raises(PermissionError): await task
        assert not calls
    asyncio.run(run())


def test_long_monitor_discards_finished_order_controllers():
    from booking.order_monitor import OrderMonitorManager
    import logging
    class Verifier:
        async def refresh_one(self,record): record.status = '取消预约'
    async def run():
        manager = OrderMonitorManager(Verifier(),logging.getLogger('offline'),lambda record:None)
        try:
            for number in range(30):
                record = BookingRecord('19:00-20:00','B6',str(number),'未支付',datetime.now(CHINA_TZ))
                controller = manager.start(record)
                await controller._task
                assert len(manager.monitors) == 1, '已结束的历史控制器不能持续累积'
        finally: await manager.shutdown()
    asyncio.run(run())
