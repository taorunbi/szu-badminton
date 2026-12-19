"""浏览器定向复现旧响应和悬挂请求；所有网络均由测试拦截。"""
import asyncio
import json
import os
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.async_api import async_playwright
from ui.connection_pages import management_html,pairing_html


async def manager_race(browser):
    page = await browser.new_page()
    waiting,release = asyncio.Event(),asyncio.Event()
    status_count = 0
    base = 'http://127.0.0.1:18299'
    async def route(request):
        nonlocal status_count
        path = request.request.url.removeprefix(base)
        if path=='/connection': return await request.fulfill(body=management_html(),content_type='text/html')
        if path=='/connection/status':
            status_count += 1
            data = {'addresses':{'lan':[],'mdns_status':'测试','remote_url':'','remote_status':'测试'},
                    'pairing':{'code':'111111','remaining':300},'devices':[]}
            if status_count==2:
                waiting.set();await release.wait()
            return await request.fulfill(json=data)
        if path=='/connection/code': return await request.fulfill(json={'code':'222222','remaining':300})
        await request.abort()
    await page.route('**/*',route)
    try:
        await page.goto(base+'/connection')
        await page.wait_for_function('document.querySelector("#code").textContent==="111111"')
        await asyncio.wait_for(waiting.wait(),5)
        await page.locator('#generate').click()
        await page.wait_for_function('document.querySelector("#code").textContent==="222222"')
        release.set();await page.wait_for_timeout(200)
        assert await page.locator('#code').text_content()=='222222','旧status覆盖新配对码'
    finally:
        release.set();await page.close()


async def pending_pairing(browser,timeout=False):
    page = await browser.new_page()
    await page.route('**/*',lambda r:r.fulfill(json={'available':True,'expires':9999999999}) if r.request.url.endswith('/connect/status') else r.fulfill(body=pairing_html(),content_type='text/html'))
    await page.goto('http://127.0.0.1:18299/connect')
    await page.wait_for_function("!document.querySelector('#code').disabled")
    await page.evaluate('''timeout=>{
      const originalFetch=window.fetch;window.fetch=(_url,options={})=>String(_url).endsWith('/connect/status')?originalFetch(_url,options):new Promise((resolve,reject)=>options.signal?.addEventListener('abort',()=>reject(new DOMException('aborted','AbortError'))));
      if(timeout){const original=setTimeout;window.setTimeout=(fn,ms,...args)=>original(fn,ms===10000?30:ms,...args)}
    }''',timeout)
    try:
        await page.locator('#code').fill('123456')
        await page.locator('#submit').click()
        if not timeout:
            await page.evaluate("window.dispatchEvent(new Event('offline'));window.dispatchEvent(new Event('online'))")
        await page.wait_for_timeout(150)
        assert not await page.locator('#submit').is_disabled(), '悬挂请求使重连/超时后按钮无法重试'
    finally: await page.close()


async def main():
    failures=[]
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(channel='msedge' if os.name=='nt' else None,headless=True)
        for name,run in [('old_status',lambda:manager_race(browser)),('reconnect_abort',lambda:pending_pairing(browser)),
                         ('request_timeout',lambda:pending_pairing(browser,True))]:
            try: await run()
            except AssertionError as exc: failures.append(name+': '+str(exc))
        await browser.close()
    print(json.dumps({'connection_races':'failed' if failures else 'passed','failures':failures},ensure_ascii=False))
    assert not failures


if __name__=='__main__': asyncio.run(main())
