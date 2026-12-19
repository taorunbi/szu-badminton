"""出站执行器合同测试；不访问 Supabase 或学校，不创建真实订单。"""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

from utils.platform_client import PlatformError, PlatformIndeterminate


def run(coro):
    return asyncio.run(coro)


def fixture():
    from utils.platform_agent import PlatformAgent
    now = datetime(2026, 11, 11, 4, tzinfo=timezone.utc)
    device, owner, task_id, lease = [str(uuid4()) for _ in range(4)]
    row = dict(id=task_id, device_id=device, owner_id=owner, mode='windows', state='queued',
               target_date='2026-11-12', settings={}, deadline=(now+timedelta(minutes=15)).isoformat(),
               created_at=now.isoformat(), lease_token=lease, lease_until=(now+timedelta(seconds=30)).isoformat())

    class Client:
        owner_id = owner
        access_token = 'not-a-real-token'
        def __init__(self): self.calls=[]; self.rows=[row]; self.claim_unknown=False; self.offline=False
        async def rpc(self, name, payload):
            if self.offline: raise PlatformIndeterminate('offline')
            self.calls.append((name, deepcopy(payload)))
            if name == 'platform_claim_windows':
                row['state']='claimed'
                if self.claim_unknown: raise PlatformIndeterminate('claim unknown')
                return deepcopy(row)
            if name == 'platform_update_task':
                row['state']=payload['p_state']
                return deepcopy(row)
            if name == 'platform_reconcile':
                if datetime.fromisoformat(row['lease_until'])<=agent.now():row['state']='needs_review'
                elif datetime.fromisoformat(row['deadline'])<=agent.now():row['state']='stop_requested'
            return {'id':device}
        async def get_rows(self, table, params=None):
            if self.offline: raise PlatformIndeterminate('offline')
            return deepcopy(self.rows)

    class Tasks:
        busy=False
        state='stopped'
        result=None
        def __init__(self): self.stop_calls=0
        def stop(self): self.stop_calls+=1; self.busy=False; self.state='stopped'
        def snapshot(self):
            return dict(status='监测中', login_status='已登录', result=self.result, logs=['关键事件'],
                        engine=object(), settings=SimpleNamespace(password='private'), state=self.state)

    class Controller:
        def __init__(self): self.tasks=Tasks(); self.starts=[]
        async def start_platform(self, value):
            self.starts.append(deepcopy(value)); self.tasks.busy=True; self.tasks.state='monitoring'
            return {'ok':True}

    client, controller = Client(), Controller()
    agent=PlatformAgent(client, controller, device_id=device, label='Test PC', now=lambda:now)
    return agent,client,controller,row,lambda value:setattr(agent,'now',lambda:value)


def test_unbound_does_not_contact_platform():
    async def scenario():
        a,c,ctrl,row,_=fixture()
        await a.tick()
        assert c.calls==[] and ctrl.starts==[]
    run(scenario())


def test_binding_and_repeated_ticks_start_only_once_with_original_deadline():
    async def scenario():
        a,c,ctrl,row,_=fixture()
        await a.bind()
        await a.tick(); await a.tick()
        assert len(ctrl.starts)==1
        assert ctrl.starts[0]['deadline']==row['deadline']
        assert a.active_id==row['id']
        assert [name for name,_ in c.calls].count('platform_claim_windows')==1
    run(scenario())


def test_busy_independent_task_is_never_claimed_or_stopped():
    async def scenario():
        a,c,ctrl,row,set_time=fixture(); ctrl.tasks.busy=True
        await a.bind(); await a.tick()
        c.offline=True; set_time(a.now()+timedelta(hours=1)); await a.tick()
        assert ctrl.starts==[] and ctrl.tasks.stop_calls==0
        assert not any(name=='platform_claim_windows' for name,_ in c.calls)
    run(scenario())


