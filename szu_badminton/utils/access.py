"""HTTP / Socket 双门禁，严格隔离主机管理员与配对设备。"""
import asyncio
import ipaddress
import json
import hmac
from email.header import decode_header
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, urlsplit
from utils.pairing import PairingError

PRIVATE_NETS = tuple(ipaddress.ip_network(n) for n in ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16','fc00::/7'))


class _SessionRevoked(asyncio.CancelledError):
    """终止单个页面连接，不能被下游普通异常重试当作业务请求继续处理。"""


def private_address(value):
    try:
        address = ipaddress.ip_address(value)
        return address.is_loopback or any(address in n for n in PRIVATE_NETS if n.version==address.version)
    except ValueError:
        return False


def header_text(value):
    try:
        return ''.join(v.decode(enc or 'ascii') if isinstance(v,bytes) else v for v,enc in decode_header(value))
    except (LookupError, UnicodeError, ValueError):
        return ''


def access_context(scope, service):
    # 安全关键头不得重复：不能依赖代理/框架选择第一个还是最后一个。
    counts={}
    for k,v in scope.get('headers',[]):
        k=k.lower();counts[k]=counts.get(k,0)+1
    if any(n>1 for k,n in counts.items() if k in (b'host',b'origin') or k.startswith(b'x-szu-')):
        raise PairingError('请求包含冲突的认证头',403)
    headers = {k.lower():v.decode('latin1') for k,v in scope.get('headers',[])}
    peer = (scope.get('client') or ('',0))[0]
    host = headers.get(b'host','')
    try: hostname = urlsplit('//'+host).hostname or ''
    except ValueError: hostname = ''
    proxy = any(k.startswith((b'x-forwarded-',b'tailscale-',b'cf-',b'x-szu-')) or k==b'forwarded' for k in headers)
    scheme = {'ws':'http','wss':'https'}.get(scope.get('scheme'),scope.get('scheme','http'))
    direct = peer in ('127.0.0.1','::1') and hostname in ('127.0.0.1','::1','localhost') and not proxy
    remote = proxy or (hostname==urlsplit(service.config.remote_url).hostname if service.config.remote_url else False)
    if direct:
        origin = f"{scheme}://{host}"
        principal = 'local'
    elif remote:
        expected_host = urlsplit(service.config.remote_url).netloc
        if service.config.remote_mode=='ngrok':
            identity=headers.get(b'x-szu-auth-email','').casefold()
            secret=getattr(service,'proxy_secret','')
            if (peer not in ('127.0.0.1','::1') or not secret or
                not hmac.compare_digest(headers.get(b'x-szu-proxy-secret','').encode('latin1'),secret.encode('ascii')) or
                headers.get(b'x-szu-proxy-host')!=expected_host or
                headers.get(b'x-szu-proxy-proto')!='https' or hostname!=expected_host or identity not in service.config.users):
                raise PairingError('公网入口认证未通过，请使用已配置的固定HTTPS地址和本人OAuth账号',403)
            origin=service.config.remote_url
            principal='ngrok:'+identity
            if headers.get(b'origin') and headers[b'origin']!=origin:
                raise PairingError('请求来源不匹配',403)
            return {'headers':headers,'admin':False,'remote':True,'origin':origin,'principal':principal}
        identity = header_text(headers.get(b'tailscale-user-login','')).casefold()
        # 仅信任本机 Serve，且必须确认 HTTPS、准确主机名和允许的真实身份。
        if (service.config.remote_mode!='tailscale' or peer not in ('127.0.0.1','::1')
                or headers.get(b'x-forwarded-host')!=expected_host
                or headers.get(b'x-forwarded-proto')!='https'
                or identity not in service.config.users or b'tailscale-funnel-request' in headers):
            raise PairingError('远程身份未通过校验。请使用已配置的 Tailscale Serve、允许的账号和 HTTPS 地址',403)
        origin = service.config.remote_url
        principal = 'tailscale:'+identity
    else:
        if (not service.config.lan or not private_address(peer)
                or not (private_address(hostname) or hostname==service.hostname)):
            raise PairingError('局域网访问未开启或设备地址不受信任',403)
        origin = f"{scheme}://{host}"
        principal = 'lan:'+peer
    if headers.get(b'origin') and headers[b'origin']!=origin:
        raise PairingError('请求来源不匹配，请重新打开正确的控制台地址',403)
    return {'headers':headers,'admin':direct,'remote':bool(remote),'origin':origin,'principal':principal}


class LanAccess:
    def __init__(self, app, *, service):
        self.app, self.service = app, service

    async def __call__(self, scope, receive, send):
        if scope['type'] not in ('http','websocket'):
            return await self.app(scope,receive,send)
        try:
            context = access_context(scope,self.service)
        except PairingError as exc:
            return await self._deny(scope,send,str(exc),exc.status)
        headers = context['headers']
        if scope.get('path','').startswith('/native/') or scope.get('path')=='/mobile/authorize':
            from utils.native_gateway import handle_native
            return await handle_native(self,scope,receive,send,context)
        cookie = SimpleCookie()
        try: cookie.load(headers.get(b'cookie',''))
        except Exception: pass
        morsel = cookie.get('szu_control')
        token = morsel.value if morsel else ''
        manager = self.service.pairing
        paired = manager.valid_session(token,context['principal'])
        path = scope.get('path','/')
        if path.startswith('/school/'):
            if not (context['admin'] or paired):return await self._deny(scope,send,'请先完成设备配对',401)
            if not context['admin'] and urlsplit(context['origin']).scheme!='https':
                return await self._deny(scope,send,'学校账号输入需要已认证HTTPS通道，请使用固定公网HTTPS地址；普通LAN HTTP不传输学校凭据',403)
            async def handle(s,r,w):await self._school(s,r,w,context,token)
            if not context['admin']:
                # 单独适配受撤销保护的HTTP处理，不修改共享middleware.app。
                return await self._http(scope,receive,send,token,handler=handle)
            return await handle(scope,receive,send)
        if scope['type']=='http' and (path.startswith('/connection') or path.startswith('/connect')):
            return await self._connection(scope,receive,send,context,token,paired)
        public = path in ('/manifest.webmanifest','/sw.js','/pwa/icon.svg','/pwa/icon-192.png','/pwa/icon-512.png','/pwa/offline.html')
        if not (context['admin'] or paired or public):
            if scope['type']=='websocket':
                return await send({'type':'websocket.close','code':4401})
            await self._response(send,303,b'',[(b'location',b'/connect')])
            return
        if context['remote']:
            # NiceGUI 也需要正确 HTTPS/Host 来验证 Socket.IO Origin；不全局信任转发头。
            scope = dict(scope,scheme='https' if scope['type']=='http' else 'wss')
            host = urlsplit(self.service.config.remote_url).netloc.encode()
            scope['headers'] = [(k,v) for k,v in scope['headers'] if k.lower()!=b'host']+[(b'host',host)]
        if scope['type']=='websocket' and not context['admin']:
            self.service.note_transport(context['origin'],'websocket',True)
            try: return await self._socket(scope,receive,send,token)
            finally: self.service.note_transport(context['origin'],'websocket',False)
        if scope['type']=='http' and paired and not context['admin'] and not public:
            self.service.note_transport(context['origin'],'http',True)
            return await self._http(scope,receive,send,token)
        await self.app(scope,receive,send)

    async def _connection(self,scope,receive,send,context,token,paired):
        from ui.connection_pages import pairing_html, management_html, logout_html
        path,method = scope['path'],scope.get('method','GET')
        admin = context['admin']
        if path.startswith('/connection') and not admin:
            return await self._deny(scope,send,'设备管理仅能在 Windows 主机本地打开',403)
        if method=='POST' and context['headers'].get(b'origin')!=context['origin']:
            return await self._deny(scope,send,'缺少同源校验，请重新打开页面',403)
        try:
            form = {}
            if method=='POST':
                size,chunks = 0,[]
                while True:
                    message = await receive()
                    if message['type']=='http.disconnect': return
                    data = message.get('body',b'');size += len(data)
                    if size>4096: raise PairingError('配对请求过大',413)
                    chunks.append(data)
                    if not message.get('more_body'): break
                form = {k:v[0] for k,v in parse_qs(b''.join(chunks).decode('utf-8',errors='replace')).items()}
            manager = self.service.pairing
            if path=='/connect' and method=='GET':
                return await self._response(send,200,pairing_html(manager.digits).encode())
            if path=='/connect/status' and method=='GET':
                return await self._json(send,200,manager.public_status())
            if path=='/connect/exit' and method=='GET':
                if not paired:raise PairingError('当前设备未配对或已过期',401)
                return await self._response(send,200,logout_html().encode())
            if path=='/connect' and method=='POST':
                value,device = manager.pair(form.get('code',''),context['principal'],form.get('name','手机'),trust=form.get('trust')=='on')
                cookie = f'szu_control={value}; Path=/; HttpOnly; SameSite=Strict'
                if device['trusted']:cookie+=f'; Max-Age={manager.TRUST_TTL}'
                if context['remote'] or scope.get('scheme')=='https':
                    cookie += '; Secure'
                return await self._json(send,200,{'ok':True,'message':'配对成功，正在进入预约控制台'},[(b'set-cookie',cookie.encode())])
            if path=='/connect/logout' and method=='POST':
                if self.service.school_login:self.service.school_login.release(manager._digest(token))
                manager.logout(token)
                return await self._json(send,200,{'ok':True},[(b'set-cookie',b'szu_control=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict')])
            if path=='/connection' and method=='GET':
                return await self._response(send,200,management_html().encode())
            if path=='/connection/status' and method=='GET':
                return await self._json(send,200,{'addresses':self.service.addresses(),'pairing':manager.code_status(),'devices':manager.devices(),
                    'ngrok':self.service.ngrok.status() if self.service.ngrok else None})
            if path=='/connection/diagnose' and method=='POST':
                return await self._json(send,200,{'ok':True,'diagnostic':await self.service.diagnose()})
            if path.startswith('/connection/ngrok/') and method=='POST':
                ng=self.service.ngrok
                if not ng:raise PairingError('当前实例未启用公网部署向导',409)
                action=path.rsplit('/',1)[-1]
                if action=='detect':return await self._json(send,200,await ng.detect())
                if action=='credential':
                    ng.open_credential_window()
                    return await self._json(send,200,{'ok':True,'message':'已打开Windows本机凭据输入框；请勿在聊天发送Token'})
                if action=='stop':return await self._json(send,200,await ng.stop())
                if action=='start':return await self._json(send,200,await ng.start())
                if action=='configure':
                    from utils.ngrok_setup import save_remote_settings
                    config=save_remote_settings(self.service.config_path,form.get('url',''),form.get('user',''))
                    if self.service.config.lan or self.service.tls:
                        return await self._json(send,200,{'ok':True,'message':'已保存。当前实例为LAN/本地HTTPS，请在方便时停止任务，用普通启动器重启为127.0.0.1后启用公网'})
                    await ng.stop()
                    self.service.config=config
                    return await self._json(send,200,{'ok':True,'message':'固定域名和本人身份已保存；点击启动公网访问后生效'})
                raise PairingError('不存在此公网操作',404)
            if path=='/connection/code' and method=='POST':
                return await self._json(send,200,manager.issue_code())
            if path=='/connection/code/revoke' and method=='POST':
                manager.revoke_code();return await self._json(send,200,{'ok':True})
            if path=='/connection/revoke' and method=='POST':
                helper=self.service.school_login
                if helper:
                    for digest,device in list(manager._sessions.items()):
                        if device['id']==form.get('device',''):helper.release(digest)
                removed = manager.revoke(form.get('device',''))
                return await self._json(send,200 if removed else 404,{'ok':removed,'message':'设备已撤销' if removed else '设备不存在或已撤销'})
            if path=='/connection/qr' and method=='GET':
                from utils.connections import qr_svg
                index = parse_qs(scope.get('query_string',b'').decode()).get('index',['0'])[0]
                urls = [v['url'] for v in self.service.addresses()['entries']]
                try: url = urls[int(index)] if int(index)>=0 else None
                except (ValueError,IndexError): url = None
                if not url: raise PairingError('该连接地址尚未配置',404)
                return await self._response(send,200,qr_svg(url).encode(),mime=b'image/svg+xml')
            raise PairingError('此操作不存在',404)
        except PairingError as exc:
            await self._json(send,exc.status,{'ok':False,'message':str(exc),'retry_after':exc.retry_after,'reason':exc.reason})
        except OSError:
            await self._json(send,503,{'ok':False,'message':'主机设备记录保存失败，请检查目录权限'})
        except ValueError as exc:
            # 仅已知配置校验文案，不回显外部CLI/学校异常或用户输入值。
            await self._json(send,400,{'ok':False,'message':str(exc)})

    async def _socket(self,scope,receive,send,token):
        # 撤销/过期会主动断开已连接的设备；只取消该页面连接，不取消后台预约。
        async def guarded_receive():
            message = await receive()
            if not self.service.pairing.valid_session(token):
                raise _SessionRevoked()
            return message
        closed = False
        async def guarded_send(message):
            nonlocal closed
            if not self.service.pairing.valid_session(token):
                raise _SessionRevoked()
            if message['type']=='websocket.close': closed=True
            await send(message)
        async def watch():
            while self.service.pairing.valid_session(token):
                await asyncio.sleep(0.5)
            raise _SessionRevoked()
        downstream = asyncio.create_task(self.app(scope,guarded_receive,guarded_send))
        watcher = asyncio.create_task(watch())
        try:
            done,_ = await asyncio.wait((downstream,watcher),return_when=asyncio.FIRST_COMPLETED)
            for task in done: task.result()
        except _SessionRevoked:
            if not closed: await send({'type':'websocket.close','code':4401})
        finally:
            for task in (downstream,watcher):
                if not task.done(): task.cancel()
            await asyncio.gather(downstream,watcher,return_exceptions=True)

    async def _http(self,scope,receive,send,token,handler=None):
        # Socket.IO 降级到HTTP polling时也必须保护在途请求体和长轮询结果。
        started = finished = False
        def check():
            if not self.service.pairing.valid_session(token): raise _SessionRevoked()
        async def guarded_receive():
            message = await receive()
            check()
            return message
        async def guarded_send(message):
            nonlocal started,finished
            check()
            if message['type']=='http.response.start': started=True
            if message['type']=='http.response.body' and not message.get('more_body',False): finished=True
            await send(message)
        async def watch():
            while self.service.pairing.valid_session(token): await asyncio.sleep(.5)
            raise _SessionRevoked()
        downstream = asyncio.create_task((handler or self.app)(scope,guarded_receive,guarded_send))
        watcher = asyncio.create_task(watch())
        try:
            done,_ = await asyncio.wait((downstream,watcher),return_when=asyncio.FIRST_COMPLETED)
            for task in done: task.result()
        except _SessionRevoked:
            if not started:
                await self._json(send,401,{'ok':False,'message':'设备会话已撤销或过期，请重新配对'})
            elif not finished:
                await send({'type':'http.response.body','body':b'','more_body':False})
        finally:
            for task in (downstream,watcher):
                if not task.done(): task.cancel()
            await asyncio.gather(downstream,watcher,return_exceptions=True)

    async def _school(self,scope,receive,send,context,token):
        from ui.school_login_page import school_login_html
        path,method=scope['path'],scope.get('method','GET')
        if method=='POST' and context['headers'].get(b'origin')!=context['origin']:
            return await self._json(send,403,{'ok':False,'message':'请求来源不匹配，请重新打开学校登录'})
        helper=self.service.school_login
        if not helper:return await self._json(send,409,{'ok':False,'message':'主机学校认证服务尚未启用'})
        owner='host' if context['admin'] else self.service.pairing._digest(token)
        try:
            if path=='/school/login' and method=='GET':return await self._response(send,200,school_login_html().encode())
            if path=='/school/status' and method=='GET':
                image=parse_qs(scope.get('query_string',b'').decode()).get('image',['0'])[0]=='1'
                return await self._json(send,200,await helper.snapshot(owner,image))
            if method!='POST':raise ValueError('学校认证操作不存在')
            size=0;chunks=[]
            while True:
                data=await receive()
                if data['type']=='http.disconnect':return
                chunks.append(data.get('body',b''));size+=len(chunks[-1])
                if size>8192:raise ValueError('学校认证请求过大')
                if not data.get('more_body'):break
            body=b''.join(chunks)
            if path=='/school/begin':return await self._json(send,200,await helper.begin(owner))
            if path=='/school/close':
                helper.release(owner)
                return await self._json(send,200,{'ok':True,'message':'认证交互已关闭，原任务仍按原状态运行'})
            if path=='/school/action':
                action=json.loads(body or b'{}')
                if not isinstance(action,dict):raise ValueError('操作数据无效')
                return await self._json(send,200,await helper.action(owner,action))
            raise ValueError('学校认证操作不存在')
        except PermissionError as exc:await self._json(send,403,{'ok':False,'message':str(exc)})
        except (ValueError,json.JSONDecodeError) as exc:await self._json(send,400,{'ok':False,'message':str(exc)})
        except Exception:
            await self._json(send,503,{'ok':False,'message':'学校浏览器暂不可用，请检查主机网络后重试；不会自动提交预约'})

    async def _deny(self,scope,send,message,status):
        if scope['type']=='websocket':
            await send({'type':'websocket.close','code':4401})
        else:
            from html import escape
            await self._response(send,status,f'<meta charset="utf-8"><p>{escape(message)}</p><a href="/connect">返回配对页面</a>'.encode())

    async def _json(self,send,status,data,extra=()):
        await self._response(send,status,json.dumps(data,ensure_ascii=False).encode(),extra,mime=b'application/json; charset=utf-8')

    async def _response(self,send,status,body,extra=(),mime=b'text/html; charset=utf-8'):
        await send({'type':'http.response.start','status':status,'headers':[
            (b'content-type',mime),(b'cache-control',b'no-store'),(b'x-frame-options',b'DENY'),
            (b'referrer-policy',b'no-referrer'),(b'x-content-type-options',b'nosniff'),*extra]})
        await send({'type':'http.response.body','body':body})
