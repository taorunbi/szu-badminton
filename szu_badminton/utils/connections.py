"""连接配置、固定名称发布及二维码；不负责预约任务生命周期。"""
import asyncio
import ipaddress
import io
import os
import re
import socket
import threading
import time
import json
import subprocess
from pathlib import Path
from dataclasses import dataclass
from urllib.parse import urlsplit
from utils.pairing import PairingManager


@dataclass(frozen=True)
class ConnectionConfig:
    lan: bool = False
    hostname: str = 'szu-badminton.local'
    mdns: bool = True
    digits: int = 6
    remote_mode: str = 'off'
    remote_url: str = ''
    users: tuple = ()

    @classmethod
    def from_env(cls, env=None):
        env = os.environ if env is None else env
        flag = lambda key,default='false':env.get(key,default).lower() in ('1','true','yes')
        name = env.get('SZU_DEVICE_NAME','szu-badminton').lower()
        name = name[:-6] if name.endswith('.local') else name
        if not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?',name):
            raise ValueError('SZU_DEVICE_NAME 应为简单英文/数字/短横线设备名，例如 szu-badminton')
        mode = env.get('SZU_REMOTE_MODE','off').lower()
        if mode not in ('off','tailscale','ngrok'):
            raise ValueError('仅支持 off / ngrok / tailscale；不允许无认证公开隧道')
        remote = env.get('SZU_REMOTE_URL','').strip().rstrip('/')
        user_key='SZU_NGROK_USERS' if mode=='ngrok' else 'SZU_TAILSCALE_USERS'
        users = tuple(u.strip().casefold() for u in env.get(user_key,'').split(',') if u.strip())
        if mode in ('tailscale','ngrok'):
            try:
                parsed = urlsplit(remote)
                valid = (parsed.scheme=='https' and parsed.hostname and
                         re.fullmatch(r'[a-z0-9-]+\.(?:ngrok-free\.(?:app|dev))' if mode=='ngrok' else r'[a-z0-9-]+\.[a-z0-9-]+\.ts\.net',parsed.hostname)
                         and parsed.port in (None,443) and not parsed.username and not parsed.password
                         and not parsed.path and not parsed.query and not parsed.fragment)
            except ValueError:
                valid = False
            if not valid or not users:
                raise ValueError('需要免费固定 HTTPS 开发域名和本人OAuth邮箱' if mode=='ngrok' else 'Tailscale 需要固定 HTTPS .ts.net 地址和 SZU_TAILSCALE_USERS 身份允许列表')
            if mode=='ngrok' and (len(users)!=1 or not re.fullmatch(r'[A-Za-z0-9._+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}',users[0])):
                raise ValueError('ngrok 仅允许填写一个本人Google账号邮箱，不支持通配或邮箱域名放行')
            remote = 'https://'+parsed.hostname  # 浏览器省略默认443端口；统一大小写与默认端口。
            if env.get('SZU_TLS_CERT') or env.get('SZU_TLS_KEY'):
                raise ValueError('安全代理已终止 HTTPS；本地后端请不配置 SZU_TLS_CERT/KEY')
        elif remote:
            raise ValueError('请启用 SZU_REMOTE_MODE=tailscale 后再配置远程地址')
        digits = int(env.get('SZU_PAIRING_DIGITS','6'))
        lan = flag('SZU_LAN_ACCESS')
        if mode=='ngrok' and lan: raise ValueError('ngrok公网模式要求后端仅监听127.0.0.1，请关闭LAN模式后启动；LAN可作独立备用模式')
        if digits not in (4,6) or (digits==4 and (mode!='tailscale' or lan)):
            raise ValueError('默认使用6位配对码；4位仅允许禁用局域网入口且启用 Tailscale 身份认证')
        return cls(lan,name+'.local',flag('SZU_MDNS','true'),digits,mode,remote,users)


def load_connection_config(path,env=None):
    env=dict(os.environ if env is None else env)
    path=Path(path)
    if path.is_file():
        values=json.loads(path.read_text(encoding='utf-8'))
        allowed=('SZU_REMOTE_MODE','SZU_REMOTE_URL','SZU_NGROK_USERS','SZU_TAILSCALE_USERS','SZU_LAN_ACCESS')
        # 向导设置覆盖模板默认off；明确的环境远程配置仍优先。
        if env.get('SZU_REMOTE_MODE','off')=='off':
            env.update({k:str(v) for k,v in values.items() if k in allowed})
    return ConnectionConfig.from_env(env)


