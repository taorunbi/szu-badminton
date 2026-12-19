"""真实本机私网 HTTP + 手机浏览器配对联测；不访问学校、不下真实订单。"""
import asyncio
import json
import os
import socket
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen,build_opener,ProxyHandler
from playwright.async_api import async_playwright

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from utils.connections import lan_ipv4


async def exercise(port,ip):
    local,lan = f'http://127.0.0.1:{port}',f'http://{ip}:{port}'
    shots = Path(__file__).resolve().parents[2]/'outputs'/'v180_connections'
    shots.mkdir(parents=True,exist_ok=True)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel='msedge' if os.name=='nt' else None,headless=True)
        context = await browser.new_context(viewport={'width':1440,'height':900})
        await context.route('**/*',lambda r:r.continue_() if r.request.url.startswith((local,lan)) else r.abort())
        desktop = await context.new_page()
        errors = []
        desktop.on('pageerror',lambda e:errors.append(str(e)))
        await desktop.goto(local)
        await desktop.wait_for_function('window.socket?.connected')
        await desktop.get_by_role('button',name='手机连接',exact=True).click()
        await desktop.get_by_role('heading',name='让手机接管操作').wait_for()
        for field in ('#remote-url','#remote-user'):
            assert (await desktop.locator(field).bounding_box())['width']>=350,'公网设置输入框应充分利用分栏宽度'
        await desktop.get_by_role('button',name='生成新配对码').click()
        await desktop.wait_for_function('!document.querySelector("#generate").disabled')
        await desktop.wait_for_function('document.querySelectorAll("#code span").length===6')
        code = ''.join(await desktop.locator('#code span').all_text_contents())
        assert code.isdigit() and len(code)==6
        await desktop.locator('#qr').evaluate('(img)=>img.decode()')
        assert (await desktop.request.get(local+'/connection/status')).headers['cache-control']=='no-store'
        await desktop.get_by_role('button',name='复制访问地址').click()
        await desktop.get_by_text('访问地址已复制',exact=True).wait_for()
        for w,h in ((1440,900),(1920,1080)):
            await desktop.set_viewport_size({'width':w,'height':h})
            await desktop.screenshot(path=str(shots/f'connection_manager_{w}.png'),full_page=True)
        mobile_context = await browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
        await mobile_context.route('**/*',lambda r:r.continue_() if r.request.url.startswith((local,lan)) else r.abort())
        phone = await mobile_context.new_page()
        phone.on('pageerror',lambda e:errors.append(str(e)))
        await phone.goto(lan)
        assert phone.url==lan+'/connect'
        assert await phone.locator('#code').evaluate('(input)=>document.activeElement===input')
        for w,h in ((375,812),(390,844),(430,932)):
            await phone.set_viewport_size({'width':w,'height':h})
            assert await phone.evaluate('document.documentElement.scrollWidth<=innerWidth')
            await phone.screenshot(path=str(shots/f'pairing_{w}.png'))
        # 错误保留在页面，真正成功后才进入原移动控制台。
        await phone.locator('#code').fill('000000' if code!='000000' else '999999')
        await phone.get_by_text('配对码错误，请重新输入',exact=True).wait_for()
        await phone.screenshot(path=str(shots/'pairing_error.png'))
        await phone.locator('#code').evaluate('(input,code)=>{const data=new DataTransfer();data.setData("text/plain",code.slice(0,3)+" "+code.slice(3));input.dispatchEvent(new ClipboardEvent("paste",{clipboardData:data,bubbles:true,cancelable:true}))}',code)
        await phone.wait_for_url(lan+'/')
        await desktop.wait_for_url(local+'/',timeout=6000)
        await desktop.goto(local+'/connection')
        await phone.wait_for_function('window.socket?.connected && window.socket.io.engine.transport.name==="websocket"')
        assert not await phone.get_by_role('button',name='手机连接',exact=True).count()
        await phone.get_by_placeholder('请填写与校园账号一致的真实姓名').fill('离线连接测试')
        await phone.wait_for_timeout(250)
        await phone.get_by_role('button',name='开始抢场',exact=True).click()
        await phone.get_by_role('button',name='确认启动',exact=True).click()
        await phone.locator('.mobile-nav').get_by_role('button',name='记录',exact=True).click()
        await phone.locator('.result-success').wait_for()
        await phone.wait_for_function('document.querySelectorAll(".q-notification").length===0')
        await phone.wait_for_timeout(500)
        await phone.screenshot(path=str(shots/'paired_mobile_results.png'),full_page=True)
        assert (await (await context.request.get(local+'/_offline/snapshot')).json())['monitoring']
        await mobile_context.set_offline(True)
        await phone.wait_for_function('document.body.classList.contains("szu-offline")')
        assert (await (await context.request.get(local+'/_offline/snapshot')).json())['monitoring']
        await mobile_context.set_offline(False)
        await phone.wait_for_function('window.socket?.connected && !document.body.classList.contains("szu-offline")',timeout=15000)
        await phone.reload()
        await phone.wait_for_function('window.socket?.connected')
        assert phone.url==lan+'/'
        cookies = await mobile_context.cookies(lan)
        temporary_cookie = next(c for c in cookies if c['name']=='szu_control')
        assert temporary_cookie['httpOnly'] and temporary_cookie['expires']==-1
        # 同一浏览器临时会话可刷新/打开页面；从主机撤销已连接设备。
        await phone.close()
        phone = await mobile_context.new_page()
        await phone.goto(lan)
        await phone.wait_for_function('window.socket?.connected')
        await desktop.get_by_role('button',name='撤销',exact=True).wait_for()
        await desktop.get_by_role('button',name='撤销',exact=True).click()
        await desktop.get_by_text('设备已撤销，需要重新配对才能控制',exact=True).wait_for()
        await phone.wait_for_function('document.body.classList.contains("szu-offline")',timeout=3000)
        assert (await (await context.request.get(local+'/_offline/snapshot')).json())['monitoring']
        await phone.reload()
        await phone.wait_for_url(lan+'/connect')
        assert (await phone.request.get(lan+'/connection/status')).status==403
        await desktop.get_by_role('button',name='生成新配对码').click()
        await desktop.wait_for_function('!document.querySelector("#generate").disabled')
        expired = (await (await desktop.request.get(local+'/connection/status')).json())['pairing']['code']
        await desktop.request.post(local+'/_offline/expire_connection_code')
        await phone.locator('#code').fill(expired)
        await phone.get_by_text('配对码已过期，请在电脑重新生成',exact=True).wait_for()
        await phone.screenshot(path=str(shots/'pairing_expired.png'))
        # 限次与冷却在真实手机表单可见；不把生成码或会话写入日志/URL。
        await desktop.get_by_role('button',name='生成新配对码').click()
        await desktop.wait_for_function('!document.querySelector("#generate").disabled')
        latest = (await (await desktop.request.get(local+'/connection/status')).json())['pairing']['code']
        wrong = '000000' if latest!='000000' else '999999'
        for _ in range(5):
            await phone.locator('#code').fill(wrong)
            await phone.wait_for_timeout(150)
        await phone.get_by_role('button',name='请等待',exact=False).wait_for()
        await phone.screenshot(path=str(shots/'pairing_cooldown.png'))
        # 原桌面任务仍在，可由主机正常停止。
        await desktop.goto(local)
        await desktop.get_by_role('button',name='停止监测',exact=True).click()
        await desktop.wait_for_function("!Array.from(document.querySelectorAll('button')).find(b=>b.innerText.includes('开始抢场')).disabled")
        await desktop.wait_for_function('document.querySelectorAll(".q-notification").length===0')
        for w,h in ((1440,900),(1920,1080)):
            await desktop.set_viewport_size({'width':w,'height':h})
            await desktop.wait_for_timeout(500)
            await desktop.screenshot(path=str(shots/f'desktop_paired_{w}.png'))
        assert not errors,errors
        await browser.close()
        print(json.dumps({'connection_ui':'passed','actual_private_ip':True,'pairing_revoke_refresh_reconnect':True,
                          'background_task_preserved':True,'screenshots':str(shots)},ensure_ascii=False))


