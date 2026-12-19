"""真实浏览器手机登录面板触控测试；接口合成，不连接学校。"""
import asyncio
import base64
import io
import json
import os
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from PIL import Image
from playwright.async_api import async_playwright
from ui.school_login_page import school_login_html


async def main():
    shots=Path(__file__).resolve().parents[2]/'outputs/v180_connections';shots.mkdir(parents=True,exist_ok=True)
    buffer=io.BytesIO();Image.new('RGB',(1440,920),(230,240,235)).save(buffer,format='JPEG')
    image=base64.b64encode(buffer.getvalue()).decode();calls=[]
    state={'state':'waiting_login','message':'等待人工学校认证 · 合成场景','image':image,'width':1440,'height':920,
        'revision':'one','fields':[{'id':'account','label':'请输入学号/工号','password':False},{'id':'password','label':'请输入密码','password':True}]}
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(channel='msedge' if os.name=='nt' else None,headless=True)
        context=await browser.new_context(viewport={'width':390,'height':844},has_touch=True,is_mobile=True)
        async def route(r):
            path=r.request.url.split('ngrok-free.app')[-1]
            if path=='/school/login':return await r.fulfill(body=school_login_html(),content_type='text/html')
            if path.startswith(('/school/begin','/school/status')):return await r.fulfill(json=state)
            if path=='/school/action':
                calls.append(json.loads(r.request.post_data));return await r.fulfill(json={'ok':True,'message':'已发送'})
            return await r.fulfill(json={'ok':True})
        await context.route('**/*',route);page=await context.new_page();errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        await page.goto('https://offline.ngrok-free.app/school/login');await page.locator('#screen').wait_for(state='visible')
        await page.get_by_label('请输入学号/工号',exact=True).fill('offline_student')
        await page.locator('.entry').first.get_by_role('button').click()
        assert await page.get_by_label('请输入学号/工号',exact=True).input_value()==''
        assert calls[-1]['kind']=='fill' and calls[-1]['value']=='offline_student'
        await page.get_by_role('button',name='开启滑块拖动',exact=True).click()
        box=await page.locator('#screen').bounding_box()
        await page.mouse.move(box['x']+20,box['y']+20);await page.mouse.down()
        await page.mouse.move(box['x']+35,box['y']+25);await page.mouse.move(box['x']+70,box['y']+30);await page.mouse.up()
        await page.wait_for_timeout(200)
        assert calls[-1]['kind']=='drag' and len(calls[-1]['points'])>=3,'需要发送真实人工拖动轨迹，不能丢弃中途采样'
        for w,h in ((375,812),(390,844),(430,932),(1440,900),(1920,1080)):
            await page.set_viewport_size({'width':w,'height':h});assert await page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            await page.screenshot(path=str(shots/f'school_login_{w}.png'),full_page=True)
        assert not errors,errors
        await browser.close()
    print('offline_school_ui_checks: passed (real responsive page, sensitive field clear, manual gesture, no overflow)')


if __name__=='__main__':asyncio.run(main())
