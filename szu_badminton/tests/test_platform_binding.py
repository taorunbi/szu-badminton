import asyncio
from types import SimpleNamespace


def test_standalone_constructs_no_client_and_does_not_connect():
    from utils.platform_binding import PlatformBinding
    created=[]
    binding=PlatformBinding(None,publishable_key='',client_factory=lambda *a:created.append(a))
    assert created==[] and not binding.connected
    assert '独立' in binding.status


def test_missing_public_config_cannot_claim_platform_is_online():
    from utils.platform_binding import PlatformBinding
    async def scenario():
        binding=PlatformBinding(None,publishable_key='')
        try:await binding.login('offline@example.test','not-real')
        except ValueError as exc:assert '公共配置' in str(exc)
        else:raise AssertionError('must reject unconfigured platform')
        assert not binding.connected
    asyncio.run(scenario())


def test_binding_survives_page_lifecycle_and_disconnect_cleans_only_remote_runtime():
    from utils.platform_binding import PlatformBinding
    async def scenario():
        events=[]
        class Client:
            owner_id='offline-owner'
            access_token='opaque-not-real'
            async def sign_in(self,email,password):events.append('login')
            async def rpc(self,name,payload):events.append(name);return {}
            async def sign_out(self):events.append('logout')
            async def aclose(self):events.append('close')
        class Agent:
            def __init__(self,client,controller,**kw):self.bound=False;self.status='等待任务';self.active_id=None;self.device_id='offline-device'
            async def bind(self):self.bound=True;events.append('bind')
            def start(self):events.append('start')
            async def close(self):self.bound=False;events.append('agent-close')
        binding=PlatformBinding(SimpleNamespace(tasks=SimpleNamespace(busy=True)),publishable_key='public',
            client_factory=lambda *args:Client(),agent_factory=Agent)
        await binding.login('offline@example.test','not-real')
        assert binding.connected and binding.email=='offline@example.test'
        # 页面没有被赋予任何close钩子；只有主机明确解绑时才清理。
        assert events==['login','bind','start']
        await binding.disconnect()
        assert not binding.connected and binding.email==''
        assert events[-4:]==['agent-close','platform_revoke_device','logout','close']
    asyncio.run(scenario())
