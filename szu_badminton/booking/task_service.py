"""进程级任务持有者。网页只订阅快照，断开连接不会取消预约任务。"""
from __future__ import annotations

import asyncio
import contextvars
from collections import deque
from copy import deepcopy
from datetime import datetime, timedelta

from config.settings import CHINA_TZ


STATE_LABELS = {'starting': '正在启动', 'ready': '已准备就绪', 'monitoring': '正在监测',
                'waiting_login': '等待重新登录',
                'booking': '正在预约', 'stopping': '停止中', 'stopped': '已停止'}


class TaskService:
    def __init__(self):
        self.engine = None
        self.task = None
        self.settings = None
        self.state = 'stopped'
        self.status = '未启动'
        self.login_status = '未检测'
        self.result = None
        self.logs = deque(maxlen=200)
        self.pending_decisions = {}
        self._decision_tasks = {}
        self._seen_cancellations = set()
        self._subscribers = {}
        self._start_lock = asyncio.Lock()
        self._ready_announced = False
        self.payment_warning_notified = set()

    @property
    def busy(self):
        return bool((self.task and not self.task.done() and self.state != 'stopped') or
                    (self.result or {}).get('monitoring') or (self.result or {}).get('waiting_login') or self._start_lock.locked())

    def snapshot(self):
        return {'state': self.state, 'status': self.status, 'login_status': self.login_status,
                'result': deepcopy(self.result), 'logs': list(self.logs),
                'settings': self.settings, 'engine': self.engine, 'task': self.task,
                'decisions': deepcopy(self.pending_decisions)}

    def subscribe(self, callback):
        token = object()
        self._subscribers[token] = callback
        callback(self.snapshot())
        return token

    def unsubscribe(self, token):
        self._subscribers.pop(token, None)

    def _emit(self, event=None):
        snapshot = self.snapshot()
        if event:
            snapshot['event'] = event
        for callback in list(self._subscribers.values()):
            try:
                callback(snapshot)
            except Exception:
                # 失效的页面不能影响后台抢场；断开回调负责解除订阅。
                pass

    def _log(self, line):
        self.logs.append(line)
        self._emit({'log': line})

    def _login(self, value):
        self.login_status = value
        self._emit()

    def _status(self, value):
        self.status = value
        event = None
        if self.state != 'stopping':
            if value.startswith('等待重新登录'):
                self.state = 'waiting_login'
                event = {'message':'登录已失效，请在学校登录窗口完成验证；查询与预约已暂停','type':'warning'}
            elif value == '已准备就绪':
                self.state = 'ready'
                if not self._ready_announced:
                    self._ready_announced = True
                    event = {'message': '抢场任务已准备就绪', 'type': 'positive'}
            elif '立即尝试预约' in value:
                self.state = 'booking'
            elif '监测所选时段' in value or value.startswith('继续监测'):
                self.state = 'monitoring'
        self._emit(event)

    def _result(self, result):
        self.result = deepcopy(result)
        if self.state != 'stopping' and result.get('waiting_login'):
            self.state = 'waiting_login'
        elif self.state != 'stopping' and result.get('monitoring'):
            self.state = 'monitoring'
        elif self.state != 'stopping' and self.task and self.task.done():
            self.state = 'stopped'
        decision = result.get('cancel_decision_required') or {}
        key = decision.get('order_id') or decision.get('time_slot')
        if key and key not in self._seen_cancellations and self.engine and not self.engine.stop_event.is_set():
            self._seen_cancellations.add(key)
            self.pending_decisions[key] = {**decision, 'deadline': (
                datetime.now(CHINA_TZ) + timedelta(seconds=15)).isoformat()}
            self._decision_tasks[key] = asyncio.create_task(self._expire_decision(key, 15),
                                                          context=contextvars.Context())
        self._emit()

    async def _expire_decision(self, key, seconds):
        if seconds:
            await asyncio.sleep(seconds)
        if key in self.pending_decisions:
            self.resolve_decision(key, False, timed_out=True)

    def resolve_decision(self, key, answer, timed_out=False):
        decision = self.pending_decisions.pop(key, None)
        if not decision:
            return False
        timer = self._decision_tasks.pop(key, None)
        if timer and timer is not asyncio.current_task():
            timer.cancel()
        answer = bool(answer and self.engine and not self.engine.stop_event.is_set())
        if self.engine:
            self.engine.set_rebook_after_cancel(decision['time_slot'], answer)
        suffix = '（15秒未选择，已默认选择“否”）' if timed_out else ''
        self._emit({'message': f"已{'继续监测' if answer else '停止抢'} {decision['time_slot']}{suffix}",
                    'type': 'info'})
        return True

    async def start(self, settings, engine_factory):
        if self.busy:
            return False
        async with self._start_lock:
            if self.task and not self.task.done():
                return False
            if self.engine:
                await self.engine.shutdown()
            for key in list(self.pending_decisions):
                self.resolve_decision(key, False)
            self.settings = settings
            self.result = None
            self.logs.clear()
            self.state, self.status = 'starting', '正在启动抢场任务'
            self._ready_announced = False
            try:
                self.engine = engine_factory(settings, self._log, self._status, self._result, self._login)
            except Exception:
                # 构造失败尚未创建后台任务，不能把界面永久留在“正在启动”。
                self.state, self.status = 'stopped', '抢场任务启动失败，请查看主机诊断'
                self._emit({'message': self.status, 'type': 'warning'})
                raise
            self.engine.retain_order_monitoring = True
            # 不继承 NiceGUI 页面的槽位上下文，刷新/关闭页签不会取消此任务。
            self.task = asyncio.create_task(self._run(), name='szu-booking', context=contextvars.Context())
            self._emit({'message': '正在启动抢场任务', 'type': 'info'})
            return True

    async def _run(self):
        try:
            outcome = await self.engine.run()
            self._result(outcome)
            if outcome.get('quota_reached') or outcome.get('submission_uncertain') or (not outcome.get('records') and outcome.get('message') and not self.engine.stop_event.is_set()):
                self._emit({'message': outcome.get('message', '请查看预约结果'), 'type': 'warning'})
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._result({'monitoring': False, 'message': str(exc), 'missing': list(self.settings.time_slots), 'records': []})
        finally:
            self.state = 'stopped'
            self._emit({'message': '监测已停止', 'type': 'info'})

    def stop(self):
        if not self.busy:
            return False
        self.state, self.status = 'stopping', '正在停止监测'
        self.engine.stop()
        for key in list(self.pending_decisions):
            self.resolve_decision(key, False)
        self._emit()
        if self.task and self.task.done():
            asyncio.create_task(self._finish_stop(), context=contextvars.Context())
        return True

    async def _finish_stop(self):
        recovery = getattr(self.engine,'_session_task',None)
        if recovery and not recovery.done():
            await asyncio.gather(recovery,return_exceptions=True)
        tasks = list(getattr(self.engine, '_rebook_tasks', {}).values())
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if getattr(self.engine, '_active_result', None) is not None:
            self.engine._publish_payment_progress(self.engine._active_result, self.engine._records_by_slot,
                                                 self.engine._active_attempts)
        self.state = 'stopped'
        self._emit({'message': '监测已停止', 'type': 'info'})

    async def shutdown(self):
        if self.engine:
            self.engine.stop()
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        for timer in self._decision_tasks.values():
            timer.cancel()
        if self._decision_tasks:
            await asyncio.gather(*self._decision_tasks.values(), return_exceptions=True)
        self._decision_tasks.clear()
        self.pending_decisions.clear()
        if self.engine and hasattr(self.engine, 'shutdown'):
            await self.engine.shutdown()


task_service = TaskService()
