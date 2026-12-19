"""配对表单真实浏览器测试；所有请求均截获，不连接学校/公网。"""
import asyncio
import os
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.async_api import async_playwright
from ui.connection_pages import pairing_html,management_html


async def phone_checks(browser,shots):
    page=await browser.new_page(viewport={'width':390,'height':844})
    calls=[];reply={'ok':False,'message':'配对码错误，请重新输入','reason':'invalid_code'};available=False
    base='https://offline.ngrok-free.app'
    async def route(r):
        if r.request.url.endswith('/connect/status'):return await r.fulfill(json={'available':available,'expires':9999999999})
        if r.request.method=='POST':
            calls.append(r.request.post_data)
            return await r.fulfill(json=reply,status=403 if not reply['ok'] else 200)
        if r.request.url.endswith('/connect'): return await r.fulfill(body=pairing_html(),content_type='text/html')
        return await r.fulfill(body='<h1>真实配对成功后的控制台模拟页</h1>',content_type='text/html')
    await page.route('**/*',route)
    await page.goto(base+'/connect')
    assert await page.get_by_role('checkbox',name='信任此设备3天').count()==1
    assert await page.locator('#code').is_disabled()
    available=True
    await page.wait_for_function("!document.querySelector('#code').disabled",timeout=5000)
    await page.locator('#code').fill('123456')
    await page.wait_for_function("document.querySelector('#code').value===''",timeout=2500)
    assert len(calls)==1
    assert await page.locator('#code').evaluate('(e)=>document.activeElement===e')
    await page.get_by_text('配对码错误，请重新输入',exact=True).wait_for()
    await page.screenshot(path=str(shots/'pairing_error_390.png'))
    reply.update(retry_after=2)
    await page.locator('#code').fill('123456')
    await page.wait_for_function("document.querySelector('#code').disabled")
    await page.wait_for_function("!document.querySelector('#code').disabled",timeout=4000)
    assert await page.locator('#code').evaluate('(e)=>document.activeElement===e')
    # 网络未知：保留输入且不自动重发；只显示需要核验而非错误配对。
    await page.evaluate('''()=>{window.fetch=(_u,o)=>new Promise((_r,reject)=>o.signal.addEventListener('abort',()=>reject(new DOMException('abort','AbortError'))));const original=setTimeout;window.setTimeout=(f,ms,...a)=>original(f,ms===10000?30:ms,...a)}''')
    await page.locator('#code').fill('654321')
    await page.wait_for_timeout(150)
    assert await page.locator('#code').input_value()=='654321'
    assert not await page.locator('#submit').is_disabled()
    assert '未确认' in await page.locator('#feedback').text_content()
    await page.close()
    # 成功即进入；手机尺寸无横向溢出。
    for width,height in ((375,812),(390,844),(430,932)):
        page=await browser.new_page(viewport={'width':width,'height':height})
        await page.route('**/*',route);await page.goto(base+'/connect')
        await page.wait_for_function("!document.querySelector('#code').disabled",timeout=5000)
        assert await page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        await page.screenshot(path=str(shots/f'pairing_{width}.png'))
        reply.clear();reply.update(ok=True,message='配对成功')
        await page.locator('#code').evaluate('(e)=>{const data=new DataTransfer();data.setData("text/plain","123 456");e.dispatchEvent(new ClipboardEvent("paste",{clipboardData:data,bubbles:true,cancelable:true}))}')
        await page.wait_for_url(base+'/')
        await page.close()


async def host_checks(browser):
    base='http://127.0.0.1:18299';completed=0
    async def route(r):
        path=r.request.url.removeprefix(base)
        if path=='/connection': return await r.fulfill(body=management_html(),content_type='text/html')
        if path=='/connection/code': return await r.fulfill(json={'code':'123456','remaining':300,'generation':7,'completed_generation':0})
        if path=='/connection/status': return await r.fulfill(json={'addresses':{'lan':[],'remote_url':'','remote_status':'未配置','mdns_status':'未配置'},'devices':[],
            'pairing':{'code':None,'remaining':0,'generation':7,'completed_generation':completed}})
        return await r.fulfill(body='<h1>返回原有控制台</h1>',content_type='text/html')
    page=await browser.new_page();await page.route('**/*',route);await page.goto(base+'/connection')
    await page.locator('#generate').click();await page.wait_for_function("!document.querySelector('#generate').disabled")
    await page.wait_for_timeout(1500)
    assert page.url==base+'/connection','没有成功事件不能因码已过期返回'
    completed=7
    await page.wait_for_url(base+'/',timeout=6000)
    await page.close()


async def host_countdown(browser):
    base='http://127.0.0.1:18299'
    async def route(r):
        path=r.request.url.removeprefix(base)
        if path=='/connection': return await r.fulfill(body=management_html(),content_type='text/html')
        if path=='/connection/code': return await r.fulfill(json={'code':'123456','remaining':300,'generation':9,'completed_generation':0})
        if path=='/connection/status': return await r.fulfill(json={'addresses':{'lan':[],'remote_url':'','remote_status':'未配置','mdns_status':'未配置'},'devices':[],
            'pairing':{'code':'123456','remaining':300,'generation':9,'completed_generation':0}})
        return await r.abort()
    page=await browser.new_page();await page.route('**/*',route);await page.goto(base+'/connection')
    await page.locator('#generate').click();await page.wait_for_function("!document.querySelector('#generate').disabled")
    # 服务端连续回送滞后快照，不能把本地时间倒拨。
    readings=[]
    for _ in range(4):
        await page.wait_for_timeout(1050)
        readings.append(await page.locator('#expiry').text_content())
    assert len(set(readings))==4,f'倒计时被回包重设/卡顿：{readings}'
    await page.close()


async def main():
    shots=Path(__file__).resolve().parents[2]/'outputs/v180_connections';shots.mkdir(parents=True,exist_ok=True)
    failures=[]
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(channel='msedge' if os.name=='nt' else None,headless=True)
        for name,fn in [('phone',lambda:phone_checks(browser,shots)),('host_event',lambda:host_checks(browser)),('local_clock',lambda:host_countdown(browser))]:
            try: await fn()
            except Exception as exc: failures.append(f'{name}: {type(exc).__name__}: {exc}')
        await browser.close()
    print({'pairing_v180':'failed' if failures else 'passed','failures':failures})
    assert not failures


if __name__=='__main__': asyncio.run(main())
