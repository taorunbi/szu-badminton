"""学校DOM边界的内存页，验证真实读取逻辑，不访问学校。"""
import logging
import asyncio
from pathlib import Path
import pytest
from booking.verifier import Verifier
from booking.quota import QuotaUnverifiedError

HEADERS=['操作','WID','单号','预约时间段','订票时间','场地名称','体育项目','预约状态','预约人工号','类型']
DAY='2030-11-12'
def snapshot(pager='1-1 总记录数 1',oid='2030111200000001'):
    return dict(headers=HEADERS,rows=[['详情','12345678901234567890',oid,
        f'{DAY} 19:00~{DAY} 20:00','2030-11-11 12:30:00','羽毛球场B6','羽毛球','已支付','self','预约人']],
        pager=pager,empty=False,login=False)

class MemoryPage:
    url='http://127.0.0.1/#/myBooking'
    def __init__(self,pages):self.pages=pages;self.index=0;self.first=self
    async def evaluate(self,*args):return self.pages[self.index]
    async def wait_for_timeout(self,*args):pass
    async def wait_for_function(self,*args,**kwargs):pass
    def locator(self,*args):return self
    async def click(self):self.index+=1

async def read(pages):
    v=Verifier(MemoryPage(pages),'http://127.0.0.1',Path('config/selectors.json'),logging.getLogger('test'))
    async def opened():pass
    v._open_my_booking=opened
    v.current_user_id='self'
    return await v.find_existing(DAY,('19:00-20:00',))

def test_hidden_wid_cannot_replace_explicit_order_number():
    records=asyncio.run(read([snapshot()]))
    assert [r.order_id for r in records]==['2030111200000001']

@pytest.mark.parametrize('pages',[
    [snapshot('11-11 总记录数 11')],
    [snapshot('1-1 总记录数 3'),snapshot('3-3 总记录数 3')],
    [snapshot('1-1 总记录数 2'),snapshot('2-2 总记录数 3')],
    [snapshot('1-2 总记录数 2')],
    [snapshot(oid='')],
    [{**snapshot(),'grid':True,'pager':''}],
    [{**snapshot(),'headers':['其他时间' if h=='预约时间段' else h for h in HEADERS]}],
    [{**snapshot(oid=''),'rows':[[c.replace(DAY,DAY.replace('-','/')) for c in snapshot(oid='')['rows'][0]]]}],
])
def test_incomplete_or_changed_pagination_never_becomes_available_quota(pages):
    with pytest.raises(QuotaUnverifiedError):asyncio.run(read(pages))


def test_real_school_booked_status_uses_payment_flag_for_existing_and_refresh():
    headers = [*HEADERS, '是否支付']
    row_unpaid = ['详情', '12345678901234567890', '2030111200000002',
                  f'{DAY} 19:00~{DAY} 20:00', '2030-11-11 12:30:00', '羽毛球场B6', '羽毛球', '已预约', 'self', '预约人', '0']
    row_paid = [*row_unpaid[:-1], '1']
    row_unknown = [*row_unpaid[:-1], '']
    snap_unpaid = dict(headers=headers, rows=[row_unpaid], pager='1-1 总记录数 1', empty=False, login=False)
    snap_paid = dict(headers=headers, rows=[row_paid], pager='1-1 总记录数 1', empty=False, login=False)
    snap_unknown = dict(headers=headers, rows=[row_unknown], pager='1-1 总记录数 1', empty=False, login=False)

    records = asyncio.run(read([snap_unpaid]))
    assert len(records) == 1 and records[0].status == '未支付'

    paid_records = asyncio.run(read([snap_paid]))
    assert len(paid_records) == 1 and paid_records[0].status == '已支付'

    unknown_records = asyncio.run(read([snap_unknown]))
    assert len(unknown_records) == 1 and unknown_records[0].status == '已预约'

    # refresh_one 将“已预约 + 是否支付=1”归一为“已支付”
    v = Verifier(MemoryPage([snap_paid]), 'http://127.0.0.1', Path('config/selectors.json'), logging.getLogger('test'))
    async def opened(): pass
    v._open_my_booking = opened
    refreshed = asyncio.run(v.refresh_one(records[0]))
    assert refreshed.status == '已支付' and refreshed.payment_deadline is None


def test_hidden_or_unavailable_visible_pager_refuses_to_advance():
    class HiddenPagerPage(MemoryPage):
        async def evaluate(self, script, arg=None):
            if isinstance(arg, dict) and 'expected' in arg:
                return False
            return await super().evaluate(script, arg)

    pages = [snapshot('1-1 总记录数 2'), snapshot('2-2 总记录数 2')]
    v = Verifier(HiddenPagerPage(pages), 'http://127.0.0.1', Path('config/selectors.json'), logging.getLogger('test'))
    async def opened(): pass
    v._open_my_booking = opened
    v.current_user_id = 'self'
    with pytest.raises(QuotaUnverifiedError):
        asyncio.run(v.find_existing(DAY, ('19:00-20:00',)))
