"""只启动带OAuth本人白名单的ngrok；不接受任意CLI、Token或公开隧道参数。"""
import asyncio
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from utils.connections import ConnectionConfig
from utils.ngrok_credential import get_authtoken

from config.settings import DATA_DIR
MANAGED_NGROK=DATA_DIR/'tools/ngrok.exe'


def agent_environment(values,token=None):
    # 免费agent不支持HTTP代理；只隔离自身，不改用户系统/学校浏览器网络设置。
    env={k:v for k,v in values.items() if k.casefold() not in ('http_proxy','https_proxy','all_proxy','http_proxy_env','https_proxy_env')}
    if token:env['NGROK_AUTHTOKEN']=token
    return env


def traffic_policy(url,users,secret,native=False):
    host=urlsplit(url).netloc
    # add-headers会追加同名头，必须先remove；邮箱只取OAuth结果，绝不信任客户端自报。
    keys=['x-szu-proxy-secret','x-szu-auth-email','x-szu-proxy-host','x-szu-proxy-proto']
    policy={'on_http_request':[
        {'actions':[{'type':'oauth','config':{'provider':'google'}}]},
        {'expressions':['!(actions.ngrok.oauth.identity.email in '+json.dumps(list(users))+')'],
         'actions':[{'type':'deny','config':{'status_code':403}}]},
        {'actions':[{'type':'remove-headers','config':{'headers':keys}},
         {'type':'add-headers','config':{'headers':{'host':host,'x-szu-proxy-host':host,
            'x-szu-proxy-proto':'https','x-szu-proxy-secret':secret,
            'x-szu-auth-email':'${actions.ngrok.oauth.identity.email}'}}}]}]}
    if native:
        rules=policy['on_http_request'];web="!req.url.path.startsWith('/native/')"
        rules[0]['expressions']=[web];rules[1]['expressions']=[web+' && '+rules[1]['expressions'][0]]
        # APK无法共享系统浏览器OAuth Cookie；由Windows对本人OAuth授权签发的JWT严格验签，
        # 再核对配对令牌。这里仅证明受信代理来源，绝不把此邮箱头当作原生认证结果。
        # 不引用本域JWKS，避免ngrok在域名启动前抓取公钥形成循环依赖。
        rules[-1]['actions'][-1]['config']['headers']['x-szu-auth-email']=users[0]
    return policy


def safe_error(text):
    match=re.search(r'ERR_NGROK_\d+',str(text))
    code=match.group() if match else ''
    # 错误只保留官方编号，输出可能包含Token/请求内容，不能拼进UI或日志。
    message='ngrok连接失败，请检查本机凭据、账号域名和官方用量页'
    if code=='ERR_NGROK_4018':message='ngrok尚未完成账号认证，请在本机配置Authtoken'
    if code=='ERR_NGROK_9009':message='免费ngrok不能使用HTTP代理，请检查agent专用代理配置；未升级付费或更改系统代理'
    return {'code':code,'message':message+(f'（{code}）' if code else '')}


def save_remote_settings(path,url,user):
    values={'SZU_REMOTE_MODE':'ngrok','SZU_REMOTE_URL':url.strip().rstrip('/'),
            'SZU_NGROK_USERS':user.strip(),'SZU_LAN_ACCESS':'false'}
    config=ConnectionConfig.from_env(values)
    values.update(SZU_REMOTE_URL=config.remote_url,SZU_NGROK_USERS=','.join(config.users))
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_suffix('.tmp');temp.write_text(json.dumps(values),encoding='utf-8');os.replace(temp,path)
    return config


def private_directory(base):
    base=Path(base);base.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix='ngrok-private-',dir=base))
    try:
        if os.name=='nt':
            user=subprocess.run(['whoami','/user','/fo','csv','/nh'],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=5)
            match=re.search(r'S-1-5-[0-9-]+',user.stdout.decode(errors='ignore'))
            if not match:raise OSError('无法确认当前Windows用户SID')
            result=subprocess.run(['icacls',str(folder),'/inheritance:r','/grant:r',f'*{match.group()}:(OI)(CI)F','*S-1-5-18:(OI)(CI)F'],
                capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=5)
            if result.returncode:raise OSError('无法保护ngrok运行时策略')
        else:folder.chmod(0o700)
        return folder
    except Exception:
        folder.rmdir();raise


