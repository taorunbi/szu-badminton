"""Windows平台配对；验证码只在本次内存中，过期不冒充配对成功。"""
import asyncio
import math
import secrets
import time
from uuid import uuid4

from utils.platform_client import PlatformIndeterminate


class PairingReturnGate:
    """只消费本页正在等待的真实配对，不重放历史成功跳转。"""
    def __init__(self, pairing):
        self.generation=pairing.generation if not pairing.completed else ''
        self.delivered=False

    def arm(self,pairing):
        self.generation=pairing.generation
        self.delivered=False

    def consume(self,pairing):
        if self.generation and self.generation==pairing.generation and pairing.completed and not self.delivered:
            self.delivered=True
            return True
        return False


class PlatformPairing:
    def __init__(self, binding, *, now=time.time):
        self.binding, self.now = binding, now
        self.code = ''
        self.generation = ''
        self.device = None
        self.deadline = 0
        self.completed = False
        self.controls = []
        self.message = '生成配对码后，在本人 APK 中输入'
        self._lock = asyncio.Lock()
        self._view_reads = set()

    @property
    def remaining(self):
        return max(0, math.ceil(self.deadline-self.now()))

    def clear(self):
        self.code = self.generation = ''
        self.device = None
        self.deadline = 0
        self.completed = False
        self.controls = []

    def _apply(self, value):
        if not isinstance(value, dict) or value.get('generation') != self.generation:
            return False
        # 将服务器剩余时间映射到本地时钟；UI每秒本地计算，不每秒请求云端。
        server, expires = value.get('server_time'), value.get('expires')
        if isinstance(server, (float, int)) and isinstance(expires, (float, int)):
            self.deadline = self.now()+max(0, expires-server)
        self.completed = value.get('completed_generation') == self.generation
        self.message = ('设备配对成功' if self.completed else
                        value.get('message') or '请在本人 APK 输入配对码')
        return True

    async def generate(self):
        if not self.binding.connected:
            raise ValueError('请先登录平台并绑定这台电脑')
        if self._lock.locked():
            raise ValueError('正在生成配对码，请稍候')
        async with self._lock:
            self.clear()
            self.device = self.binding.agent.device_id
            self.generation = str(uuid4())
            code = f'{secrets.randbelow(1_000_000):06d}'
            try:
                value = await self.binding.client.rpc('platform_issue_pairing', {
                    'p_device': self.device, 'p_code': code, 'p_generation': self.generation})
            except PlatformIndeterminate:
                # 不再次写入；先按generation确认原请求是否已生效。
                value = await self.binding.client.rpc('platform_pairing_state', {'p_device': self.device})
            if not self._apply(value) or self.remaining <= 0:
                self.clear()
                raise ValueError('配对码生成结果尚未确认，请检查平台连接后重试')
            self.code = code

    async def refresh(self):
        if not self.binding.connected or self.device != self.binding.agent.device_id:
            self.clear()
            return
        if self._lock.locked() or not self.generation:
            return
        async with self._lock:
            value = await self.binding.client.rpc('platform_pairing_state', {'p_device': self.device})
            self._apply(value)

    async def refresh_from_view(self):
        # 网页计时器可被NiceGUI取消；共享Auth刷新必须由主机服务完成。
        task=asyncio.create_task(self.refresh(),name='szu-pairing-service-read')
        self._view_reads.add(task)
        def retired(done):
            self._view_reads.discard(done)
            if not done.cancelled():done.exception()  # 页面已关闭时也取回异常，避免后台告警。
        task.add_done_callback(retired)
        return await asyncio.shield(task)

    async def revoke_code(self):
        if not self.device or not self.generation:
            return
        await self.binding.client.rpc('platform_revoke_pairing_code', {
            'p_device': self.device, 'p_generation': self.generation})
        self.clear()

    async def list_controls(self):
        if not self.binding.connected:
            self.controls = []
            return []
        value = await self.binding.client.rpc('platform_list_controls', {
            'p_device': self.binding.agent.device_id})
        self.controls = value if isinstance(value, list) else []
        return self.controls

    async def revoke_control(self, control_id):
        await self.binding.client.rpc('platform_revoke_control', {'p_control': control_id})
        return await self.list_controls()