def main():
    root = Path(__file__).resolve().parents[1]
    ips = lan_ipv4()
    if not ips: raise RuntimeError('没有可测试私网IPv4；不能声称局域网验收通过')
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    with TemporaryDirectory(dir=root/'tests') as folder:
        env = {**os.environ,'SZU_OFFLINE_CONNECTIONS':'1','SZU_LAN_ACCESS':'true','SZU_MDNS':'false',
               'SZU_REMOTE_MODE':'off','SZU_REMOTE_URL':'','SZU_TAILSCALE_USERS':'','SZU_PAIRING_DIGITS':'6'}
        process = subprocess.Popen([sys.executable,'-u',str(root/'tests/offline_ui_server.py'),str(port),folder],env=env,
            stdout=subprocess.PIPE,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        lines = deque(maxlen=50)
        reader = threading.Thread(target=lambda: [lines.append(line.decode(errors='replace')) for line in process.stdout],daemon=True)
        reader.start()
        try:
            for _ in range(150):
                if process.poll() is not None: raise RuntimeError(''.join(lines))
                try:
                    with urlopen(f'http://127.0.0.1:{port}',timeout=.3): break
                except OSError:
                    import time
                    time.sleep(.1)
            opener=build_opener(ProxyHandler({}))
            ip = next((v for v in ips if reachable(opener,v,port)),None)
            if not ip: raise RuntimeError('无法访问本机私网入口；不能声称真实LAN测试通过')
            asyncio.run(exercise(port,ip))
        except Exception:
            print(''.join(lines),file=sys.stderr)
            raise
        finally:
            try:
                with urlopen(f'http://127.0.0.1:{port}/_offline/shutdown',timeout=2): pass
                process.wait(timeout=10)
            except (OSError,subprocess.TimeoutExpired):
                process.terminate();process.wait(timeout=10)
            reader.join(timeout=1)


def reachable(opener,ip,port):
    try:
        with opener.open(f'http://{ip}:{port}/connect',timeout=1): return True
    except OSError: return False


if __name__=='__main__': main()
