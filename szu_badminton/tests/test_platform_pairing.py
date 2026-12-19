"""平台配对生命周期；仅用内存替身，不读写真实云端。"""
import asyncio
from types import SimpleNamespace
from uuid import uuid4


def test_pairing_generation_waits_for_real_server_completion_and_expires_locally():
    from utils.platform_pairing import PlatformPairing
    async def scenario():
        clock=[1000.0]
        state={'server_time':1000,'expires':1300,'available':True,'completed_generation':None}
        class Client:
            async def rpc(self,name,payload):
                if name=='platform_issue_pairing':state['generation']=payload['p_generation']
                return dict(state)
        client=Client();agent=SimpleNamespace(device_id=str(uuid4()),bound=True)
        binding=SimpleNamespace(client=client,agent=agent,connected=True)
        pairing=PlatformPairing(binding,now=lambda:clock[0])
        await pairing.generate()
        assert len(pairing.code)==6 and pairing.code.isascii() and pairing.remaining==300
        assert not pairing.completed
        clock[0]=1001;assert pairing.remaining==299
        state['available']=False
        await pairing.refresh()
        assert not pairing.completed  # 码消失/过期不等于手机配对成功。
        state['completed_generation']=state['generation']
        await pairing.refresh()
        assert pairing.completed
        clock[0]=1301
        assert pairing.remaining==0
    asyncio.run(scenario())


def test_pairing_unknown_issue_reconciles_generation_without_reissuing_or_showing_new_code():
    from utils.platform_pairing import PlatformPairing
    from utils.platform_client import PlatformIndeterminate
    async def scenario():
        calls=[];state={}
        class Client:
            async def rpc(self,name,payload):
                calls.append(name)
                if name=='platform_issue_pairing':
                    state.update(generation=payload['p_generation'],server_time=1000,expires=1300,available=True)
                    raise PlatformIndeterminate('unknown')
                return dict(state)
        binding=SimpleNamespace(client=Client(),agent=SimpleNamespace(device_id=str(uuid4())),connected=True)
        pairing=PlatformPairing(binding,now=lambda:1000)
        await pairing.generate()
        assert pairing.code and calls==['platform_issue_pairing','platform_pairing_state']
        assert not pairing.completed
    asyncio.run(scenario())


def test_pairing_logout_clears_code_and_never_reuses_other_device_generation():
    from utils.platform_pairing import PlatformPairing
    async def scenario():
        class Client:
            async def rpc(self,name,payload):
                return {'generation':payload.get('p_generation'),'server_time':1000,'expires':1300,'available':True}
        binding=SimpleNamespace(client=Client(),agent=SimpleNamespace(device_id=str(uuid4())),connected=True)
        pairing=PlatformPairing(binding,now=lambda:1000)
        await pairing.generate()
        binding.agent.device_id=str(uuid4())
        await pairing.refresh()
        assert pairing.code=='' and not pairing.completed
        binding.connected=False
        await pairing.refresh()
        assert pairing.code==''
    asyncio.run(scenario())


def test_closing_pairing_view_does_not_cancel_shared_auth_request():
    from utils.platform_pairing import PlatformPairing
    assert callable(getattr(PlatformPairing,'refresh_from_view',None))
    async def scenario():
        entered=asyncio.Event();finish=asyncio.Event();cancelled=[]
        class Client:
            async def rpc(self,name,payload):
                entered.set()
                try:await finish.wait()
                except asyncio.CancelledError:cancelled.append(True);raise
                return {'generation':'offline-generation','server_time':1000,'expires':1300,
                        'completed_generation':'offline-generation'}
        binding=SimpleNamespace(client=Client(),agent=SimpleNamespace(device_id='offline-device'),connected=True)
        pairing=PlatformPairing(binding,now=lambda:1000)
        pairing.device='offline-device';pairing.generation='offline-generation'
        view=asyncio.create_task(pairing.refresh_from_view())
        await entered.wait();view.cancel()
        try:await view
        except asyncio.CancelledError:pass
        assert not cancelled and pairing._lock.locked()
        finish.set()
        for _ in range(20):
            await asyncio.sleep(0)
            if pairing.completed:break
        assert pairing.completed and not pairing._lock.locked()
    asyncio.run(scenario())
