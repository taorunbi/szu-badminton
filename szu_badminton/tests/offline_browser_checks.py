"""用真实 Playwright 执行JS与DOM核验；所有学校响应均由本地路由模拟。"""
import asyncio
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import parse_qs

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from playwright.async_api import async_playwright
from booking.availability import AvailabilityClient
from booking.reserver import Reserver
from booking.verifier import Verifier
from booking.quota import evaluate_quota
from config.settings import AppSettings, CHINA_TZ


class Logger:
    def info(self, *args): pass
    def warning(self, *args): pass


async def main():
    base = 'http://offline.invalid'
    now = datetime.now(CHINA_TZ)
    target = (now + timedelta(days=1)).date().isoformat()
    order_id = '202610110000000001'
    state = {'status': '未支付', 'payloads': [],'auth':'ok'}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True, channel='msedge' if os.name == 'nt' else None)
        context = await browser.new_context()
        async def respond(route):
            url = route.request.url
            if not url.startswith(base):
                return await route.abort()
            if state['auth'] != 'ok':
                return await route.fulfill(status=401 if state['auth']=='unauthorized' else 200,
                    content_type='text/html',body='<form>统一身份认证 authserver 登录</form>')
            if url.endswith('getOpeningRoom.do'):
                data = {'code': '0', 'datas': {'getOpeningRoom': {'rows': [
                    {'WID': 'offline-court', 'CGBM': 'offline-venue', 'CGBM_DISPLAY': '粤海', 'CDMC': 'B6', 'text': '可预约'}]}}}
                return await route.fulfill(json=data)
            if url.endswith('insertVenueBookingInfo.do'):
                state['payloads'].append(parse_qs(route.request.post_data))
                return await route.fulfill(json={'code': '0', 'msg': '成功', 'data': {'DHID': order_id}},
                                           headers={'Date': format_datetime(datetime.now(timezone.utc), usegmt=True)})
            html = f'''<html><body><table><thead><tr><th>单号</th><th>预约时间段</th>
                <th>订票时间</th><th>场地名称</th><th>预约状态</th><th>操作</th><th>预约人工号</th><th>类型</th></tr></thead>
                <tbody><tr><td>{order_id}</td><td>{target} 19:00-20:00</td>
                <td>{now.strftime('%Y-%m-%d %H:%M:%S')}</td><td>羽毛球场B6</td><td>{state['status']}</td>
                <td><button>取消预约</button></td><td>offline-user</td><td>预约人</td></tr></tbody></table></body></html>'''
            return await route.fulfill(content_type='text/html; charset=utf-8', body=html)
        await context.route('**/*', respond)
        booking_page = await context.new_page()
        await booking_page.goto(base + '/qljfwapp/sys/lwSzuCgyy/index.do#/sportVenue')
        original_url = booking_page.url
        available = await AvailabilityClient(booking_page, base, Logger()).fetch_slots(target, '19:00-20:00')
        assert len(available) == 1 and available[0].court_name == 'B6'
        settings = AppSettings()
        reserver = Reserver(booking_page, base, 'offline-user', '离线测试', Logger(), settings=settings)
        order = await reserver.submit(target, available[0])
        assert order.order_id == order_id
        assert 2699 <= (order.payment_deadline - order.submitted_at).total_seconds() <= 2701
        assert state['payloads'][0]['YYRQ'] == [target]
        assert state['payloads'][0]['YYRGH'] == ['offline-user']
        verifier = Verifier(await context.new_page(), base, Path('config/selectors.json'), Logger())
        verifier.current_user_id='offline-user'
        await verifier.refresh_one(order)
        assert order.status == '未支付'  # 操作列的取消按钮不是取消状态。
        assert order.confirmed_at is not None
        state['status'] = '已支付'
        await verifier.refresh_one(order)
        assert order.status == '已支付' and order.payment_deadline is None
        state['status'] = '取消预约'
        await verifier.refresh_one(order)
        assert order.status == '取消预约'
        existing=await verifier.find_existing(target, ('19:00-20:00',))
        assert len(existing)==1 and existing[0].status=='取消预约'
        quota=evaluate_quota(existing,'offline-user',target)
        assert not quota.owned and quota.remaining is None  # 取消不视作完成；不能猜测是否返还额度。
        assert booking_page.url == original_url, '订单查询不得导航抢场页面'
        settings.excluded_courts.add('B6')
        assert await reserver.submit(target, available[0]) is None
        assert len(state['payloads']) == 1
        recovery_signals = []
        verifier.on_session_expired = lambda:recovery_signals.append('expired')
        for auth in ('unauthorized','login_page'):
            state['auth'] = auth
            try: await verifier.refresh_one(order)
            except PermissionError: pass
            else: raise AssertionError('订单查询登录失效不能当作暂无订单')
            try: await AvailabilityClient(booking_page,base,Logger()).fetch_slots(target,'19:00-20:00')
            except PermissionError: pass
            else: raise AssertionError('资源接口认证页不能当作空场')
        assert recovery_signals == ['expired','expired']
        print(json.dumps({'offline_browser_checks': 'passed', 'actual_js_fetch': True,
                          'dom_payment_cancel_states': True, 'page_isolation': True,
                          'excluded_submit_intercept': True,'auth_html_and_401_detected':True}))
        await browser.close()


if __name__ == '__main__': asyncio.run(main())
