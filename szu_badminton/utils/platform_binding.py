"""主机级可选平台绑定。未登录时不创建连接，也不阻止本机预约。"""
import asyncio
import json
import socket
from pathlib import Path

from utils.platform_agent import PlatformAgent
from utils.platform_client import PlatformClient, PlatformError

PLATFORM_URL='https://vbogvsztwtiddewsfplo.supabase.co'


def public_configuration():
    """发行者统一配置公共发布密钥；不是用户各自部署项目。"""
    path=Path(__file__).resolve().parents[1]/'config'/'platform_public.json'
    try:
        value=json.loads(path.read_text(encoding='utf-8'))
        if value.get('url')!=PLATFORM_URL:return ''
        return value.get('publishable_key','')
    except (OSError,ValueError,AttributeError):return ''


class PlatformBinding:
    def __init__(self,controller,*,publishable_key=None,client_factory=PlatformClient,agent_factory=PlatformAgent):
        self.controller=controller
        self.key=public_configuration() if publishable_key is None else publishable_key
        self._client_factory,self._agent_factory=client_factory,agent_factory
        self.client=self.agent=None
        self.email=''
        self._status='未绑定平台；本机可独立抢场'
        self._lock=asyncio.Lock()
        from utils.platform_pairing import PlatformPairing
        self.pairing=PlatformPairing(self)

    @property
    def connected(self):return bool(self.agent and self.agent.bound)

    @property
    def status(self):return self.agent.status if self.agent else self._status

    async def login(self,email,password):
        if not self.key:raise ValueError('平台公共配置尚未完成；本机独立抢场不受影响')
        if self._lock.locked():raise ValueError('平台登录正在进行，请勿重复操作')
        async with self._lock:
            if self.agent and self.agent.active_id:raise ValueError('请先停止远程任务，再更换平台账号')
            await self._close()
            self._status='正在登录并绑定本人电脑'
            client=self._client_factory(PLATFORM_URL,self.key)
            try:
                await client.sign_in(email,password)
                agent=self._agent_factory(client,self.controller,label=socket.gethostname()[:60])
                await agent.bind()
                self.client,self.agent,self.email=client,agent,email
                agent.start()
            except BaseException:
                self._status='平台登录或绑定未完成；本机可独立抢场'
                await client.aclose()
                raise

    async def register(self,email,password):
        if not self.key:raise ValueError('平台公共配置尚未完成')
        if self._lock.locked() or self.connected:raise ValueError('请先完成当前平台操作，已绑定时无需重复注册')
        async with self._lock:
            client=self._client_factory(PLATFORM_URL,self.key)
            try:
                result=await client.sign_up(email,password)
                self._status=result['message']
                return result
            finally:await client.aclose()

    async def disconnect(self):
        if self._lock.locked():raise ValueError('平台操作正在进行，请稍后重试')
        async with self._lock:
            agent=self.agent
            if agent:await agent.close()
            self.agent=None
            if self.client:
                try:
                    if agent:await self.client.rpc('platform_revoke_device',{'p_device':agent.device_id})
                    await self.client.sign_out()
                except PlatformError:
                    # 本地凭据仍清除，失联设备由服务器原租约隔离，不重新派单。
                    pass
            await self._close()
            self._status='已解除本次平台连接；本机独立模式可用'

    async def list_needs_review_tasks(self):
        if not self.connected or not self.client or not self.agent:
            return []
        rows = await self.client.get_rows('platform_tasks', {
            'device_id': 'eq.' + self.agent.device_id,
            'state': 'eq.needs_review',
            'order': 'created_at.desc',
            'limit': '10',
        })
        return [r for r in rows if r.get('owner_id') == self.client.owner_id and r.get('device_id') == self.agent.device_id]

    async def acknowledge_review(self, task_id):
        if not self.connected or not self.client:
            raise ValueError('请先登录并绑定这台电脑')
        return await self.client.rpc('platform_acknowledge_review', {'p_task': task_id})

    async def _close(self):
        self.pairing.clear()
        if self.agent:await self.agent.close()
        if self.client:await self.client.aclose()
        self.client=self.agent=None
        self.email=''

    async def close(self):
        # 主机退出才清理服务；网页刷新/断开不得调用。
        await self._close()
