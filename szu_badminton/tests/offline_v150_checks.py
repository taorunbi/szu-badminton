"""v1.15 真实桌面浏览器回归，仅访问隔离本地 NiceGUI 和合成订单。"""
import json
from pathlib import Path
from playwright.async_api import async_playwright
import offline_ui_smoke as runner


async def exercise(port):
    base = f'http://127.0.0.1:{port}'
    shots = Path(__file__).resolve().parents[2]/'outputs'/'v160_states'
    shots.mkdir(parents=True,exist_ok=True)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True,channel='msedge' if runner.os.name == 'nt' else None)
        page = await browser.new_page(viewport={'width':1440,'height':900})
        await page.route('**/*',lambda route:route.continue_() if route.request.url.startswith(base) else route.abort())
        errors = []
        page.on('pageerror',lambda e:errors.append(str(e)))
        async def aligned():
            left = await page.locator('.config-card').bounding_box()
            right = await page.locator('.primary-stack').bounding_box()
            last_card = await page.locator('.primary-stack>.card:visible').last.bounding_box()
            log = await page.locator('.log-card').bounding_box()
            assert abs(left['height']-right['height']) <= 2, '左右主区域应等高'
            assert abs(left['y']+left['height']-last_card['y']-last_card['height']) <= 2, '右侧实际卡片底部应与左栏对齐'
            assert log['y'] >= right['y']+right['height']+15, '日志不参与主区域等高'
        async def screenshot(name,include_toasts=False):
            # 等待真实 Vue/卡片过渡完成；不把动画中间帧当作最终布局。
            await page.evaluate("() => Promise.all(document.getAnimations().filter(a=>a.effect?.getTiming().iterations!==Infinity).map(a=>a.finished.catch(()=>{})))")
            await page.wait_for_function("!document.querySelector('.q-dialog__backdrop')")
            await page.wait_for_timeout(600)
            if not include_toasts:
                await page.wait_for_function('(window.szuToasts || []).length === 0')
                await page.wait_for_function('document.querySelectorAll(".q-notification").length===0')
            await page.screenshot(path=str(shots/name),full_page=False)
        await page.goto(base)
        await page.locator('.config-card').wait_for()
        await aligned()
        await page.get_by_placeholder('请填写与校园账号一致的真实姓名').fill('离线测试')
        await page.get_by_role('button',name='开始抢场',exact=True).click()
        assert '捡漏持续监测' not in await page.get_by_role('dialog').inner_text()
        await page.get_by_role('button',name='确认启动',exact=True).click()
        await page.locator('.payment-order').wait_for()
        await page.locator('.result-success').wait_for(timeout=2500)
        assert '1 / 2' in await page.locator('.result-progress').inner_text()
        assert 'B6' in await page.locator('.result-success .court-code').inner_text()
        assert '19:00-20:00' in await page.locator('.result-success .result-time').inner_text()
        assert 'B6' in await page.locator('.payment-order').inner_text()
        await page.wait_for_function("document.querySelector('.q-dialog') === null || document.querySelector('.q-dialog').getBoundingClientRect().height === 0")
        # 真正保留原 DOM 和焦点，不能通过每秒重建模拟局部更新。
        button = page.get_by_role('button',name='我已支付，重新核验',exact=True)
        await button.focus()
        await button.evaluate("el => { window.paymentButton=el; window.paymentOrder=el.closest('.payment-order'); }")
        clock_before = await page.locator('.payment-clock').inner_text()
        await page.wait_for_timeout(2200)
        assert await page.locator('.payment-clock').inner_text() != clock_before
        assert await button.evaluate('el => el === window.paymentButton && el.closest(".payment-order") === window.paymentOrder && document.activeElement === el')
        assert await page.locator('.q-field--disabled').first.evaluate('el=>getComputedStyle(el).opacity') == '1'
        for w,h in [(1440,900),(1920,1080)]:
            await page.set_viewport_size({'width':w,'height':h})
            await page.evaluate('window.scrollTo(0,0)')
            await page.wait_for_timeout(250)
            for text in ('开始抢场','停止监测'):
                bounds = await page.get_by_role('button',name=text,exact=True).bounding_box()
                assert bounds['y']+bounds['height'] <= h
            assert await page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
            await aligned()
            await page.wait_for_function('(window.szuToasts || []).length === 0')
            await screenshot(f'desktop_{w}.png')
        # 通知限制堆叠、手动关闭与5秒自动收起。
        await page.request.post(base+'/_offline/toasts?count=2')
        await page.get_by_text('离线通知 1',exact=True).wait_for()
        await page.wait_for_timeout(250)  # 旧通知的180ms退场完成后检查类型样式。
        await screenshot('toast_success_info_1920.png',include_toasts=True)
        assert await page.locator('.toast-positive').evaluate('e=>getComputedStyle(e).backgroundColor') == 'rgb(240, 253, 248)'
        assert await page.locator('.toast-info').evaluate('e=>getComputedStyle(e).backgroundColor') == 'rgb(240, 247, 251)'
        await page.request.post(base+'/_offline/toasts?count=4')
        await page.wait_for_timeout(600)
        assert await page.locator('.szu-toast').count() <= 2, {
            'texts':await page.locator('.szu-toast').evaluate_all("els=>els.map(e=>({text:e.innerText,classes:e.className,opacity:getComputedStyle(e).opacity,background:getComputedStyle(e).backgroundColor}))"),
            'active':await page.evaluate('(window.szuToasts || []).map(e=>e.key)'), 'errors':errors}
        assert await page.get_by_text('离线通知 4',exact=True).is_visible()
        assert await page.locator('.toast-negative').evaluate('e=>getComputedStyle(e).backgroundColor') == 'rgb(255, 243, 245)'
        await screenshot('toast_stack_1920.png',include_toasts=True)
        await page.locator('.szu-toast').first.get_by_role('button',name='关闭',exact=False).click()
        await page.mouse.move(0,0)
        await page.locator('.szu-toast').first.wait_for(state='hidden',timeout=6000)
        assert await page.locator('.result-success').is_visible(), 'Toast 消失不能删除预约结果'
        await page.request.post(base+'/_offline/login_wait/true')
        await page.get_by_text('等待重新登录',exact=True).first.wait_for()
        assert '查询与预约已暂停' in await page.locator('body').inner_text()
        original = (await (await page.request.get(base+'/_offline/snapshot')).json())['monitor_deadline_at']
        await page.reload()
        await page.get_by_text('等待重新登录',exact=True).first.wait_for()
        assert await page.get_by_role('button',name='开始抢场',exact=True).is_disabled()
        assert original == (await (await page.request.get(base+'/_offline/snapshot')).json())['monitor_deadline_at']
        assert '监测已停止' not in await page.locator('.result-slot').last.inner_text()
        await screenshot('waiting_login_1920.png')
        await page.request.post(base+'/_offline/login_wait/false')
        await page.request.post(base+'/_offline/scenario/two_pending')
        await page.locator('.result-success').nth(1).wait_for()
        assert '2 / 2' in await page.locator('.result-progress').inner_text()
        await aligned()
        await screenshot('two_pending_1920.png')
        await page.request.post(base+'/_offline/scenario/two_paid')
        await page.locator('.payment-order-paid').nth(1).wait_for()
        assert '正在监测放场' not in await page.locator('body').inner_text()
        assert '订单同步中' in await page.locator('.summary-row').inner_text()
        await aligned()
        await screenshot('paid_1920.png')
        await page.get_by_role('button',name='停止监测',exact=True).click()
        await page.get_by_role('button',name='开始抢场',exact=True).wait_for()
        await page.wait_for_function("!Array.from(document.querySelectorAll('button')).find(b=>b.innerText.includes('开始抢场')).disabled")
        await page.locator('.q-field').filter(has_text='运行模式').click()
        await page.get_by_role('option',name='持续捡漏',exact=True).click()
        await page.locator('.q-field').filter(has_text='捡漏持续监测时长').click()
        await page.get_by_role('option',name='240 分钟',exact=True).click()
        await page.wait_for_timeout(200)
        prefs = await (await page.request.get(base+'/_offline/preferences')).json()
        assert prefs['booking_settings']['monitor_duration_seconds'] == 14400
        await page.reload()
        assert '240 分钟' in await page.locator('.q-field').filter(has_text='捡漏持续监测时长').inner_text()
        await page.get_by_role('button',name='开始抢场',exact=True).click()
        await page.get_by_role('dialog').get_by_text('捡漏持续监测：240 分钟',exact=False).wait_for()
        await page.get_by_role('button',name='确认启动',exact=True).click()
        await page.locator('.payment-order').wait_for()
        original = (await (await page.request.get(base+'/_offline/snapshot')).json())['monitor_deadline_at']
        await page.reload()
        await page.locator('.payment-order').wait_for()
        assert original == (await (await page.request.get(base+'/_offline/snapshot')).json())['monitor_deadline_at']
        assert '剩余' in await page.locator('.summary-row').inner_text()
        await page.evaluate('window.scrollTo(0,0)')
        await screenshot('scavenge_240_1920.png')
        assert not errors,errors
        print(json.dumps({'v150_ui':'passed','toast_limit_manual_auto':True,'payment_dom_and_focus_stable':True,
            'session_refresh_deadline':True,'duration_240_saved':True,'resolutions':['1440x900','1920x1080']},ensure_ascii=False))
        await browser.close()


if __name__ == '__main__':
    runner.exercise = exercise
    runner.main()