def test_other_device_or_owner_cannot_start():
    async def scenario():
        for field in ('owner_id','device_id','mode'):
            a,c,ctrl,row,_=fixture(); row[field]='other'
            await a.bind(); await a.tick()
            assert ctrl.starts==[]
    run(scenario())


def test_unknown_claim_waits_for_read_before_start_and_no_reclaim():
    async def scenario():
        a,c,ctrl,row,_=fixture(); c.claim_unknown=True
        await a.bind(); await a.tick()
        assert ctrl.starts==[]
        await a.tick()
        assert len(ctrl.starts)==1
        assert [name for name,_ in c.calls].count('platform_claim_windows')==1
    run(scenario())


def test_expired_queued_command_never_starts():
    async def scenario():
        a,c,ctrl,row,set_time=fixture()
        await a.bind(); set_time(a.now()+timedelta(hours=1)); await a.tick()
        assert ctrl.starts==[]
    run(scenario())


def test_offline_remote_lease_stops_only_owned_task():
    async def scenario():
        a,c,ctrl,row,set_time=fixture()
        await a.bind(); await a.tick(); c.offline=True
        set_time(a.now()+timedelta(seconds=31)); await a.tick(); await a.tick()
        assert ctrl.tasks.stop_calls==1
        assert '连接' in a.status or '租约' in a.status
    run(scenario())


def test_stop_requested_stops_owned_engine_without_deleting_orders():
    async def scenario():
        a,c,ctrl,row,_=fixture()
        await a.bind(); await a.tick()
        ctrl.tasks.result={'records':[{'order_id':'sample','status':'未支付','time_slot':'19:00-20:00'}]}
        row['state']='stop_requested'; await a.tick()
        assert ctrl.tasks.stop_calls==1
        assert ctrl.tasks.result['records'][0]['order_id']=='sample'
    run(scenario())


def test_logout_or_revoke_never_leaves_remote_engine_running():
    async def scenario():
        a,c,ctrl,row,_=fixture()
        await a.bind(); await a.tick(); c.rows=[]; await a.tick()
        assert ctrl.tasks.stop_calls==1
        assert not a.bound
    run(scenario())


def test_public_snapshot_omits_unknown_and_sensitive_fields():
    from utils.platform_agent import public_snapshot
    value=public_snapshot(dict(status='运行中',login_status='已登录',logs=['event'],settings={'password':'private'},
        result={'records':[{'order_id':'demo','time_slot':'19:00-20:00','status':'未支付','owner_id':'secret'}],
                'credentials':{'pwd':'secret'},'message':'正常状态'}))
    assert value==dict(status='运行中',login_status='已登录',logs=[],result={'records':[
        {'order_id':'demo','time_slot':'19:00-20:00','status':'未支付'}],'message':'正常状态'})


def test_watchdog_is_independent_of_blocked_platform_io():
    async def scenario():
        a,c,ctrl,row,set_time=fixture()
        await a.bind();await a.tick()
        waiting=asyncio.Event()
        async def blocked(*args,**kwargs):
            waiting.set();await asyncio.Event().wait()
        c.rpc=blocked
        a.WATCHDOG_INTERVAL=0.005
        a.start()
        try:
            await asyncio.wait_for(waiting.wait(),1)
            set_time(a.now()+timedelta(seconds=31))
            await asyncio.sleep(0.03)
            assert ctrl.tasks.stop_calls==1
        finally:await a.close()
    run(scenario())


def test_order_updates_continue_after_confirmed_stop_without_restarting():
    async def scenario():
        a,c,ctrl,row,_=fixture()
        await a.bind();await a.tick()
        ctrl.tasks.result={'records':[{'order_id':'sample','status':'未支付','time_slot':'19:00-20:00'}],
                           'payment_monitoring':True,'monitoring':False}
        row['state']='stop_requested';await a.tick()
        ctrl.tasks.result['records'][0]['status']='已支付'
        await a.tick()
        posts=[p for name,p in c.calls if name=='platform_update_order_snapshot']
        assert posts[-1]['p_snapshot']['result']['records'][0]['status']=='已支付'
        assert len(ctrl.starts)==1 and row['state']=='stopped'
    run(scenario())


