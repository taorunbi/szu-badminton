"""用真实Playwright页面模拟正常CAS认证；不使用真实账号、不访问学校。"""
import asyncio
import base64
import io
import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.async_api import async_playwright
from booking.task_service import TaskService
from config.settings import AppSettings


async def main():
    from utils.school_login import SchoolLoginService
    from PIL import Image
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        async with async_playwright() as pw:
            browser=await pw.chromium.launch(channel='msedge' if os.name=='nt' else None,headless=True)
            context=await browser.new_context(viewport={'width':1440,'height':920})
            async def route(r):
                url=r.request.url
                if url.startswith('https://authserver.szu.edu.cn/authserver/login'):
                    return await r.fulfill(content_type='text/html',body='''<html><meta charset=utf-8><style>input{width:300px;height:42px;margin:12px}body{background:white}</style><h1>学校认证模拟</h1><input id=username placeholder="请输入学号/工号"><input id=password type=password placeholder="请输入密码"><input id=captcha placeholder="请输入验证码"><button id=login_submit onclick="location.href='https://ehall.szu.edu.cn/qljfwapp/sys/lwSzuCgyy/index.do'">登录</button><a href='https://evil.test/'>不允许的页面</a></html>''')
                if url.startswith('https://ehall.szu.edu.cn/qljfwapp/sys/lwSzuCgyy/'):
                    return await r.fulfill(content_type='text/html',headers={'set-cookie':'school_session=offline-authenticated; Path=/; Secure; HttpOnly'},body='<meta charset=utf-8><h1>体育场馆预约 我的预约</h1>')
                await r.abort()
            await context.route('**/*',route)
            page=await context.new_page();await page.goto('https://authserver.szu.edu.cn/authserver/login')
            settings=SimpleNamespace(storage_state_path=Path(folder)/'state.json')
            async def save():await context.storage_state(path=str(settings.storage_state_path))
            manager=SimpleNamespace(page=page,context=context,settings=settings,save_state=save)
            task=TaskService();task.engine=SimpleNamespace(browser=manager,_booking_page=page,_monitor_deadline=555,
                _records_by_slot={'19:00-20:00':'existing'},settings=settings)
            service=SchoolLoginService(task)
            initial=await service.begin('paired-phone')
            assert initial['state']=='waiting_login' and len(initial['fields'])==3
            await page.locator('#username').focus();await asyncio.sleep(.21)
            direct=await service.snapshot('paired-phone',True,native=True)
            assert direct['width']==390 and direct['focused']['id']
            await service.action('paired-phone',{'kind':'replace','revision':direct['revision'],
                'field':direct['focused']['id'],'value':'native-input','seq':1})
            assert await page.locator('#username').input_value()=='native-input'
            await service.action('paired-phone',{'kind':'replace','revision':direct['revision'],
                'field':direct['focused']['id'],'value':'old-input','seq':0})
            assert await page.locator('#username').input_value()=='native-input','旧键盘输入不能覆盖新输入'
            await asyncio.sleep(.21);initial=await service.snapshot('paired-phone',True)
            # DOM插入不能让已捕获的密码目标索引漂移到别的输入框。
            await page.evaluate("()=>{const e=document.createElement('input');e.id='inserted';document.querySelector('#username').before(e)}")
            await service.action('paired-phone',{'kind':'fill','revision':initial['revision'],
                'field':initial['fields'][1]['id'],'value':'mock_password'})
            assert await page.locator('#password').input_value()=='mock_password','认证控件应绑定原元素，不能随DOM索引漂移'
            await page.locator('#inserted').evaluate('(e)=>e.remove()')
            for index,value in ((0,'mock_student'),(1,'mock_password'),(2,'mock_captcha')):
                await asyncio.sleep(.21)
                snapshot=await service.snapshot('paired-phone',True)
                result=await service.action('paired-phone',{'kind':'fill','revision':snapshot['revision'],
                    'field':snapshot['fields'][index]['id'],'value':value})
                assert value not in json.dumps(result,ensure_ascii=False)
            await asyncio.sleep(.21)
            masked=await service.snapshot('paired-phone',True)
            image=Image.open(io.BytesIO(base64.b64decode(masked['image']))).convert('RGB')
            box=await page.locator('#username').bounding_box();pixel=image.getpixel((int(box['x']+box['width']/2),int(box['y']+box['height']/2)))
            assert pixel[0]>180 and pixel[2]>120 and pixel[1]<120,'输入框必须由遮盖色覆盖，不能回传填写值'
            # 登录失败可能把用户学号回显到错误文本，即使input已清空也必须遮盖。
            await page.evaluate("()=>{const e=document.createElement('p');e.id='error-message';e.textContent='账号mock_student未通过验证';document.body.append(e)}")
            await page.locator('#username').fill('')
            await asyncio.sleep(.21)
            masked=await service.snapshot('paired-phone',True)
            image=Image.open(io.BytesIO(base64.b64decode(masked['image']))).convert('RGB')
            box=await page.locator('#error-message').bounding_box()
            pixel=image.getpixel((int(box['x']+box['width']/2),int(box['y']+box['height']/2)))
            assert pixel[0]>180 and pixel[2]>120 and pixel[1]<120,'错误文本回显的敏感输入也必须遮盖'
            # 退出再打开仍用同一页；主机输入且非远程输入的值也不能泄露到回显文本。
            await page.locator('#password').fill('host-entered-secret')
            service.release('paired-phone');await asyncio.sleep(.21)
            reopened=await service.begin('paired-phone')
            await page.evaluate("()=>{const e=document.createElement('p');e.id='reopened-error';e.textContent='mock_captcha host-entered-secret';document.body.append(e)}")
            await asyncio.sleep(.21);masked=await service.snapshot('paired-phone',True)
            image=Image.open(io.BytesIO(base64.b64decode(masked['image']))).convert('RGB')
            box=await page.locator('#reopened-error').bounding_box()
            pixel=image.getpixel((int(box['x']+box['width']/2),int(box['y']+box['height']/2)))
            assert pixel[0]>180 and pixel[2]>120 and pixel[1]<120,'重连和主机输入回显必须遮罩'
            box=await page.locator('#login_submit').bounding_box()
            await service.action('paired-phone',{'kind':'click','revision':masked['revision'],'x':box['x']+3,'y':box['y']+3})
            await page.wait_for_url('https://ehall.szu.edu.cn/**')
            final=await service.snapshot('paired-phone',False)
            assert final['state']=='authenticated' and task.login_status=='已登录'
            cookies=await context.cookies('https://ehall.szu.edu.cn/')
            assert any(c['name']=='school_session' and c['httpOnly'] for c in cookies)
            assert settings.storage_state_path.exists()
            assert task.engine.browser is manager and task.engine._monitor_deadline==555
            assert task.engine._records_by_slot=={'19:00-20:00':'existing'}
            assert final.get('image') is None
            await service.shutdown();await browser.close()
    print('offline_school_v180_checks: passed (same host context, masked inputs, normal CAS session, original deadline/orders preserved)')


if __name__=='__main__':asyncio.run(main())
