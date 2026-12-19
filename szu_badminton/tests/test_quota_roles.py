from datetime import datetime
import pytest
from booking.models import BookingRecord
from config.settings import CHINA_TZ

DAY='2030-11-12'
def order(oid='one',role='预约人',owner='self',status='已支付',slot='19:00-20:00'):
    return BookingRecord(slot,'B6',oid,status,datetime.now(CHINA_TZ),reservation_date=DAY,
                         role=role,owner_id=owner,role_evidence='offline explicit identity fixture')

def test_companion_does_not_consume_quota_or_complete_own_target():
    from booking.quota import evaluate_quota
    q=evaluate_quota([order(role='同行人',owner='other')],'self',DAY)
    assert q.remaining==2 and not q.owned and len(q.companions)==1

def test_unique_order_ids_not_unique_slots_determine_quota():
    from booking.quota import evaluate_quota
    q=evaluate_quota([order(),order(),order('two')],'self',DAY)
    assert q.used==2 and q.remaining==0 and len(q.owned)==2

@pytest.mark.parametrize('record',[
    lambda:order(role='待核验'),lambda:order(owner='other'),lambda:order(status='学校状态未知'),
    lambda:order(oid=''),lambda:order(status='取消预约'),lambda:order(status='已释放')])
def test_uncertain_role_status_or_cancellation_never_claims_available_or_full(record):
    from booking.quota import evaluate_quota,QuotaUnverifiedError
    q=evaluate_quota([record()],'self',DAY)
    assert q.remaining is None and q.reason
    with pytest.raises(QuotaUnverifiedError):q.require_verified()

def test_cancelled_order_is_not_completed_and_refund_requires_evidence():
    from booking.quota import evaluate_quota
    q=evaluate_quota([order(status='取消预约')],'self',DAY,cancellation_refunds=True)
    assert q.remaining==2 and not q.owned

def test_conflicting_duplicate_order_is_not_silently_counted_twice_or_ignored():
    from booking.quota import evaluate_quota
    q=evaluate_quota([order(),order(status='取消预约')],'self',DAY)
    assert q.remaining is None

@pytest.mark.parametrize('fields,want',[
    ({'YYRGH':'self'},'预约人'),({'预约人学工号':'self'},'预约人'),
    ({'角色':'同行人','YYRGH':'other'},'同行人'),({'YYRGH':'other'},'待核验'),
    ({'角色':'预约人'},'待核验'),({'预约人':'同名同学'},'待核验'),
    ({'角色':'同行人','YYRGH':'self'},'待核验'),({},'待核验')])
def test_role_requires_explicit_school_identity_not_visibility_or_name(fields,want):
    from booking.quota import classify_order_role
    assert classify_order_role(fields,'self')[0]==want

def test_engine_initial_and_recovery_share_owned_order_filter():
    from booking.engine import BookingEngine
    from config.settings import AppSettings
    engine=BookingEngine(AppSettings(username='self'))
    engine._target_date=DAY
    owned=engine._set_daily_orders([order(role='同行人',owner='other'),order('own')])
    assert [r.order_id for r in owned]==['own']
    assert engine._quota_snapshot().remaining==1

def test_unknown_role_record_defaults_to_unverified():
    assert BookingRecord('19:00-20:00','B6','legacy','已支付',datetime.now(CHINA_TZ)).role=='待核验'

def test_engine_merge_cannot_hide_conflicting_duplicates():
    from booking.engine import BookingEngine
    from config.settings import AppSettings
    e=BookingEngine(AppSettings(username='self'));e._target_date=DAY
    first=order();e._set_daily_orders([first,order(status='取消预约')])
    e._records_by_slot[first.time_slot]=first
    assert e._quota_snapshot().remaining is None

def test_unverified_quota_is_not_presented_as_stopped_without_reason():
    from ui.presentation import result_heading
    assert result_heading({'quota_unverified':True,'records':[]})=='预约额度待核验'

def test_serialized_role_does_not_expose_school_identity():
    from booking.engine import BookingEngine
    value=BookingEngine._record_dict(order(role='同行人',owner='private-id'))
    assert value['role']=='同行人' and 'owner_id' not in value

def test_payment_progress_does_not_erase_quota_pause_reason():
    from booking.engine import BookingEngine
    from config.settings import AppSettings
    e=BookingEngine(AppSettings(username='self'))
    e._target_date=DAY;e._active_result={'quota_unverified':True,'message':'角色待核验','records':[]}
    e._publish_payment_progress(e._active_result,{},0)
    assert e._active_result['message']=='角色待核验'

def test_rebook_stops_once_when_quota_cannot_be_verified():
    import asyncio
    from time import perf_counter
    from booking.engine import BookingEngine
    from booking.quota import QuotaUnverifiedError
    from config.settings import AppSettings
    async def run():
        e=BookingEngine(AppSettings(username='self'))
        e._target_date=DAY;e._monitor_deadline=perf_counter()+60
        e._active_result={'records':[]};calls=[]
        async def wait():
            calls.append(1)
            if len(calls)>1:e.stop_event.set()
            raise QuotaUnverifiedError('角色待核验')
        async def no_delay(*args):pass
        e._wait_session=wait;e._wait_or_stop=no_delay
        await e._rebook_cancelled_slot('19:00-20:00')
        assert len(calls)==1 and e._active_result.get('quota_unverified')
    asyncio.run(run())

def test_created_then_cancelled_order_remains_in_daily_quota_evidence():
    from booking.engine import BookingEngine
    from config.settings import AppSettings
    e=BookingEngine(AppSettings(username='self'));e._target_date=DAY
    e._set_daily_orders([])
    created=order();e._accept_created_record(created)
    created.status='取消预约';e._records_by_slot.pop(created.time_slot)
    assert e._quota_snapshot().remaining is None

def test_recovery_scan_cannot_erase_known_order_absent_from_response():
    from booking.engine import BookingEngine
    from config.settings import AppSettings
    e=BookingEngine(AppSettings(username='self'));e._target_date=DAY
    e._set_daily_orders([order()])
    e._set_daily_orders([])
    assert e._quota_snapshot().remaining is None
    e._set_daily_orders([order()])
    assert e._quota_snapshot().remaining==1

def test_completed_order_is_not_misrepresented_as_pending_payment():
    from ui.presentation import result_heading,success_message
    from booking.payment import is_paid_status
    assert not is_paid_status('已完成')
    assert result_heading({'records':[{'status':'已完成'}]})=='已预约一个时段，已完成'
    assert '支付' not in success_message(1,0,False,all_completed=True)
    from booking.engine import BookingEngine
    assert '已完成' in BookingEngine._payment_completion_message([order(status='已完成')])
