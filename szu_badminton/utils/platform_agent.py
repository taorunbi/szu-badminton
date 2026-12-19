"""可选的 Supabase 出站执行器；不会创建第二套预约引擎。

只有显式绑定并领取的远控任务受租约约束，本机独立任务不依赖平台。
写入结果未知时先读取核验，不能盲目重领或重新启动。
"""
import asyncio
from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4

from utils.platform_client import (PlatformError, PlatformIndeterminate,
                                   _ORDER_FIELDS, _RESULT_FIELDS, _snapshot)


def timestamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('平台时间缺少时区')
    return parsed


def public_snapshot(snapshot):
    """双重白名单：绝不序列化引擎、账号、Cookie或学校上下文。"""
    from ui.presentation import format_user_log, result_heading
    result = snapshot.get('result') or {}
    public = {k: deepcopy(v) for k, v in result.items() if k in _RESULT_FIELDS}
    stopped=snapshot.get('state') in ('stopped','stopping')
    if stopped and public:
        public['monitoring']=False
    for name in ('records', 'participation_records'):
        if name in public:
            public[name] = [{k: v for k, v in item.items() if k in _ORDER_FIELDS}
                            for item in public[name]]
    logs = [text[:1000] for line in snapshot.get('logs', [])[-30:]
            if (text := format_user_log(line))]
    status=result_heading(public) if stopped and public.get('records') else snapshot.get('status', '')
    value = {'status': str(status)[:600],
             'login_status': str(snapshot.get('login_status', ''))[:600],
             'logs': logs, 'result': public}
    _snapshot(value)  # 本地验证与数据库结构一致；有异常即拒绝发送。
    return value


