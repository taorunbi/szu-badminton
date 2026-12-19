"""真实本机HTTPS多跳认证/弹窗边界。浏览器DNS只映射到本机，不访问学校。"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aiohttp import web
from playwright.async_api import async_playwright
from tests.offline_https_proxy_checks import certificate
from booking.task_service import TaskService
from utils.school_login import SchoolLoginService


async def exercise(folder):
    requests=[]
    async def fake_school(request):
        requests.append((request.host,request.path,request.method))
        if request.path.endswith('/first'):
            return web.Response(status=302,headers={'Location':'/authserver/second'})
        if request.path.endswith('/second'):
            return web.Response(status=302,headers={'Location':'https://evil.test/never'})
        if request.path.endswith('/xhr'):
            return web.Response(status=307,headers={'Location':'https://evil.test/never'})
        if request.path.startswith('/qljfwapp/sys/lwSzuCgyy/'):
            response=web.Response(text='<meta charset=utf-8>体育场馆预约 我的预约',content_type='text/html')
            response.set_cookie('school_session','offline-only',secure=True,httponly=True);return response
        return web.Response(text='<meta charset=utf-8><h1>本机认证模拟</h1><input placeholder="学号"><input type=password placeholder="密码">',content_type='text/html')
    app=web.Application();app.router.add_route('*','/{path:.*}',fake_school)
    runner=web.AppRunner(app);await runner.setup()
    await web.TCPSite(runner,'127.0.0.1',443,ssl_context=certificate(folder)).start()
    try:
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel='msedge' if os.name=='nt' else None,headless=True,
                args=['--no-proxy-server','--host-resolver-rules=MAP authserver.szu.edu.cn 127.0.0.1, MAP ehall.szu.edu.cn 127.0.0.1, MAP evil.test 127.0.0.1'])
            context=await browser.new_context(ignore_https_errors=True,viewport={'width':1440,'height':920})
            page=await context.new_page();await page.goto('https://authserver.szu.edu.cn/authserver/login')
            assert '本机认证模拟' in await page.locator('body').inner_text(),'必须是本机模拟服务'
            settings=SimpleNamespace(storage_state_path=Path(folder)/'mock-state.json')
            async def save():await context.storage_state(path=str(settings.storage_state_path))
            manager=SimpleNamespace(page=page,context=context,settings=settings,save_state=save)
            tasks=TaskService();tasks.engine=SimpleNamespace(browser=manager,_monitor_deadline=123)
            helper=SchoolLoginService(tasks);await helper.begin('phone')
            await page.evaluate("()=>window.open('https://evil.test/never','_blank')")
            await page.evaluate("()=>{const e=document.createElement('iframe');e.src='https://authserver.szu.edu.cn/authserver/first';document.body.append(e)}")
            await page.wait_for_timeout(500)
            assert any(p.endswith('/first') for h,p,m in requests),requests
            assert any(p.endswith('/second') for h,p,m in requests),'逐跳验证必须真正到达允许的第二跳'
            assert not any(h.startswith('evil.test') for h,p,m in requests),'弹窗和重定向不能触达禁止目标'
            blocked=await page.evaluate("async()=>{try{await fetch('/authserver/xhr',{method:'POST',body:'offline-body'});return false}catch(e){return true}}")
            assert blocked and not any(h.startswith('evil.test') for h,p,m in requests)
            await page.goto('https://ehall.szu.edu.cn/qljfwapp/sys/lwSzuCgyy/index.do')
            assert (await helper.snapshot('phone'))['state']=='authenticated'
            assert tasks.engine._monitor_deadline==123
            await helper.shutdown();await browser.close()
        print('offline_auth_scope_checks: passed (REAL LOCAL HTTPS, popup first request blocked, multi-hop and307/XHR blocked, normal same-context auth retained; NOT school account)')
    finally:await runner.cleanup()


if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:asyncio.run(exercise(folder))
