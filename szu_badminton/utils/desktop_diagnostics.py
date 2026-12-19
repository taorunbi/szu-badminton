"""显式本机诊断，不访问学校、不恢复登录、不提交订单。"""
import asyncio
import json
import logging
from pathlib import Path
from time import perf_counter

def main():
    from config.settings import AppSettings,ROOT,DATA_DIR
    from booking.browser import BrowserManager
    report={'ok':False,'resources':(ROOT/'config/selectors.json').is_file() and (ROOT/'static/pwa/sw.js').is_file()}
    try:
        import ssl
        ssl.create_default_context()
        report['ssl_ok']=True
    except Exception as exc:
        report.update(ssl_ok=False,error_type=type(exc).__name__)
        DATA_DIR.mkdir(parents=True,exist_ok=True)
        (DATA_DIR/'desktop-diagnostic.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        return 1
    async def check():
        from playwright.async_api import async_playwright
        started=perf_counter()
        try:
            async with async_playwright() as pw:
                last_error=None
                for label,options in BrowserManager._system_browser_candidates():
                    try:
                        browser=await pw.chromium.launch(headless=True,**options)
                    except Exception as exc:
                        last_error=exc;continue
                    try:
                        context=await browser.new_context() # 不读取任何已有storage_state。
                        await context.route('**/*',lambda route:route.abort())
                        page=await context.new_page() # about:blank，不调用学校导航初始化。
                        await page.set_content('<h1>离线启动诊断</h1>')
                        report['browser_ok']=(await page.locator('h1').inner_text())=='离线启动诊断'
                        report['browser']=label
                    finally:await browser.close()
                    break
                else:raise last_error or RuntimeError('没有可用浏览器')
            report['browser_ms']=round((perf_counter()-started)*1000,1)
            report['ok']=bool(report['resources'] and report['browser_ok'])
        except Exception as exc:report['error_type']=type(exc).__name__;report['error']=str(exc)[:800]
    try:asyncio.run(check())
    except Exception as exc:report['error_type']=type(exc).__name__
    DATA_DIR.mkdir(parents=True,exist_ok=True)
    (DATA_DIR/'desktop-diagnostic.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    return 0 if report['ok'] else 1