class PlatformAgent:
    INTERVAL = 10  # 仅控制面心跳；不影响学校亚秒级监测。
    WATCHDOG_INTERVAL = 1

    def __init__(self, client, controller, *, device_id=None, label='Windows', now=None):
        self.client, self.controller = client, controller
        self.device_id, self.label = device_id or str(uuid4()), label[:60]
        self.now = now or (lambda: datetime.now(timezone.utc))
        self.bound = False
        self.status = '未绑定平台；本机可独立运行'
        self.active_id = None
        self._pending_claim = None
        self._claim_attempts = 0
        self._rejected_claims = set()
        self._active = None
        self._runtime = None
        self._stop_sent = False
        self._lock = asyncio.Lock()
        self._loop_task = None
        self._watchdog_task = None
        self._order_follow = None
        self._start_failed = None
        self._preferences=None
        if hasattr(controller,'preferences'):
            from utils.platform_preferences import PlatformPreferences
            self._preferences=PlatformPreferences(client,controller)

    async def bind(self):
        async with self._lock:
            if self.bound:
                return
            await self.client.rpc('platform_join', {})
            await self.client.rpc('platform_register_device', {'p_device': self.device_id, 'p_label': self.label})
            self.bound = True
            self.status = '已绑定，等待远程任务'

    def _stop_owned(self):
        if self.active_id and not self._stop_sent and self._runtime == self._runtime_key():
            self._stop_sent = True
            if not self.controller.tasks.stop():
                engine=getattr(self.controller.tasks,'engine',None)
                if engine:engine.stop()  # 抢齐后busy=False，也必须禁止取消后的隐式重抢。

    def _runtime_key(self):
        tasks = self.controller.tasks
        return (getattr(tasks, 'task', None), getattr(tasks, 'engine', None))

    def _ours(self, row):
        return (row.get('device_id') == self.device_id and row.get('owner_id') == self.client.owner_id
                and row.get('mode') == 'windows')

    def _valid_lease(self, row):
        return (timestamp(row['deadline']) > self.now()
                and timestamp(row['lease_until']) > self.now() and bool(row.get('lease_token')))

    async def tick(self):
        if not self.bound or self._lock.locked():
            return
        async with self._lock:
            # 请求超时前也执行独立看门狗；旧租约不能通过重连延长。
            if self._active and not self._valid_lease(self._active):
                self._stop_owned()
            try:
                await self.client.rpc('platform_register_device', {'p_device': self.device_id, 'p_label': self.label})
                if self._preferences:await self._preferences.tick()
                params = {'device_id': 'eq.'+self.device_id, 'order': 'created_at.desc', 'limit': '20'}
                rows = await self.client.get_rows('platform_tasks', params)
                await self._sync_orders()
                if self.active_id:
                    # 查询单个ID，避免任务历史过多挤掉正在执行的任务。
                    rows = await self.client.get_rows('platform_tasks', {'id':'eq.'+self.active_id, 'limit':'1'})
                    row = next((r for r in rows if self._ours(r) and r.get('id') == self.active_id), None)
                    if row is None:
                        self._stop_owned(); self.bound = False
                        self.status = '设备授权已失效；远控监测已停止'
                        return
                    await self._sync_active(row)
                    return
                if self.controller.tasks.busy:
                    self.status = '本机已有任务，暂不领取远程任务'
                    return
                if self._pending_claim:
                    rows=await self.client.get_rows('platform_tasks',{'id':'eq.'+self._pending_claim,'limit':'1'})
                    row = next((r for r in rows if self._ours(r) and r.get('id') == self._pending_claim), None)
                    if row and row.get('state') == 'claimed' and self._valid_lease(row):
                        await self._launch(row)
                    elif not row or row.get('state') in ('stopped','completed','failed','needs_review') or timestamp(row['deadline'])<=self.now():
                        self._pending_claim=None
                        self.status='原指令已结束或待核验，未重复执行'
                    elif row.get('state')=='queued' and self._claim_attempts<3:
                        await self._claim(row)
                    else:
                        self.status = '领取结果待核验；未启动预约'
                    return
                for row in reversed(rows):
                    if self._ours(row) and row.get('state') == 'queued' and row.get('id') not in self._rejected_claims and timestamp(row['deadline']) > self.now():
                        self._pending_claim = row['id']
                        self._claim_attempts=0
                        await self._claim(row)
                        return
                self.status = '已连接，等待远程任务'
            except PlatformIndeterminate:
                self.status = '平台连接结果待核验；不会重复启动任务'
            except PlatformError as exc:
                if exc.status in (401, 403) or not self.client.access_token or str(exc) in (
                        '登录会话已撤销或失效，请重新登录','设备归属不符或已撤销','设备会话不符或授权已撤销'):
                    self._stop_owned(); self.bound = False
                    self.status = '平台登录或设备授权失效，请重新登录'
                else:
                    self.status = '平台连接暂不可用；正在恢复'
            except (ValueError, KeyError, TypeError):
                self._stop_owned()
                self.status = '平台任务数据待核验；未继续执行'

    async def _claim(self,row):
        self._claim_attempts+=1
        try:
            claimed=await self.client.rpc('platform_claim_windows', {'p_task':row['id'],'p_device':self.device_id})
        except PlatformIndeterminate:
            # 只有结果未知才允许下轮读回claimed后恢复；明确拒绝不能接管旧任务。
            self._pending_claim=row['id']
            raise
        except PlatformError:
            self._pending_claim=None
            self._rejected_claims.add(row['id'])
            raise
        if claimed and self._ours(claimed) and claimed.get('state')=='claimed' and self._valid_lease(claimed):
            await self._launch(claimed)

    async def _launch(self, row):
        # 领取发生等待时，本机任务可能已启动，最终适配器仍须原子拒绝重复启动。
        self._active = deepcopy(row)
        self.active_id = row['id']
        self._pending_claim = None
        self._stop_sent = False
        self._runtime = None
        self._start_failed = None
        before_runtime=self._runtime_key()
        try:
            outcome = await self.controller.start_platform(row)
        except Exception:
            # 启动器异常不能让agent悄悄退出，也不能把原本机任务认领为远控。
            if self._runtime_key()!=before_runtime:
                self._runtime=self._runtime_key()
                self._stop_owned()
            outcome={'ok':False,'message':'远程任务启动失败，请在主机查看诊断'}
        if not outcome.get('ok'):
            self._start_failed=outcome.get('message','本机任务未启动')[:600]
            await self._publish_start_failure(row)
            return
        self._runtime = self._runtime_key()
        self.status = '远程任务正在启动'
        await self._sync_active(row)

    async def _publish_start_failure(self,row):
        updated=await self.client.rpc('platform_update_task', {'p_task':row['id'], 'p_lease':row['lease_token'],
            'p_state':'failed', 'p_snapshot':{'status':self._start_failed}})
        if updated and self._ours(updated) and updated['state'] in ('failed','needs_review'):
            self.active_id=None;self._active=None
        self.status='远程任务未启动；请查看本机状态'

    async def _sync_active(self, row):
        self._active = deepcopy(row)
        if row['state'] in ('stopped','completed','failed','needs_review'):
            self._stop_owned()
            if not self.controller.tasks.busy:
                self._finish(row)
            self.status = '监测已停止，订单状态独立同步'
            return
        if row['state'] not in ('claimed','running','waiting_login','stop_requested'):
            self._stop_owned()
            self.status = '远控租约或任务已结束；已停止后续预约，已有订单保留'
            return
        if timestamp(row['lease_until'])<=self.now():
            self._stop_owned()
            await self.client.rpc('platform_reconcile',{})
            self.status='远控租约已到，等待学校订单核验；不会重派任务'
            return
        if self._start_failed:
            await self._publish_start_failure(row)
            return
        if row['state'] == 'stop_requested' or timestamp(row['deadline'])<=self.now():
            self._stop_owned()
        if self._runtime != self._runtime_key():
            self.status = '执行上下文已变化，等待核验'
            return
        tasks = self.controller.tasks
        snap = tasks.snapshot()
        # 原期限内保留取消后重抢机会；只同步订单时前端以snapshot.monitoring区分。
        order_sync=(snap.get('result') or {}).get('payment_monitoring')
        if tasks.busy or (order_sync and not self._stop_sent):
            state = 'waiting_login' if tasks.state == 'waiting_login' else 'running'
        else:
            result = snap.get('result') or {}
            state = 'completed' if not self._stop_sent and result.get('ok') and not result.get('missing') else 'stopped'
        updated = await self.client.rpc('platform_update_task', {'p_task':row['id'], 'p_lease':row['lease_token'],
                                          'p_state':state, 'p_snapshot':public_snapshot(snap)})
        if updated and self._ours(updated):
            self._active = deepcopy(updated)
            if updated['state'] in ('stop_requested','needs_review'):
                self._stop_owned()
            if updated['state'] in ('stopped','completed','failed'):
                self._finish(updated)
        self.status = '正在同步远程任务' if self.active_id else '任务已结束，已有订单保留'

    def _finish(self,row):
        if self._runtime == self._runtime_key():
            self._order_follow=(deepcopy(row), self._runtime)
        self.active_id=None
        self._active=None

    async def _sync_orders(self):
        if not self._order_follow:return
        row,runtime=self._order_follow
        if runtime!=self._runtime_key():
            self._order_follow=None
            return
        snapshot=self.controller.tasks.snapshot()
        result=snapshot.get('result') or {}
        if result.get('monitoring') or self.controller.tasks.busy:return
        if not result.get('records'):
            self._order_follow=None
            return
        # 独立的增量RPC只更新快照，不延长租约/期限，也不能重新激活任务。
        await self.client.rpc('platform_update_order_snapshot', {'p_task':row['id'],
            'p_lease':row['lease_token'],'p_snapshot':public_snapshot(snapshot)})

    async def _run(self):
        while self.bound:
            await self.tick()
            await asyncio.sleep(self.INTERVAL)

    async def _watchdog(self):
        # 与HTTP协程完全独立，慢响应也不能放任过期租约继续提交。
        while self.bound:
            if self._active and not self._valid_lease(self._active):self._stop_owned()
            await asyncio.sleep(self.WATCHDOG_INTERVAL)

    def start(self):
        if self.bound and (self._loop_task is None or self._loop_task.done()):
            self._loop_task = asyncio.create_task(self._run(), name='szu-platform-agent')
            self._watchdog_task = asyncio.create_task(self._watchdog(), name='szu-platform-lease-watchdog')

    async def close(self):
        self._stop_owned()
        self.bound = False
        tasks=[t for t in (self._loop_task,self._watchdog_task) if t]
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks, return_exceptions=True)
        self._loop_task = self._watchdog_task = None
