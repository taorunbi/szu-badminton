"""只供离线 UI 测试：替换预约引擎、隔离设置，不会连接学校。"""
import asyncio
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nicegui import app, ui
import ui.main as screen
import config.preferences as prefs
from config.settings import CHINA_TZ
from booking.engine import BookingEngine as RealEngine
from booking.models import BookingRecord
from utils.pwa import register_pwa

path = Path(sys.argv[2]) / 'preferences.json'
screen.load_court_groups = lambda: prefs.load_court_groups(path)
fail_priority_save = False
hold_preparation = False
def save_court_groups(groups):
    global fail_priority_save
    if fail_priority_save:
        fail_priority_save = False
        raise OSError('离线模拟目录不可写')
    return prefs.save_court_groups(groups,path)
screen.save_court_groups = save_court_groups
screen.load_booking_settings = lambda: prefs.load_booking_settings(path)
screen.save_booking_settings = lambda values: prefs.save_booking_settings(values, path)
screen.preferences_service = screen.SharedPreferences(path,is_busy=lambda:screen.task_service.busy,court_writer=save_court_groups)
os.environ.update(SZU_USERNAME='', SZU_PASSWORD='', SZU_DISPLAY_NAME='', SZU_UI_PORT=sys.argv[1])


class OfflineEngine:
    current = None

    def __init__(self, settings, log, status, result, login):
        OfflineEngine.current = self
        self.settings, self.result, self.login = settings, result, login
        self.status = status
        self.log = log
        self.stop_event = asyncio.Event()
        self.prepare_gate = asyncio.Event()
        self.snapshot = {}

    async def run(self):
        self.login('已登录')
        self.status('已准备就绪')
        if hold_preparation:
            await self.prepare_gate.wait()
        self.status('正在监测所选时段')
        first = self.settings.time_slots[0]
        remaining = list(self.settings.time_slots[1:])
        now = datetime.now(CHINA_TZ)
        self.snapshot = {'ok': False, 'date': self.settings.target_date.isoformat(),
            'monitor_started_at':now.isoformat(),
            'monitor_deadline_at':(now+timedelta(seconds=self.settings.monitor_duration_seconds)).isoformat(),
            'monitoring': True, 'payment_monitoring': True, 'partial': True,
            'records': [{'time_slot': first, 'court_name': 'B6', 'order_id': 'offline-order',
                         'status': '未支付', 'payment_deadline': (now + timedelta(minutes=45)).isoformat(),
                         'reservation_date': self.settings.target_date.isoformat()}],
            'missing': remaining, 'missing_reasons': {s: '正在寻找可预约场地' for s in remaining},
            'message': '离线模拟：一个时段已创建，继续寻找剩余时段'}
        self.result(dict(self.snapshot))
        await self.stop_event.wait()
        self.snapshot.update(monitoring=False, payment_monitoring=True, message='监测已停止，成功订单已保留',
                             missing_reasons={s: '监测已停止，尚未预约成功' for s in self.snapshot['missing']})
        self.snapshot.pop('cancel_decision_required', None)
        self.result(dict(self.snapshot))
        return self.snapshot

    def stop(self):
        self.prepare_gate.set()
        self.stop_event.set()
    async def shutdown(self): pass
    _record_dict = staticmethod(RealEngine._record_dict)
    async def verify_payment_now(self, order_id):
        record = next(r for r in self.snapshot['records'] if r['order_id'] == order_id)
        return BookingRecord(time_slot=record['time_slot'],court_name=record['court_name'],order_id=order_id,
            status=record['status'],submitted_at=datetime.now(CHINA_TZ),
            payment_deadline=datetime.fromisoformat(record['payment_deadline']),reservation_date=record['reservation_date'])
    def update_court_priorities(self, order, tiers, excluded):
        self.settings.excluded_courts = excluded
    def set_rebook_after_cancel(self, slot, answer):
        self.snapshot.pop('cancel_decision_required', None)
        self.result(dict(self.snapshot))


screen.BookingEngine = OfflineEngine


@app.get('/_offline/preferences')
def preferences(): return prefs._read_preferences(path)


@app.post('/_offline/fail_save')
async def fail_save():
    global fail_priority_save
    fail_priority_save = True
    return {'ok':True}


@app.post('/_offline/preparation/{action}')
async def preparation(action:str):
    global hold_preparation
    hold_preparation = action == 'hold'
    if action == 'release' and OfflineEngine.current:
        OfflineEngine.current.prepare_gate.set()
    return {'ok':True}


