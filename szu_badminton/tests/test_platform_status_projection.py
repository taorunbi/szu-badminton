from utils.platform_agent import public_snapshot


def test_stopped_partial_snapshot_does_not_claim_continued_monitoring():
    snapshot={'state':'stopped','status':'继续监测中','result':{
        'monitoring':True,'records':[{'order_id':'offline','time_slot':'19:00-20:00','status':'未支付'}],
        'missing':['20:00-21:00']}}
    public=public_snapshot(snapshot)
    assert public['result']['monitoring'] is False
    assert public['status']=='已预约一个时段，监测已停止'
    assert snapshot['result']['monitoring'] is True


def test_deadline_not_paid_does_not_project_released_order():
    public=public_snapshot({'state':'stopped','status':'监测已停止','result':{
        'records':[{'order_id':'offline','time_slot':'19:00-20:00','status':'未支付','payment_deadline':'2026-01-01T01:00:00+08:00'}],
        'missing':[]}})
    assert public['result']['records'][0]['status']=='未支付'
    assert '释放' not in public['status']