class NgrokService:
    def __init__(self,service,base=None):
        self.service=service;self.base=Path(base or DATA_DIR)
        self.state='unconfigured';self.message='公网访问未配置';self.code=''
        self._process=self._runner=self._reader=None;self._runtime=None;self._native=None
        self._lock=asyncio.Lock();self._desired=False;self._api_port=0;self._credential_window=None

    @staticmethod
    def executable():
        candidate=shutil.which('ngrok')
        if candidate and Path(candidate).is_file():return candidate
        return str(MANAGED_NGROK) if MANAGED_NGROK.is_file() else None

    def status(self):
        return {'state':self.state,'message':self.message,'code':self.code,
            'url':self.service.config.remote_url,'remaining_requests':None,'remaining_bytes':None,
            'usage_url':'https://dashboard.ngrok.com/usage',
            'limits_url':'https://ngrok.com/docs/pricing-limits/free-plan-limits',
            'limits':'免费计划：20,000请求/月、1GB出站/月、1固定开发域名、3个OAuth身份/月；余额请查官方用量页'}

    async def detect(self):
        exe=self.executable()
        if not exe:
            self.state,self.message='not_installed','未安装ngrok，请从官方Windows页面安装最新版'
            return {**self.status(),'installed':False,'credential_ready':False}
        flags={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
        try:
            result=await asyncio.to_thread(subprocess.run,[exe,'version'],capture_output=True,timeout=5,**flags)
            version=re.search(rb'(\d+)\.(\d+)\.(\d+)',result.stdout)
            if not version or tuple(map(int,version.groups()))<(3,30,0):
                self.state,self.message='outdated','ngrok版本过旧，请安装官方最新版（至少3.30，需安全策略及状态接口支持）'
                return {**self.status(),'installed':True,'credential_ready':False}
            # 不读取官方凭据文件的内容，不输出config check原始返回内容。
            native=Path(os.environ.get('LOCALAPPDATA',''))/'ngrok'/'ngrok.yml' if os.name=='nt' else Path.home()/'.config/ngrok/ngrok.yml'
            self._native=native if native.is_file() else None
            ready=bool(get_authtoken() or self._native)
            if self.state not in ('online','starting','reconnecting'):
                self.state,self.message=('configured','ngrok已安装；凭据文件存在，真实认证以安全隧道启动结果为准') if ready else ('needs_token','请在本机配置ngrok Authtoken')
            return {**self.status(),'installed':True,'credential_ready':ready}
        except (OSError,subprocess.TimeoutExpired):
            self.state,self.message='failed','无法检测ngrok，请检查Windows权限与官方安装'
            return {**self.status(),'installed':True,'credential_ready':False}

    def open_credential_window(self):
        if os.name!='nt':raise ValueError('请在Windows主机设置凭据')
        if self._credential_window and self._credential_window.poll() is None:return
        from utils.desktop_runtime import helper_command
        self._credential_window=subprocess.Popen(helper_command('utils.ngrok_credential'),
            cwd=str(Path(__file__).resolve().parents[1]),creationflags=subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    async def start(self):
        async with self._lock:
            if self._runner and not self._runner.done():return self.status()
            if self.service.config.remote_mode!='ngrok':raise ValueError('请先保存固定域名和本人OAuth邮箱')
            result=await self.detect()
            if not result['installed'] or not result['credential_ready'] or result['state']=='outdated':return result
            self._desired=True;self.state,self.message='starting','正在启动双层认证公网入口'
            self._runner=asyncio.create_task(self._supervise(),name='ngrok-connection')
            return self.status()

    async def _launch(self):
        secret=secrets.token_urlsafe(32);self.service.proxy_secret=secret
        native=bool(getattr(self.service,'native',None))
        self._runtime=await asyncio.to_thread(private_directory,self.base)
        rules=traffic_policy(self.service.config.remote_url,self.service.config.users,secret,native=native)
        policy=self._runtime/'policy.json';policy.write_text(json.dumps(rules),encoding='utf-8')
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));self._api_port=sock.getsockname()[1]
        # 多配置文件合并：仅探测version行，不复制官方Authtoken；运行时文件不含Authtoken。
        version=3
        if self._native:
            with self._native.open(encoding='utf-8-sig') as stream:
                for line in stream:
                    found=re.match(r'version:\s*[\"\x27]?(\d)',line)
                    if found:version=int(found.group(1));break
        agent={'web_addr':f'127.0.0.1:{self._api_port}','console_ui':False,'log':'stdout','log_format':'json','log_level':'warn'}
        overlay=self._runtime/'agent.json';overlay.write_text(json.dumps({'version':version,'agent':agent} if version==3 else {'version':version,**agent}),encoding='utf-8')
        configs=','.join(str(p) for p in ([self._native] if self._native else [])+[overlay])
        args=[self.executable(),'http',f'http://127.0.0.1:{self.service.port}','--url',self.service.config.remote_url,
            '--traffic-policy-file',str(policy),'--inspect=false','--config',configs]
        env=agent_environment(os.environ,get_authtoken())
        flags={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
        self._process=await asyncio.create_subprocess_exec(*args,env=env,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.STDOUT,**flags)
        self._reader=asyncio.create_task(self._read_errors())

    async def _read_errors(self):
        while self._process and self._process.stdout:
            line=await self._process.stdout.readline()
            if not line:break
            if b'ERR_NGROK_' in line:
                error=safe_error(line.decode(errors='ignore'));self.code,self.message=error['code'],error['message']
            # 其余内容丢弃：不得积累请求内容、身份或凭据日志。

    async def _is_online(self):
        import httpx
        try:
            async with httpx.AsyncClient(trust_env=False,timeout=2) as client:
                result=await client.get(f'http://127.0.0.1:{self._api_port}/api/endpoints')
                entries=result.json().get('endpoints',[])
            if not self._runtime:return False
            expected=json.loads((self._runtime/'policy.json').read_text(encoding='utf-8'))
            return any(e.get('url')==self.service.config.remote_url and e.get('inspect') is False
                and e.get('upstream',{}).get('url')==f'http://127.0.0.1:{self.service.port}'
                and json.loads(e.get('traffic_policy','null'))==expected for e in entries)
        except Exception:return False

    async def _supervise(self):
        try:
            for attempt in range(3):
                if not self._desired:return
                await self._launch()
                for _ in range(15):
                    if self._process.returncode is not None:break
                    if await self._is_online():
                        self.state,self.message='online','安全隧道已启动；等待手机HTTPS/实时连接验收'
                        break
                    await asyncio.sleep(1)
                else:self.message='ngrok本机接口尚未确认隧道，连接失败'
                while self._desired and self._process.returncode is None and self.state=='online':
                    await asyncio.sleep(10)
                    if not await self._is_online():self.state,self.message='reconnecting','公网暂时断开，正在有限恢复；本地任务仍运行';break
                await self._discard()
                if not self._desired:return
                self.state='reconnecting'
                if attempt<2:await asyncio.sleep(15*(attempt+1))
            self.state='failed'
            if not self.code:self.message='公网连接未恢复，请检查网络、账户与免费额度；本地任务不受影响'
        except asyncio.CancelledError:raise
        except Exception:self.state,self.message='failed','无法安全启动ngrok，请检查主机权限与官方凭据'
        finally:await self._discard()

    async def _discard(self):
        self.service.proxy_secret=''
        if self._process and self._process.returncode is None:
            self._process.terminate()
            try:await asyncio.wait_for(self._process.wait(),5)
            except asyncio.TimeoutError:self._process.kill();await self._process.wait()
        if self._reader:await asyncio.gather(self._reader,return_exceptions=True)
        self._process=self._reader=None
        if self._runtime:
            # 仅移除本服务创建并持有的两个运行时文件；不递归删除用户目录。
            for name in ('policy.json','agent.json'):(self._runtime/name).unlink(missing_ok=True)
            self._runtime.rmdir();self._runtime=None

    async def stop(self):
        async with self._lock:
            self._desired=False
            if self._runner and not self._runner.done():
                self._runner.cancel();await asyncio.gather(self._runner,return_exceptions=True)
            await self._discard();self.state,self.message='stopped','公网访问已停止；本机预约任务保持运行'
        return self.status()
