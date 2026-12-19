"""桌面端真实浏览器验收；学校引擎由本地测试服务器替代，外网全部阻断。"""
import json
import re
from pathlib import Path

from playwright.async_api import async_playwright
import offline_ui_smoke as runner
from ui.main import APP_VERSION


async def exercise(port):
    base = f'http://127.0.0.1:{port}'
    shots = Path(__file__).resolve().parents[2] / 'outputs' / 'v160_desktop'
    shots.mkdir(parents=True, exist_ok=True)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, channel='msedge' if runner.os.name == 'nt' else None)
        page = await browser.new_page(viewport={'width':1440, 'height':900})
        await page.route('**/*', lambda route: route.continue_() if route.request.url.startswith(base) else route.abort())
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        await page.goto(base)
        await page.get_by_role('button', name='开始抢场', exact=True).wait_for()
        # 首屏验收：实际尺寸/位置，而不是只检查DOM存在。
        for resolution in [(1440,900), (1920,1080)]:
            await page.set_viewport_size({'width':resolution[0], 'height':resolution[1]})
            await page.wait_for_timeout(250)
            for label in ('开始抢场','停止监测'):
                bounds = await page.get_by_role('button', name=label, exact=True).bounding_box()
                assert bounds and bounds['y']+bounds['height'] <= resolution[1], f'{resolution} 首屏无法操作：{label} {bounds}'
            for label in ('运行模式','预约日期','时间段一','时间段二'):
                fields = page.locator('.q-field').filter(has_text=label)
                bounds = await fields.first.bounding_box()
                assert bounds and bounds['width'] >= 130 and bounds['y']+bounds['height'] < resolution[1], label
            assert await page.get_by_text('暂无运行记录', exact=True).is_visible()
            assert not await page.locator('.priority-track').first.is_visible()
            assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            await page.screenshot(path=str(shots/f'empty_{resolution[0]}.png'), full_page=True)

        await page.set_viewport_size({'width':1440, 'height':900})
        name = page.get_by_placeholder('请填写与校园账号一致的真实姓名')
        await name.fill('离线测试')
        await name.blur()
        await page.locator('.name-warning').wait_for(state='hidden',timeout=2500)
        await page.get_by_role('button', name='管理场地', exact=True).click()
        await page.get_by_role('dialog').wait_for()
        await page.get_by_role('dialog').evaluate("el => Promise.all(el.getAnimations({subtree:true}).map(a => a.finished.catch(()=>{})))")
        await page.wait_for_function("document.querySelector('.q-dialog .q-card')?.getBoundingClientRect().width >= 975")
        await page.screenshot(path=str(shots/'manager_before.png'),full_page=True)
        tracks = page.locator('.priority-track')

        async def drag(court, target_index, x_offset=25):
            source = await page.locator('.court-chip').filter(has_text=court).locator('.drag-handle').first.bounding_box()
            target = await tracks.nth(target_index).bounding_box()
            await page.mouse.move(source['x']+source['width']/2,source['y']+source['height']/2)
            await page.mouse.down()
            await page.mouse.move(source['x']+source['width']/2+12,source['y']+source['height']/2+12,steps=3)
            await page.wait_for_timeout(150)
            await page.mouse.move(target['x']+x_offset,target['y']+20,steps=30)
            await page.wait_for_timeout(350)
            await page.mouse.up()
            await page.wait_for_timeout(400)

        await drag('B6',3)
        await page.screenshot(path=str(shots/'manager_after.png'),full_page=True)
        saved = await (await page.request.get(base+'/_offline/preferences')).json()
        assert saved['court_groups']['excluded'] == ['B6']
        assert await page.get_by_text('B6 已调整为禁止预约',exact=True).is_visible()
        await page.screenshot(path=str(shots/'court_manager.png'), full_page=True)
        await drag('B6',0)
        saved = await (await page.request.get(base+'/_offline/preferences')).json()
        assert not saved['court_groups']['excluded'] and 'B6' in saved['court_groups']['high']
        await page.get_by_role('button',name='完成',exact=True).click()
        summary_styles = await page.locator('.court-summary .q-badge').evaluate_all("es => es.map(e=>({color:getComputedStyle(e).color,background:getComputedStyle(e).backgroundColor}))")
        assert summary_styles[0]['background'] == 'rgb(240, 253, 250)', summary_styles
        assert summary_styles[0]['color'] == 'rgb(17, 94, 89)', summary_styles
        await page.get_by_role('dialog').wait_for(state='hidden')
        await page.get_by_role('button',name='管理场地',exact=True).click()
        await page.wait_for_function("document.querySelector('.q-dialog .q-card')?.getBoundingClientRect().width >= 975")
        # 同组排序仍实际保存，不把排序误报成跨组优先级改变。
        await drag('D7',0)
        saved = await (await page.request.get(base+'/_offline/preferences')).json()
        assert saved['court_groups']['high'][0] == 'D7'
        assert await page.get_by_text('场地顺序已更新',exact=True).is_visible()
        await page.request.post(base+'/_offline/fail_save')
        await drag('B7',3)
        await page.get_by_text('场地调整未保存；设置可能已被其他设备更新，请重试或检查目录写入权限',exact=True).wait_for()
        assert 'B7' in await tracks.nth(0).inner_text()
        assert 'B7' not in await tracks.nth(3).inner_text()
        assert (await (await page.request.get(base+'/_offline/preferences')).json()) == saved
        # 空优先级组仍有落点和明确提示，可以拖回恢复。
        for court in saved['court_groups']['high']:
            await drag(court,2)
        assert await page.get_by_text('此组暂无场地，可从其他组拖入',exact=True).first.is_visible()
        for court in reversed(saved['court_groups']['high']):
            await drag(court,0)
        await page.get_by_role('button',name='完成',exact=True).click()
        await page.reload()
        assert await name.input_value() == '离线测试'
        await page.request.post(base+'/_offline/preparation/hold')
        await page.get_by_role('button',name='开始抢场',exact=True).click()
        await page.get_by_role('button',name='确认启动',exact=True).click()
        await page.get_by_text('抢场任务已准备就绪',exact=True).wait_for()
        assert not any('待启动' in text for text in await page.locator('.result-slot').all_text_contents()), '已运行任务的结果不能仍写待启动'
        assert '启动后，预约进度将在这里更新。' not in await page.locator('body').inner_text(), '等待放场空态仍被误报为待启动'
        await page.get_by_text('等待放场',exact=True).first.wait_for()
        await page.screenshot(path=str(shots/'waiting_1440.png'),full_page=True)
        await page.request.post(base+'/_offline/preparation/release')
        await page.get_by_text('尚未抢到的场次',exact=True).wait_for()
        assert await page.get_by_role('button',name='开始抢场',exact=True).is_disabled()
        timer = page.locator('.payment-order').get_by_text(re.compile(r'^\d{2}:\d{2}$'))
        before = await timer.inner_text()
        await page.wait_for_timeout(2100)
        assert await timer.inner_text() != before
        await page.get_by_role('button',name='我已支付，重新核验',exact=True).click()
        await page.get_by_text('学校系统当前仍显示“未支付”，状态未改为已支付',exact=True).wait_for()
        await page.request.post(base+'/_offline/logs')
        await page.wait_for_timeout(300)
        assert await page.locator('.recent-log-line').count() == 4
        await page.get_by_text('查看完整日志',exact=True).click()
        assert '离线事件 1' in await page.locator('.full-log').inner_text()
        await page.get_by_text('查看完整日志',exact=True).click()
        await page.reload()
        await page.get_by_text('尚未抢到的场次',exact=True).wait_for()
        assert await page.get_by_role('button',name='开始抢场',exact=True).is_disabled()
        for resolution in [(1440,900),(1920,1080)]:
            await page.set_viewport_size({'width':resolution[0],'height':resolution[1]})
            await page.evaluate('window.scrollTo(0,0)')
            await page.wait_for_timeout(250)
            assert await page.evaluate('window.scrollY') == 0
            for label in ('开始抢场','停止监测'):
                bounds = await page.get_by_role('button',name=label,exact=True).bounding_box()
                assert bounds and bounds['y']+bounds['height'] <= resolution[1], bounds
            await page.screenshot(path=str(shots/f'running_{resolution[0]}.png'),full_page=True)
            await page.screenshot(path=str(shots/f'desktop_{resolution[0]}.png'),full_page=False)
        await page.request.post(base+'/_offline/scenario/two_pending')
        await page.locator('.payment-order').nth(1).wait_for()
        await page.screenshot(path=str(shots/'two_pending_1920.png'),full_page=True)
        await page.request.post(base+'/_offline/scenario/expired_pending')
        await page.get_by_text('支付时限已到，等待学校核验',exact=True).wait_for()
        assert '订单已释放' not in await page.locator('body').inner_text()
        await page.screenshot(path=str(shots/'deadline_1920.png'),full_page=True)
        await page.request.post(base+'/_offline/scenario/two_paid')
        await page.locator('.payment-order-paid').nth(1).wait_for()
        assert await page.locator('.payment-order-paid').count() == 2
        assert await page.locator('.payment-order').count() == 0
        await page.get_by_text('支付已完成，订单状态继续在后台同步。',exact=True).wait_for()
        await page.screenshot(path=str(shots/'paid_1920.png'),full_page=True)
        await page.get_by_role('button',name='停止监测',exact=True).click()
        await page.wait_for_function("!Array.from(document.querySelectorAll('button')).find(b=>b.innerText.includes('开始抢场')).disabled")
        await page.request.post(base+'/_offline/scenario/released')
        await page.get_by_text('已释放',exact=True).wait_for()
        assert await page.locator('.result-slot').count() == 2, '已结束的历史订单不应重复占用目标时段结果卡'
        await page.locator('.payment-order-paid').first.wait_for(state='hidden')
        assert not await page.locator('.payment-order').count()
        await page.request.post(base+'/_offline/reset_logs')
        await page.get_by_text('暂无运行记录',exact=True).wait_for(timeout=3000)
        await page.evaluate('window.socket.disconnect()')
        await page.wait_for_timeout(700)
        await page.request.post(base+'/_offline/reset_logs')
        # 手动断线不会触发 Socket.IO 的 reconnect_attempt；模拟正常重连同步消息游标。
        await page.evaluate('window.socket.io.opts.query.next_message_id = window.nextMessageId; window.socket.connect()')
        await page.wait_for_function('window.socket.connected === true')
        await page.get_by_text('暂无运行记录',exact=True).wait_for()
        assert not await page.locator('.recent-log-line').count()
        await page.locator('.hero button').click()
        await page.get_by_role('dialog').wait_for()
        assert f'{APP_VERSION} · 本地端口 {port}' in await page.get_by_role('dialog').inner_text(),await page.get_by_role('dialog').inner_text()
        await page.get_by_text(f'{APP_VERSION} · 本地端口 {port}',exact=True).wait_for()
        await page.get_by_role('dialog').get_by_role('button',name='关闭',exact=True).click()
        await name.fill('   ')
        await page.locator('.name-warning').wait_for()
        await page.get_by_role('button',name='开始抢场',exact=True).click()
        assert not await page.get_by_role('dialog').is_visible(), '空姓名不应进入启动确认'
        await name.fill('离线测试')
        await page.locator('.q-field').filter(has_text='运行模式').click()
        await page.get_by_role('option',name='持续捡漏',exact=True).click()
        await page.locator('.q-field').filter(has_text='捡漏持续监测时长').wait_for()
        bounds = await page.get_by_role('button',name='开始抢场',exact=True).bounding_box()
        assert bounds['y']+bounds['height'] < 900, bounds
        await page.locator('.q-field').filter(has_text='时间段二').click()
        await page.get_by_role('option',name='不选择第二时间段',exact=True).click()
        await page.get_by_role('button',name='开始抢场',exact=True).click()
        await page.get_by_role('button',name='确认启动',exact=True).click()
        await page.locator('.payment-order').wait_for()
        assert await page.locator('.result-slot').count() == 1, '单时段不应保留虚假的第二目标'
        await page.get_by_role('button',name='停止监测',exact=True).click()
        await page.request.post(base+'/_offline/sync_stop')
        await page.get_by_text('自动同步已停止，当前为最后核验结果；请以学校系统为准。',exact=True).wait_for()
        assert await page.get_by_role('button',name='我已支付，重新核验',exact=True).is_visible()
        await page.request.post(base+'/_offline/logs?count=205')
        await page.get_by_text('查看完整日志',exact=True).click()
        await page.wait_for_function("document.querySelector('.full-log')?.getBoundingClientRect().height >= 220 && document.querySelector('.full-log')?.innerText.includes('离线事件 205')")
        # 折叠过渡期间 innerText 可能不含换行，直接读取实际日志条目。
        full_lines = await page.locator('.full-log .q-scrollarea__content > div').all_text_contents()
        assert len(full_lines) == 200 and full_lines[0].endswith('离线事件 6') and full_lines[-1].endswith('离线事件 205'), full_lines[:2]
        assert await page.locator('.recent-log-line').count() == 4
        await page.get_by_text('查看完整日志',exact=True).click()
        await page.screenshot(path=str(shots/'scavenge_single_1920.png'),full_page=True)
        assert not errors, errors
        print(json.dumps({'desktop_checks':'passed','resolutions':['1440x900','1920x1080'],'first_screen_controls':True,
            'drag_exclude_restore_sort':True,'config_refresh':True,'task_refresh':True,'log_expansion':True,
            'countdown_payment_states':True,'manual_verify_feedback':True,'screenshots':str(shots)},ensure_ascii=False))
        await browser.close()


if __name__ == '__main__':
    runner.exercise = exercise
    runner.main()