@app.post('/_offline/reset_logs')
async def reset_logs():
    screen.task_service.logs.clear()
    screen.task_service._emit()
    return {'ok':True}


@app.post('/_offline/status/{status}')
async def status(status: str):
    engine = OfflineEngine.current
    engine.snapshot['records'][0]['status'] = status
    if status == '取消预约':
        engine.snapshot['cancel_decision_required'] = {'time_slot': engine.settings.time_slots[0], 'order_id': 'offline-order'}
    engine.result(dict(engine.snapshot))
    return {'ok': True}


@app.post('/_offline/logs')
async def logs(count:int=8):
    for index in range(1,count+1):
        screen.task_service._log(f'2026-10-11 12:30:00.{index:03d} | INFO | 状态：离线事件 {index}')
    return {'ok': True}


@app.post('/_offline/toasts')
async def toasts(count:int=4):
    for index in range(count):
        screen.task_service._emit({'message':f'离线通知 {index+1}',
            'type':['positive','info','warning','negative'][index%4]})
    return {'ok':True}


@app.post('/_offline/login_wait/{waiting}')
async def login_wait(waiting:bool):
    engine = OfflineEngine.current
    engine.login('未登录' if waiting else '已登录')
    engine.status('等待重新登录：请在学校登录窗口完成验证' if waiting else '正在监测所选时段')
    engine.snapshot.update(waiting_login=waiting,monitoring=not waiting,payment_monitoring=not waiting)
    engine.result(dict(engine.snapshot))
    return {'ok':True}


@app.get('/_offline/snapshot')
async def snapshot(): return OfflineEngine.current.snapshot if OfflineEngine.current else {}


@app.post('/_offline/sync_stop')
async def sync_stop():
    engine = OfflineEngine.current
    engine.snapshot['payment_monitoring'] = False
    engine.result(dict(engine.snapshot))
    return {'ok':True}


@app.post('/_offline/scenario/{scenario}')
async def scenario(scenario:str):
    engine = OfflineEngine.current
    first = dict(engine.snapshot['records'][0])
    second = {**first,'time_slot':engine.settings.time_slots[1],'order_id':'offline-second','court_name':'C7'}
    if scenario == 'two_pending':
        first['status'],second['status'] = '未支付','待支付'
        engine.snapshot.update(records=[first,second],missing=[],ok=True,monitoring=False)
    elif scenario == 'two_paid':
        first['status'],second['status'] = '已支付','已支付'
        engine.snapshot.update(records=[first,second],missing=[],ok=True,monitoring=False)
    elif scenario == 'expired_pending':
        first.update(status='未支付',payment_deadline=(datetime.now(CHINA_TZ)-timedelta(seconds=2)).isoformat())
        engine.snapshot.update(records=[first],missing=[second['time_slot']],ok=False)
    elif scenario == 'released':
        first['status'] = '已释放'
        engine.snapshot.update(records=[first],missing=list(engine.settings.time_slots),ok=False)
    else:
        raise ValueError(scenario)
    engine.snapshot.pop('cancel_decision_required',None)
    engine.result(dict(engine.snapshot))
    return {'ok':True}


@ui.page('/')
def index(): screen.build_ui()

@app.get('/_offline/shutdown')
def shutdown_offline():
    app.shutdown()
    return {'ok':True}

# 连接测试明确启用；默认历史UI用例继续使用未代理的本机模拟服务。
connections_enabled = os.getenv('SZU_OFFLINE_CONNECTIONS')=='1'
proxy_model = os.getenv('SZU_OFFLINE_NGROK')=='1'
connections_enabled = connections_enabled or proxy_model
if connections_enabled:
    from utils.connections import ConnectionConfig,ConnectionService
    from utils.access import LanAccess
    service = ConnectionService(ConnectionConfig.from_env(),int(sys.argv[1]),path=Path(sys.argv[2])/'devices.json')
    screen.connection_service = service
    if proxy_model:service.proxy_secret=os.environ['SZU_OFFLINE_PROXY_SECRET']
    app.add_middleware(LanAccess,service=service)
    app.on_startup(service.start)
    app.on_shutdown(service.shutdown)
    @app.post('/_offline/expire_connection_code')
    def expire_test_code():
        service.pairing._expires = service.pairing.clock()-1
        return {'ok':True}

app.on_shutdown(screen.task_service.shutdown)
register_pwa(app)

ui.run(host='0.0.0.0' if connections_enabled and not proxy_model else '127.0.0.1', port=int(sys.argv[1]), show=False, reload=False,
       title='SZU offline UI test', storage_secret='offline-test-only')