def lan_ipv4():
    # 枚举接口，不访问外部网站、不发送探测包。过滤虚拟网卡由管理页提示用户选择。
    try:
        from ifaddr import get_adapters
        adapters=get_adapters()
        physical=[a for a in adapters if not re.search(r'vmware|virtual|vethernet|hyper-v|wsl|docker|tailscale',a.nice_name,re.I)]
        addresses = [ip.ip for a in physical for ip in a.ips if isinstance(ip.ip,str)]
    except ImportError:
        addresses = [r[4][0] for r in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET)]
    networks = [ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')]
    return sorted({v for v in addresses if any(ipaddress.ip_address(v) in n for n in networks)})


def qr_svg(url):
    import qrcode
    from qrcode.image.svg import SvgPathImage
    buffer = io.BytesIO()
    qrcode.make(url,image_factory=SvgPathImage,box_size=5,border=3).save(buffer)
    return buffer.getvalue().decode('utf-8')


def validate_backend_port(config,requested,actual):
    if config.remote_mode!='off' and requested!=actual:
        raise ValueError(f'远程访问需要固定后端端口 {requested}；该端口已被占用，请关闭冲突程序或同步修改 Serve 配置')


class ConnectionService:
    def __init__(self, config, port, *, path=None, addresses=None, tls=False):
        self.config, self.port, self.tls = config, port, tls
        self.hostname = config.hostname
        self.pairing = PairingManager(path,digits=config.digits)
        self._override_addresses = addresses
        self.ips = addresses if addresses is not None else []
        self.mdns_status = '尚未发布' if config.lan else '局域网访问未开启'
        self.mdns_ready = False
        self._zc = self._info = self._refresh_task = None
        self._mdns_lock = threading.RLock()
        self.proxy_secret = ''
        self.ngrok = None
        self.school_login = None
        self._transport = {}
        self.diagnostic = None
        self._diagnose_lock=asyncio.Lock()

    async def diagnose(self):
        async with self._diagnose_lock:
            self.diagnostic=await asyncio.to_thread(self._local_checks)
            return self.diagnostic

    def _local_checks(self):
        entries=[]
        for host in ['127.0.0.1',*self.ips]:
            try:
                with socket.create_connection((host,self.port),timeout=.4):ready=True
            except OSError:ready=False
            entries.append({'address':host,'port':self.port,'local_tcp':ready,
                'message':'本机TCP可达（不能证明手机可达）' if ready else '本机TCP不可达，请检查监听地址/端口'})
        try:
            resolved=sorted({r[4][0] for r in socket.getaddrinfo(self.hostname,None,socket.AF_INET)})
            name={'resolved':resolved,'message':'Windows解析成功；手机DNS仍需实际访问验证'}
        except OSError:name={'resolved':[],'message':'.local在Windows未解析，请先用自动生成的IP二维码；校园网隔离/禁多播时建议公网HTTPS'}
        firewall={'message':'未读取防火墙策略；未自动更改任何规则'}
        if os.name=='nt':
            try:
                command='Get-NetFirewallProfile | Select-Object Name,Enabled,DefaultInboundAction | ConvertTo-Json -Compress'
                output=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],
                    capture_output=True,timeout=6,creationflags=subprocess.CREATE_NO_WINDOW)
                if output.returncode==0:firewall={'profiles':json.loads(output.stdout.decode('utf-8-sig',errors='replace')),
                    'message':'已读取策略；手机仍需同网且路由器未隔离。仅在可信私网自行允许Python TCP端口及mDNS UDP5353，不要端口转发'}
            except (OSError,ValueError,subprocess.TimeoutExpired):pass
        return {'listeners':entries,'name':name,'firewall':firewall,
            'mdns':self.mdns_status,'phone':'只有手机实际HTTP及WebSocket到达后才显示已连接；本机检查不等于外网/5G成功'}

    def note_transport(self,origin,kind,active=True):
        item=self._transport.setdefault(origin,{'websocket':0,'http_at':0,'verified':False})
        if kind=='websocket': item['websocket']=max(0,item['websocket']+(1 if active else -1))
        if active: item['http_at']=time.monotonic();item['verified']=True

    def _entry(self,label,url,remote=False):
        observed=self._transport.get(url.rstrip('/'),{})
        live=bool(observed.get('websocket'))
        return {'label':label,'url':url,'remote':remote,'verified':observed.get('verified',False),
                'connected':live,'status':'已连接 · 实时通信正常' if live else
                '曾有设备到达，当前实时连接未确认' if observed.get('verified') else '未经过手机实际验证'}

    def addresses(self):
        lan = []
        if self.config.lan:
            scheme = 'https' if self.tls else 'http'
            lan.append(self._entry('固定设备名称',f'{scheme}://{self.hostname}:{self.port}/'))
            lan.extend(self._entry('IP 备用地址',f'{scheme}://{ip}:{self.port}/') for ip in self.ips)
        remote=self._entry('公网 HTTPS' if self.config.remote_mode=='ngrok' else '跨网络 HTTPS',self.config.remote_url+'/',True) if self.config.remote_url else None
        remote_status = (remote['status'] if remote else '未配置')
        if self.ngrok: remote_status=self.ngrok.status()['message']+'；'+remote_status
        return {'lan':lan,'mdns_status':self.mdns_status,'remote_url':self.config.remote_url,
                'entries':([remote] if remote else [])+lan,
                'remote_status':remote_status,'port':self.port,'diagnostic':self.diagnostic}

    async def start(self):
        if self.ngrok and self.config.remote_mode=='ngrok': await self.ngrok.start()
        if not self.config.lan:
            return
        await asyncio.to_thread(self._publish)
        self._refresh_task = asyncio.create_task(self._refresh())

    def _publish(self):
        with self._mdns_lock:
            self._publish_locked()

    def _publish_locked(self):
        self.ips = self._override_addresses if self._override_addresses is not None else lan_ipv4()
        if not self.config.mdns:
            self.mdns_status = '名称发布已关闭，请使用 IP 备用地址'
            return
        if not self.ips:
            self.mdns_ready = False
            self.mdns_status = '未发现私网 IPv4，请检查主机网络连接'
            self._close_mdns()
            return
        try:
            from zeroconf import Zeroconf, ServiceInfo, IPVersion, NonUniqueNameException, AddressResolver
            self._close_mdns()
            self._zc = Zeroconf(interfaces=self.ips,ip_version=IPVersion.V4Only)
            # 实例唯一不代表主机名唯一：先查询名称 A/AAAA，避免落到其他设备。
            resolver = AddressResolver(self.hostname+'.')
            if resolver.request(self._zc,800) and set(resolver.parsed_addresses())-set(self.ips):
                raise NonUniqueNameException()
            # 故意不自动改名：发生冲突时提示用户改名，以免固定地址悄悄变化。
            self._info = ServiceInfo('_http._tcp.local.',self.hostname[:-6]+'._http._tcp.local.',
                parsed_addresses=self.ips,port=self.port,server=self.hostname+'.',properties={'path':'/'})
            self._zc.register_service(self._info,allow_name_change=False)
            self.mdns_ready = True
            self.mdns_status = '设备名称已发布；手机不支持名称解析时请扫描 IP 备用地址'
        except Exception as exc:
            self.mdns_ready = False
            self.mdns_status = ('设备名称冲突，请更改 SZU_DEVICE_NAME，暂用 IP 备用地址'
                                if type(exc).__name__=='NonUniqueNameException' else
                                '设备名称发布失败，请用 IP 备用地址并检查 UDP 5353 / 网络隔离')
            self._close_mdns()

    def _close_mdns(self):
        with self._mdns_lock:
            self._close_mdns_locked()

    def _close_mdns_locked(self):
        if self._zc:
            try:
                if self._info:
                    self._zc.unregister_service(self._info)
            finally:
                self._zc.close()
                self._zc = self._info = None

    async def _refresh(self):
        try:
            while True:
                await asyncio.sleep(30)
                ips = await asyncio.to_thread(lan_ipv4) if self._override_addresses is None else self.ips
                if ips!=self.ips or (not self.mdns_ready and self.config.mdns):
                    await asyncio.to_thread(self._publish)
        except asyncio.CancelledError:
            pass

    async def shutdown(self):
        if self.ngrok: await self.ngrok.stop()
        if self.school_login: await self.school_login.shutdown()
        if self._refresh_task:
            self._refresh_task.cancel()
            await self._refresh_task
            self._refresh_task = None
        await asyncio.to_thread(self._close_mdns)
