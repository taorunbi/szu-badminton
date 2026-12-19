"""真实触控浏览器和双控制台联测，所有外部请求均阻断。"""
import json
from pathlib import Path
from playwright.async_api import async_playwright
import offline_ui_smoke as runner


async def exercise(port):
    base = f'http://127.0.0.1:{port}'
    shots = Path(__file__).resolve().parents[2]/'outputs'/'v160_checks'
    shots.mkdir(parents=True,exist_ok=True)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True,channel='msedge' if runner.os.name=='nt' else None)
        mobile = await browser.new_context(viewport={'width':390,'height':844},is_mobile=True,has_touch=True,device_scale_factor=1)
        await mobile.route('**/*',lambda r:r.continue_() if r.request.url.startswith(base) else r.abort())
        page = await mobile.new_page()
        await page.goto(base)
        manifest = await page.request.get(base+'/manifest.webmanifest')
        assert manifest.status == 200
        assert (await manifest.json())['display'] == 'standalone'
        await page.wait_for_function('navigator.serviceWorker.controller !== null')
        async def shot(name,full=False):
            await page.wait_for_timeout(600)  # 等待同一轮状态广播的通知真正挂载，避免提前抓取中间帧。
            await page.wait_for_function('(window.szuToasts || []).length===0')
            await page.wait_for_function('document.querySelectorAll(".q-notification").length===0')
            await page.evaluate("() => Promise.all(document.getAnimations().filter(a=>a.effect?.getTiming().iterations!==Infinity).map(a=>a.finished.catch(()=>{})))")
            await page.evaluate('scrollTo(0,0)')
            await page.screenshot(path=str(shots/name),full_page=full)
        await page.locator('.mobile-nav').wait_for(timeout=3000)
        await page.wait_for_function('window.socket?.connected && Number.isInteger(window.szuPreferenceRevision)')
        assert await page.get_by_role('button',name='开始抢场',exact=True).is_visible()
        await page.get_by_placeholder('请填写与校园账号一致的真实姓名').fill('离线测试')
        await page.wait_for_timeout(150)
        assert (await (await page.request.get(base+'/_offline/preferences')).json()).get('booking_settings',{}).get('display_name') == '离线测试', '姓名必须实际保存'
        assert '未启动' in await page.locator('.summary-row').inner_text(), '保存配置不应把未启动任务显示为已停止'
        for w,h in [(375,812),(390,844),(430,932)]:
            await page.set_viewport_size({'width':w,'height':h})
            await page.wait_for_timeout(250)
            assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            nav = await page.locator('.mobile-nav').bounding_box()
            action = await page.locator('.actions').bounding_box()
            assert action['y']+action['height'] <= nav['y']+1
            await shot(f'mobile_booking_{w}.png')
        for w,h in [(844,390),(768,1024)]:
            await page.set_viewport_size({'width':w,'height':h})
            await page.wait_for_timeout(250)
            assert await page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert await page.get_by_role('button',name='开始抢场',exact=True).is_visible()
            await shot(f'landscape_tablet_{w}.png',full=True)
        await page.set_viewport_size({'width':430,'height':932})
        await page.locator('.mobile-nav').get_by_role('button',name='场地',exact=True).click()
        await page.locator('.mobile-court-page .court-chip').first.wait_for()
        await page.locator('.mobile-court-page .court-chip').filter(has_text='B6').tap()
        await page.get_by_role('dialog').get_by_role('button',name='禁止预约',exact=True).click()
        await page.get_by_role('dialog').wait_for(state='hidden')
        prefs = (await (await page.request.get(base+'/_offline/preferences')).json())['court_groups']
        assert prefs['excluded'] == ['B6']
        await shot('mobile_courts_430.png')
        await page.locator('.court-group-excluded .court-chip').scroll_into_view_if_needed()
        await page.evaluate('window.scrollTo(0,document.documentElement.scrollHeight)')
        await page.wait_for_timeout(150)
        excluded_bounds = await page.locator('.court-group-excluded .court-chip').bounding_box()
        nav_bounds = await page.locator('.mobile-nav').bounding_box()
        assert excluded_bounds['y']+excluded_bounds['height'] < nav_bounds['y'], '禁止预约场地不能被底部导航遮挡'
        await page.screenshot(path=str(shots/'mobile_courts_bottom_430.png'))
        await page.locator('.mobile-court-page .court-chip').filter(has_text='B6').tap()
        await page.get_by_role('dialog').get_by_role('button',name='最高优先',exact=True).click()
        await page.get_by_role('dialog').wait_for(state='hidden')
        assert (await (await page.request.get(base+'/_offline/preferences')).json())['court_groups']['excluded'] == []
        # 使用浏览器真正的touch事件，长按后在最高组内排序，不伪造sortend。
        chip = page.locator('.mobile-court-page .court-chip').filter(has_text='B7')
        handle = chip.locator('.drag-handle').first
        await handle.scroll_into_view_if_needed()
        a = await handle.bounding_box()
        b = await page.locator('.mobile-court-page .court-chip').filter(has_text='C6').bounding_box()
        cdp = await mobile.new_cdp_session(page)
        async def touch(kind,x=None,y=None):
            await cdp.send('Input.dispatchTouchEvent',{'type':kind,'touchPoints':[] if kind=='touchEnd' else [{'x':x,'y':y}]})
        x,y = a['x']+a['width']/2,a['y']+a['height']/2
        await touch('touchStart',x,y)
        await page.wait_for_timeout(300)
        for step in range(1,13):
            await touch('touchMove',x+(b['x']+b['width']-5-x)*step/12,y)
            await page.wait_for_timeout(25)
        await touch('touchEnd')
        await page.wait_for_timeout(400)
        high = (await (await page.request.get(base+'/_offline/preferences')).json())['court_groups']['high']
        assert high.index('B7') > high.index('C6'), high
        desktop = await browser.new_page(viewport={'width':1440,'height':900})
        await desktop.route('**/*',lambda r:r.continue_() if r.request.url.startswith(base) else r.abort())
        await desktop.goto(base)
        await desktop.wait_for_function('window.socket?.connected && !document.body.classList.contains("szu-offline")')
        assert await desktop.get_by_placeholder('请填写与校园账号一致的真实姓名').input_value() == '离线测试'
        await page.locator('.mobile-nav').get_by_role('button',name='预约',exact=True).click()
        stale_revision = await page.evaluate('window.szuPreferenceRevision ?? 0')
        await desktop.get_by_placeholder('请填写与校园账号一致的真实姓名').fill('桌面最新设置')
        await page.wait_for_function("Array.from(document.querySelectorAll('input')).some(e=>e.value==='桌面最新设置')")
        # 模拟旧控件事件在网络中途到达：携带的修订号不能升级为另一设备的新版本。
        await page.evaluate('(revision)=>window.szuPreferenceRevision=revision',stale_revision)
        await page.get_by_placeholder('请填写与校园账号一致的真实姓名').fill('过期修改')
        await page.wait_for_timeout(250)
        assert (await (await page.request.get(base+'/_offline/preferences')).json())['booking_settings']['display_name'] == '桌面最新设置'
        # 同一设备的快速连续键入不应自冲突丢字符。
        await page.get_by_placeholder('请填写与校园账号一致的真实姓名').fill('')
        await page.get_by_placeholder('请填写与校园账号一致的真实姓名').press_sequentially('Rapidtyping',delay=0)
        await page.wait_for_timeout(300)
        assert (await (await page.request.get(base+'/_offline/preferences')).json())['booking_settings']['display_name'] == 'Rapidtyping'
        await page.locator('.mobile-nav').get_by_role('button',name='预约',exact=True).click()
        await page.locator('.q-field').filter(has_text='运行模式').click()
        await page.get_by_role('option',name='持续捡漏',exact=True).click()
        await page.locator('.q-field').filter(has_text='捡漏持续监测时长').click()
        await page.get_by_role('option',name='240 分钟',exact=True).click()
        await desktop.wait_for_function("document.body.innerText.includes('240 分钟')")
        await page.get_by_role('button',name='开始抢场',exact=True).click()
        confirm = await page.get_by_role('button',name='确认启动',exact=True).element_handle()
        # 保留已打开的预览弹窗断线：离线点击不能被Socket.IO缓存成重连后的启动。
        await page.evaluate('window.socket.disconnect()')
        await page.locator('.connection-banner[data-offline=true]').wait_for()
        await confirm.evaluate('el=>el.click()')
        await page.evaluate('window.socket.io.opts.query.next_message_id=window.nextMessageId;window.socket.connect()')
        await page.wait_for_function('window.socket.connected === true')
        await page.wait_for_timeout(300)
        assert (await (await page.request.get(base+'/_offline/snapshot')).json()).get('records') is None, '离线点击不得在重连后启动任务'
        await page.get_by_role('button',name='确认启动',exact=True).click()
        await desktop.locator('.payment-order').wait_for()
        assert await desktop.get_by_role('button',name='开始抢场',exact=True).is_disabled()
        await page.locator('.mobile-nav').get_by_role('button',name='记录',exact=True).click()
        await page.locator('.payment-order').wait_for()
        assert '1 / 2' in await page.locator('.result-progress').inner_text()
        await shot('mobile_partial_430.png')
        await page.request.post(base+'/_offline/toasts?count=4')
        await page.wait_for_function('(window.szuToasts || []).length===1')
        await page.wait_for_timeout(250)
        bounds = await page.locator('.szu-toast').bounding_box()
        nav_bounds = await page.locator('.mobile-nav').bounding_box()
        assert bounds and bounds['x']>=0 and bounds['x']+bounds['width']<=430 and bounds['y']+bounds['height']<nav_bounds['y']
        await page.screenshot(path=str(shots/'mobile_toast_430.png'))
        await page.locator('.szu-toast').get_by_role('button',name='✕ 关闭').click()
        await page.wait_for_function('(window.szuToasts || []).length===0')
        await page.request.post(base+'/_offline/toasts?count=1')
        await page.wait_for_function('(window.szuToasts || []).length===1')
        await page.wait_for_function('(window.szuToasts || []).length===0',timeout=7500)
        assert '1 / 2' in await page.locator('.result-progress').inner_text()
        # 秒级倒计时只改文字，不能移除核验按钮或丢失键盘焦点。
        button = await page.locator('.payment-order button').first.element_handle()
        await button.focus()
        await page.wait_for_timeout(1400)
        assert await button.evaluate('el=>el.isConnected && document.activeElement===el')
        for scenario,name in [('two_pending','mobile_two_pending_430.png'),('two_paid','mobile_paid_430.png')]:
            await page.request.post(base+'/_offline/scenario/'+scenario)
            await page.locator('.result-success').nth(1).wait_for()
            if scenario=='two_paid': await page.locator('.payment-order-paid').nth(1).wait_for()
            await shot(name)
        await page.request.post(base+'/_offline/login_wait/true')
        await page.locator('.mobile-nav').get_by_role('button',name='预约',exact=True).click()
        await page.get_by_text('等待重新登录',exact=True).first.wait_for()
        await shot('mobile_login_430.png')
        await page.request.post(base+'/_offline/login_wait/false')
        # 离线时不能把被冻结的旧快照当作实时状态；SW只缓存离线提示页。
        await mobile.set_offline(True)
        await page.locator('.connection-banner[data-offline=true]').wait_for()
        await page.reload()
        await page.get_by_text('暂时无法连接 Windows 主机',exact=True).wait_for()
        await page.screenshot(path=str(shots/'mobile_offline_430.png'))
        await mobile.set_offline(False)
        await page.reload()
        await page.locator('.mobile-nav').wait_for()
        assert await page.evaluate("async () => { const c=await caches.open('szu-offline-v116');return (await c.keys()).map(r=>new URL(r.url).pathname).join(','); }") == '/pwa/offline.html'
        await page.reload()
        await page.locator('.mobile-nav').wait_for()
        assert await page.get_by_role('button',name='开始抢场',exact=True).is_disabled()
        await page.close()
        assert await desktop.get_by_role('button',name='停止监测',exact=True).is_enabled()
        await desktop.get_by_role('button',name='停止监测',exact=True).click()
        await browser.close()
        print(json.dumps({'mobile_checks':'passed','touch_click_move':True,'multi_device_sync':True,'background_survives_close':True}))


if __name__ == '__main__':
    runner.exercise = exercise
    runner.main()
