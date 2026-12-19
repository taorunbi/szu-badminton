"""真实入口、门禁及Socket.IO联通验证；只复制代码，绝不复制.env或学校认证。"""
import asyncio
import os
import shutil
import socket
import subprocess
import time
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from playwright.async_api import async_playwright


async def browser_check(base):
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel='msedge' if os.name=='nt' else None,headless=True)
        context = await browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True)
        await context.route('**/*',lambda r:r.continue_() if r.request.url.startswith(base) else r.abort())
        page = await context.new_page()
        errors = []
        page.on('pageerror',lambda e:errors.append(str(e)))
        await page.goto(base)
        await page.wait_for_function('window.socket?.connected && !document.body.classList.contains("szu-offline")')
        await page.wait_for_function('window.socket?.io.engine.transport.name === "websocket"')
        assert await page.get_by_role('button',name='开始抢场',exact=True).is_visible()
        assert (await page.request.get(base+'/manifest.webmanifest')).status == 200
        shots=Path(__file__).resolve().parents[2]/'outputs/v180_connections'
        shots.mkdir(parents=True,exist_ok=True)
        for w,h in ((375,812),(390,844),(430,932),(1440,900),(1920,1080)):
            await page.set_viewport_size({'width':w,'height':h})
            await page.wait_for_timeout(750)
            assert await page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            await page.get_by_role('button',name='学校账号登录',exact=True).wait_for()
            await page.screenshot(path=str(shots/f'actual_entry_{w}.png'),full_page=True)
        await page.reload()
        await page.wait_for_function('window.socket?.connected && !document.body.classList.contains("szu-offline")')
        assert not errors,errors
        await browser.close()


def main():
    root = Path(__file__).resolve().parents[1]
    with RetryingTemporaryDirectory(dir=root/'tests') as folder:
        temporary = Path(folder)
        shutil.copy2(root/'app.py',temporary/'app.py')
        for name in ('booking','config','ui','utils'):
            destination = temporary/name
            destination.mkdir()
            for code in (root/name).glob('*.py'): shutil.copy2(code,destination/code.name)
        shutil.copy2(root/'config/selectors.json',temporary/'config/selectors.json')
        shutil.copytree(root/'static',temporary/'static')
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            port = sock.getsockname()[1]
        env = {**os.environ,'SZU_UI_PORT':str(port),'SZU_LAN_ACCESS':'false','SZU_REMOTE_MODE':'off','SZU_REMOTE_URL':'','SZU_TAILSCALE_USERS':'','SZU_PAIRING_DIGITS':'6','SZU_MDNS':'false','SZU_USERNAME':'','SZU_PASSWORD':'','SZU_DISPLAY_NAME':'','PYTHONDONTWRITEBYTECODE':'1'}
        for key in ('SZU_UI_BOOTSTRAPPED','SZU_TLS_CERT','SZU_TLS_KEY','SZU_CONTROL_TOKEN'): env.pop(key,None)
        process = subprocess.Popen([sys.executable,str(root/'tests/offline_app_server.py'),folder],cwd=folder,env=env,
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        try:
            for _ in range(150):
                if process.poll() is not None: raise RuntimeError(f'真实入口提前退出：{process.returncode}')
                try:
                    with urlopen(f'http://127.0.0.1:{port}',timeout=.3): break
                except OSError:
                    import time
                    time.sleep(.1)
            asyncio.run(browser_check(f'http://127.0.0.1:{port}'))
            print('offline_entry_checks: passed (real app.py, HTTP gate, Socket.IO, reload, manifest)')
        finally:
            try:
                with urlopen(f'http://127.0.0.1:{port}/_entry_shutdown',timeout=2): pass
                process.wait(timeout=10)
            except (OSError,subprocess.TimeoutExpired):
                process.terminate()
                process.wait(timeout=10)


class RetryingTemporaryDirectory(TemporaryDirectory):
    # Windows进程退出后CWD句柄偶有短暂滞后；只重试本测试创建的临时目录。
    def cleanup(self):
        for attempt in range(8):
            try:return super().cleanup()
            except PermissionError:
                if attempt==7:raise
                time.sleep(.25)


if __name__=='__main__': main()