def test_lost_terminal_reply_is_reconciled_without_sticking_or_resubmitting():
    async def scenario():
        a,c,ctrl,row,_=fixture()
        await a.bind();await a.tick()
        original=c.rpc
        async def lost(name,payload):
            result=await original(name,payload)
            if name=='platform_update_task' and payload['p_state']=='stopped':raise PlatformIndeterminate('lost')
            return result
        c.rpc=lost;ctrl.tasks.busy=False;await a.tick();await a.tick()
        assert a.active_id is None
        assert len(ctrl.starts)==1
    run(scenario())


def test_unknown_claim_not_committed_is_retried_only_after_readback_and_bounded():
    async def scenario():
        a,c,ctrl,row,_=fixture();original=c.rpc;claims=[]
        async def not_committed(name,payload):
            if name=='platform_claim_windows':
                claims.append(payload);raise PlatformIndeterminate('not committed')
            return await original(name,payload)
        c.rpc=not_committed
        await a.bind()
        for _ in range(8):await a.tick()
        assert len(claims)==3 and ctrl.starts==[]
    run(scenario())


def test_expired_pending_claim_does_not_block_new_valid_command():
    async def scenario():
        a,c,ctrl,row,set_time=fixture();original=c.rpc
        async def not_committed(name,payload):
            if name=='platform_claim_windows':raise PlatformIndeterminate('not committed')
            return await original(name,payload)
        c.rpc=not_committed;await a.bind();await a.tick()
        set_time(a.now()+timedelta(minutes=16))
        await a.tick()
        assert a._pending_claim is None
        row.update(id=str(uuid4()),deadline=(a.now()+timedelta(minutes=15)).isoformat(),
                   lease_until=(a.now()+timedelta(seconds=30)).isoformat())
        c.rpc=original
        await a.tick()
        assert len(ctrl.starts)==1
    run(scenario())


def test_definitely_rejected_claim_cannot_adopt_someone_elses_claim():
    async def scenario():
        a,c,ctrl,row,_=fixture();original=c.rpc
        async def rejected(name,payload):
            if name=='platform_claim_windows':
                row['state']='claimed'
                raise PlatformError('任务不可重复领取',status=400,code='P0001')
            return await original(name,payload)
        c.rpc=rejected;await a.bind();await a.tick();await a.tick()
        assert ctrl.starts==[] and a._pending_claim is None
    run(scenario())


def test_known_device_revocation_rpc_400_stops_immediately():
    async def scenario():
        a,c,ctrl,row,_=fixture()
        await a.bind();await a.tick()
        async def revoked(name,payload):raise PlatformError('登录会话已撤销或失效，请重新登录',status=400,code='P0001')
        c.rpc=revoked;await a.tick()
        assert ctrl.tasks.stop_calls==1 and not a.bound
    run(scenario())


def test_expired_remote_task_is_reconciled_not_left_running_forever():
    async def scenario():
        a,c,ctrl,row,set_time=fixture()
        await a.bind();await a.tick()
        set_time(a.now()+timedelta(hours=1))
        await a.tick();await a.tick()
        assert ctrl.tasks.stop_calls==1
        assert row['state']=='needs_review' and a.active_id is None
        assert any(name=='platform_reconcile' for name,_ in c.calls)
    run(scenario())


def test_engine_start_exception_reports_failure_and_does_not_relaunch():
    async def scenario():
        a,c,ctrl,row,_=fixture()
        async def broken(value):raise OSError('offline fixture failure, must not kill agent')
        ctrl.start_platform=broken
        await a.bind();await a.tick();await a.tick()
        assert row['state']=='failed' and a.active_id is None
        assert a.bound
        assert [name for name,_ in c.calls].count('platform_claim_windows')==1
    run(scenario())
