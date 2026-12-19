"""本机TLS+HTTP/WSS反向代理模型，不宣称真实ngrok/OAuth/5G已验证。"""
import asyncio
import os
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from datetime import datetime,timedelta,timezone
from pathlib import Path
from urllib.request import urlopen,Request
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aiohttp import web,ClientSession,WSMsgType,ClientTimeout
from cryptography import x509
from cryptography.hazmat.primitives import hashes,serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from playwright.async_api import async_playwright

DOMAIN='offline-model.ngrok-free.app'
BASE='https://'+DOMAIN
SECRET='offline-fixture-proxy-secret-not-a-real-token'


def certificate(folder):
    key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
    name=x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,DOMAIN)])
    cert=x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number()).not_valid_before(datetime.now(timezone.utc)-timedelta(minutes=1)).not_valid_after(datetime.now(timezone.utc)+timedelta(days=1)).add_extension(x509.SubjectAlternativeName([x509.DNSName(DOMAIN)]),critical=False).sign(key,hashes.SHA256())
    path=Path(folder);(path/'test-cert.pem').write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (path/'test-key.pem').write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);context.load_cert_chain(path/'test-cert.pem',path/'test-key.pem');return context


async def exercise(port,folder):
    backend=f'http://127.0.0.1:{port}'
    client=ClientSession(timeout=ClientTimeout(total=40))
    proxy_stats=[]
    async def proxy(request):
        # 此Cookie仅模拟外层OAuth成功，不能据此宣称真实Google认证通过。
        if request.cookies.get('offline_oauth')!='owner':return web.Response(status=403,text='Offline model: OAuth required')
        headers={k:v for k,v in request.headers.items() if k.lower() not in ('host','content-length') and not k.lower().startswith('x-szu-')}
        headers.update({'Host':DOMAIN,'X-Szu-Proxy-Secret':SECRET,'X-Szu-Auth-Email':'owner@gmail.com',
                        'X-Szu-Proxy-Host':DOMAIN,'X-Szu-Proxy-Proto':'https'})
        url=backend+str(request.rel_url)
        if request.headers.get('Upgrade','').lower()=='websocket':
            proxy_stats.append('wss-handshake')
            # 两条连接的握手Key/扩展必须各自协商，不能复制浏览器压缩扩展到代理客户端。
            headers={k:v for k,v in headers.items() if not k.lower().startswith('sec-websocket-') and k.lower() not in ('connection','upgrade')}
            upstream=await client.ws_connect(url,headers=headers,autoping=False)
            downstream=web.WebSocketResponse(autoping=False);await downstream.prepare(request)
            async def relay(source,target):
                async for message in source:
                    if message.type==WSMsgType.TEXT:await target.send_str(message.data)
                    elif message.type==WSMsgType.BINARY:await target.send_bytes(message.data)
                    elif message.type==WSMsgType.PING:await target.ping(message.data)
                    elif message.type==WSMsgType.PONG:await target.pong(message.data)
                    elif message.type in (WSMsgType.CLOSE,WSMsgType.ERROR):break
            tasks=[asyncio.create_task(relay(upstream,downstream)),asyncio.create_task(relay(downstream,upstream))]
            try:await asyncio.wait(tasks,return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True);await upstream.close();await downstream.close()
            return downstream
        async with client.request(request.method,url,headers=headers,data=await request.read(),allow_redirects=False) as response:
            proxy_stats.append((request.path,response.status))
            body=await response.read();result=web.Response(status=response.status,body=body)
            for k,v in response.headers.items():
                if k.lower() not in ('content-length','transfer-encoding','content-encoding','connection'):result.headers.add(k,v)
            return result
    application=web.Application();application.router.add_route('*','/{path:.*}',proxy)
    runner=web.AppRunner(application,access_log=None);await runner.setup()
    site=web.TCPSite(runner,'127.0.0.1',443,ssl_context=certificate(folder));await site.start()
    shots=Path(__file__).resolve().parents[2]/'outputs/v180_connections';shots.mkdir(parents=True,exist_ok=True)
    try:
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel='msedge' if os.name=='nt' else None,headless=True,
                args=['--host-resolver-rules=MAP '+DOMAIN+' 127.0.0.1','--no-proxy-server'])
            # 只对本机生成的离线测试证书忽略证书错误，生产应用未放宽TLS。
            context=await browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True,ignore_https_errors=True)
            await context.route('**/*',lambda r:r.continue_() if r.request.url.startswith(BASE) else r.abort())
            page=await context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
            await page.goto(BASE);assert 'OAuth required' in await page.locator('body').inner_text()
            await context.add_cookies([{'name':'offline_oauth','value':'owner','domain':DOMAIN,'path':'/','secure':True,'httpOnly':True}])
            await page.goto(BASE);assert page.url==BASE+'/connect'
            async with ClientSession() as local:
                code_response=await local.post(backend+'/connection/code',headers={'Origin':backend})
                code=(await code_response.json())['code']
            await page.locator('#code').fill(code);await page.wait_for_url(BASE+'/')
            try:await page.wait_for_function('window.socket?.connected&&window.socket.io.engine.transport.name==="websocket"',timeout=15000)
            except Exception:
                print({'proxy_stats':proxy_stats[-25:],'page_errors':errors,'browser_state':await page.evaluate('({socket:!!window.socket,connected:window.socket?.connected,transport:window.socket?.io.engine?.transport?.name})')})
                raise
            assert page.url.startswith('https://')
            cookie=next(c for c in await context.cookies() if c['name']=='szu_control')
            assert cookie['secure'] and cookie['httpOnly'] and cookie['expires']==-1
            await page.get_by_placeholder('请填写与校园账号一致的真实姓名').fill('离线HTTPS模型')
            await page.get_by_role('button',name='开始抢场',exact=True).click();await page.get_by_role('button',name='确认启动',exact=True).click()
            await page.locator('.mobile-nav').get_by_role('button',name='记录',exact=True).click();await page.locator('.result-success').wait_for()
            await page.wait_for_function('document.querySelectorAll(".q-notification").length===0')
            await page.screenshot(path=str(shots/'https_proxy_mobile_390.png'),full_page=True)
            await context.set_offline(True);await page.wait_for_function('document.body.classList.contains("szu-offline")')
            async with ClientSession() as local:
                assert (await (await local.get(backend+'/_offline/snapshot')).json())['monitoring']
            await context.set_offline(False);await page.wait_for_function('window.socket?.connected&&!document.body.classList.contains("szu-offline")',timeout=15000)
            await page.reload();await page.wait_for_function('window.socket?.connected')
            async with ClientSession() as local:
                status=await (await local.get(backend+'/connection/status')).json()
                assert status['addresses']['entries'][0]['connected']
                device=status['devices'][0]['id']
                await local.post(backend+'/connection/revoke',data={'device':device},headers={'Origin':backend})
            await page.wait_for_function('document.body.classList.contains("szu-offline")',timeout=4000)
            await page.reload();await page.wait_for_url(BASE+'/connect')
            async with ClientSession() as local:
                assert (await (await local.get(backend+'/_offline/snapshot')).json())['monitoring']
            assert not errors,errors;await browser.close()
        print('offline_https_proxy_checks: passed (LOCAL TLS/WSS MODEL, Secure session, reconnect/revoke, original background task preserved; NOT actual ngrok/Google/5G)')
    finally:
        await runner.cleanup();await client.close()
        await asyncio.sleep(.3)  # 等待测试TLS/代理transport完成关闭，再结束事件循环。


def main():
    root=Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(dir=root/'tests') as folder:
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        env={**os.environ,'SZU_OFFLINE_NGROK':'1','SZU_OFFLINE_PROXY_SECRET':SECRET,'SZU_LAN_ACCESS':'false',
            'SZU_REMOTE_MODE':'ngrok','SZU_REMOTE_URL':BASE,'SZU_NGROK_USERS':'owner@gmail.com','SZU_MDNS':'false'}
        process=subprocess.Popen([sys.executable,'-u',str(root/'tests/offline_ui_server.py'),str(port),folder],env=env,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        try:
            for _ in range(150):
                if process.poll() is not None:raise RuntimeError('离线模型后端提前退出')
                try:
                    with urlopen(f'http://127.0.0.1:{port}',timeout=.3):break
                except OSError:time.sleep(.1)
            asyncio.run(exercise(port,folder))
        finally:
            try:
                with urlopen(f'http://127.0.0.1:{port}/_offline/shutdown',timeout=2):pass
                process.wait(timeout=10)
            except (OSError,subprocess.TimeoutExpired):process.terminate();process.wait(timeout=10)


if __name__=='__main__':main()
