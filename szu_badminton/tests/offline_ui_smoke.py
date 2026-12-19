"""真实浏览器离线冒烟：拖拽、预览、部分成功、停止、支付与弹窗。"""
import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.async_api import async_playwright


async def exercise(port: int):
    base = f'http://127.0.0.1:{port}'
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, channel='msedge' if os.name == 'nt' else None)
        page = await browser.new_page(viewport={'width': 1440, 'height': 1000})
        # 禁止所有外部网络，测试仅能访问自己启动的本地服务。
        await page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        await page.goto(base)
        await page.get_by_role('button',name='管理场地',exact=True).click()
        await page.get_by_role('dialog').evaluate("el => Promise.all(el.getAnimations({subtree:true}).map(a => a.finished.catch(()=>{})))")
        await page.get_by_text('禁止预约', exact=True).wait_for()
        chip = page.locator('.court-chip').filter(has_text='B6').first
        tracks = page.locator('.priority-track')
        await chip.scroll_into_view_if_needed()
        await tracks.nth(3).scroll_into_view_if_needed()
        source, target = await chip.locator('.drag-handle').first.bounding_box(), await tracks.nth(3).bounding_box()
        await page.mouse.move(source['x'] + source['width']/2, source['y'] + source['height']/2)
        await page.mouse.down()
        await page.mouse.move(target['x'] + 65, target['y'] + 25, steps=25)
        await page.wait_for_timeout(350)
        await page.mouse.up()
        for _ in range(20):
            saved = await (await page.request.get(base + '/_offline/preferences')).json()
            if 'B6' in saved.get('court_groups', {}).get('excluded', []): break
            await page.wait_for_timeout(100)
        if 'B6' not in saved.get('court_groups',{}).get('excluded',[]):
            debug = Path(__file__).resolve().parents[2] / 'outputs' / 'v140_lifecycle'
            debug.mkdir(parents=True,exist_ok=True)
            await page.screenshot(path=str(debug/'drag_failure.png'), full_page=True)
        assert 'B6' in saved.get('court_groups',{}).get('excluded',[]), saved
        await page.reload()
        await page.get_by_role('button',name='管理场地',exact=True).click()
        await page.locator('.priority-track').nth(3).get_by_text('B6', exact=True).wait_for()
        await page.get_by_role('button',name='完成',exact=True).click()
        second_page = await browser.new_page()
        await second_page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
        await second_page.goto(base)
        await second_page.get_by_placeholder('请填写与校园账号一致的真实姓名').wait_for()
        await page.get_by_placeholder('请填写与校园账号一致的真实姓名').fill('离线测试')
        await page.get_by_role('button', name='开始抢场', exact=True).click()
        await page.get_by_text('预约方案预览', exact=True).wait_for()
        assert 'B6' in await page.get_by_role('dialog').inner_text()
        await page.get_by_role('button', name='确认启动', exact=True).click()
        await page.get_by_text('尚未抢到的场次', exact=True).wait_for()
        await page.get_by_text('正在寻找可预约场地', exact=True).wait_for()
        await second_page.get_by_text('尚未抢到的场次', exact=True).wait_for()
        assert await second_page.get_by_placeholder('请填写与校园账号一致的真实姓名').input_value() == '离线测试'
        assert await second_page.get_by_role('button', name='开始抢场', exact=True).is_disabled()
        await second_page.close()
        # 刷新必须接回原任务，配置仍锁定，订单/进度仍保留。
        await page.reload()
        await page.get_by_text('尚未抢到的场次', exact=True).wait_for()
        assert await page.get_by_role('button', name='开始抢场', exact=True).is_disabled()
        countdown = page.locator('.payment-order').get_by_text(re.compile(r'^\d{2}:\d{2}$'))
        before_reconnect = await countdown.inner_text()
        await page.evaluate('window.socket.disconnect()')
        await page.wait_for_timeout(700)
        await page.evaluate('window.socket.io.opts.query.next_message_id = window.nextMessageId; window.socket.connect()')
        await page.wait_for_timeout(2200)
        assert await countdown.inner_text() != before_reconnect, '重连后倒计时未继续刷新'
        assert await page.get_by_placeholder('请填写与校园账号一致的真实姓名').input_value() == '离线测试'
        # 关闭控制台页签再打开仍复用同一后台任务。
        await page.close()
        page = await browser.new_page(viewport={'width': 1440, 'height': 1000})
        await page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
        page.on('pageerror', lambda error: errors.append(str(error)))
        await page.goto(base)
        await page.get_by_text('尚未抢到的场次', exact=True).wait_for()
        assert await page.get_by_role('button', name='开始抢场', exact=True).is_disabled()
        await page.request.post(base + '/_offline/status/已支付')
        await page.get_by_text('支付已完成', exact=True).wait_for()
        await page.request.post(base + '/_offline/status/取消预约')
        await page.get_by_text('15 秒内未选择将默认为“否”，不会自动把刚取消的场地抢回。', exact=True).wait_for()
        await page.get_by_role('dialog').wait_for(state='hidden', timeout=18000)
        # 同一订单重复回调不能再次打开弹窗。
        await page.request.post(base + '/_offline/status/取消预约')
        await page.wait_for_timeout(500)
        assert not await page.get_by_role('dialog').is_visible()
        await page.request.post(base + '/_offline/status/已支付')
        await page.get_by_text('支付已完成', exact=True).wait_for()
        await page.get_by_role('button', name='停止监测', exact=True).click()
        await page.get_by_text('已预约一个时段，监测已停止', exact=True).first.wait_for()
        await page.get_by_role('button', name='开始抢场', exact=True).wait_for()
        assert await page.get_by_role('button', name='开始抢场', exact=True).is_enabled()
        await page.request.post(base + '/_offline/status/未支付')
        await page.locator('.payment-order').wait_for()
        await page.request.post(base + '/_offline/status/已支付')
        await page.get_by_text('支付已完成', exact=True).wait_for()
        assert '仍在持续监测' not in await page.locator('body').inner_text()
        assert not errors, errors
        shots = Path(__file__).resolve().parents[2] / 'outputs' / 'v160_lifecycle'
        shots.mkdir(parents=True, exist_ok=True)
        await page.mouse.move(0,0)  # 鼠标停在通知上时，Quasar会暂停通知自动收起计时。
        await page.wait_for_function("document.querySelectorAll('.q-notification').length === 0", timeout=8000)
        await page.screenshot(path=str(shots / 'desktop.png'), full_page=True)
        await page.set_viewport_size({'width': 390, 'height': 844})
        # 无横向溢出还不够：日期和两个时间选择器不能被压缩到不可操作。
        field_bounds = await page.locator('.q-field').evaluate_all("elements => elements.map(e => ({text:e.innerText, width:e.getBoundingClientRect().width}))")
        for label in ('运行模式', '预约日期', '时间段一', '时间段二'):
            matches = [field for field in field_bounds if label in field['text']]
            assert matches and matches[0]['width'] >= 110, f'窄屏选择器被压缩：{label} {matches}'
        await page.screenshot(path=str(shots / 'mobile.png'), full_page=True)
        assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth'), '窄屏横向溢出'
        print(json.dumps({'ui_smoke': 'passed', 'drag_exclusion': True, 'persistence': True, 'refresh_running': True, 'close_reopen_running': True,
                          'partial_result': True, 'payment_update': True,
                          '15_second_close_and_dedup': True, 'stop_copy': True}, ensure_ascii=False))
        await browser.close()


def main():
    root = Path(__file__).resolve().parents[1]
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        port = sock.getsockname()[1]
    with TemporaryDirectory(dir=root / 'tests') as folder:
        process = subprocess.Popen([sys.executable, '-u', str(root / 'tests/offline_ui_server.py'), str(port), folder],
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0)
        server_errors = deque(maxlen=100)
        def drain_errors():
            for line in process.stdout:
                server_errors.append(line.decode(errors='replace'))
        reader = threading.Thread(target=drain_errors, daemon=True)
        reader.start()
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError(''.join(server_errors))
                try:
                    with urlopen(f'http://127.0.0.1:{port}', timeout=.3): break
                except OSError:
                    import time
                    time.sleep(.1)
            asyncio.run(exercise(port))
        except Exception:
            print(''.join(server_errors), file=sys.stderr)
            raise
        finally:
            try:
                with urlopen(f'http://127.0.0.1:{port}/_offline/shutdown',timeout=2): pass
                process.wait(timeout=10)
            except (OSError,subprocess.TimeoutExpired):
                process.terminate()
                process.wait(timeout=10)
            reader.join(timeout=1)


if __name__ == '__main__': main()
