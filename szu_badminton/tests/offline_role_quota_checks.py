"""复现已观察的学校JQX表头/隐藏列/分页；只拦截本地模拟页面，无学校请求。"""
import asyncio,logging,sys,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from playwright.async_api import async_playwright
from booking.verifier import Verifier
from booking.quota import evaluate_quota,QuotaUnverifiedError

async def main():
    state={'page':1,'delayed':False}
    headers=['操作','WID','单号','预约时间段','订票时间','校区','场馆名称','场地名称','此预约是否可以取消','体育项目','体育项目图标','预约状态','预约订单类型','说明','参与人数','是否支付','预约人工号','类型','交易金额(元)','退款账户支付金额(元)','实际交易金额(元)']
    day='2030-11-12'
    def row(oid,start,status,owner,role):
        cells=['详情','wid',oid,f'{day} {start}:00~{day} {int(start[:2])+1:02}:00','2030-11-11 12:30:00','粤海','羽毛球场','羽毛球场B6','N','羽毛球','001',status,'1','',0,1,owner,role,'10','10','0']
        return '<tr>'+''.join('<td>'+str(x)+'</td>' for x in cells)+'</tr>'
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(channel='msedge',headless=True)
        page=await browser.new_page()
        async def respond(route):
            assert route.request.url.startswith('http://127.0.0.1/'), 'No external access permitted'
            page2='page=2' in route.request.url;state['page']=2 if page2 else 1
            body=row('2030111200000001','19:00','已支付','me','预约人')+row('2030111200000002','20:00','已支付','friend','同行人') if not page2 else row('2030111200000003','18:00','已完成','me','预约人')
            html=''.join('<div role="columnheader">'+h+'</div>' for h in headers)+'<table><tbody>'+body+'</tbody></table>'
            html+=f'<div class="bh-pager"><span class="bh-pager-num">{3 if page2 else 1}-{3 if page2 else 2} 总记录数 3</span><span class="bh-pager-no">总页数 2</span><a pager-flag="next" href="?page=2#/myBooking">下一页</a></div>'
            if state['delayed']:
                # 与学校异步翻页一致：页码先变，行数据稍后返回；两页恰好相同行数。
                delayed_body=row('2030111200000003','18:00','已完成','me','预约人')+row('2030111200000004','17:00','已支付','friend','同行人')
                html=html.replace('总记录数 3','总记录数 4')
                html+='<script>document.querySelector("a").onclick=e=>{e.preventDefault();document.querySelector(".bh-pager-num").textContent="3-4 总记录数 4";setTimeout(()=>{document.querySelector("tbody").innerHTML='+json.dumps(delayed_body)+'},150)};</script>'
            await route.fulfill(content_type='text/html; charset=utf-8',body=html)
        await page.route('**/*',respond)
        v=Verifier(page,'http://127.0.0.1',Path('config/selectors.json'),logging.getLogger('offline-role'))
        v.current_user_id='me'
        records=await v.find_existing(day,('18:00-19:00','19:00-20:00','20:00-21:00'))
        q=evaluate_quota(records,'me',day)
        assert state['page']==2 and len(records)==3, 'Must read all pages, not just first-page targets'
        assert q.remaining==0 and q.used==2 and len(q.companions)==1
        assert {r.time_slot for r in q.owned}=={'18:00-19:00','19:00-20:00'}
        state['delayed']=True
        await page.goto('http://127.0.0.1/#/myBooking')
        records=await v.find_existing(day,('17:00-18:00','18:00-19:00','19:00-20:00','20:00-21:00'))
        assert len(records)==4,'页码先变时也必须等待新行数据，不能漏掉后页订单'
        target=next(r for r in records if r.time_slot=='18:00-19:00')
        await page.goto('http://127.0.0.1/#/myBooking')
        await v.refresh_one(target)
        assert target.status=='已完成','逐订单核验也必须能定位后页订单'
        await browser.close()
        print('offline_role_quota_checks: passed (real Chromium, JQX headers, roles, completed, pagination)')

if __name__=='__main__':asyncio.run(main())
