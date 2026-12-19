import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import pytest
from booking.task_service import TaskService
from ui.shared_preferences import SharedPreferences


def test_native_snapshot_does_not_expose_school_credentials_and_start_is_singleton():
    from utils.native_api import NativeController
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        tasks=TaskService();prefs=SharedPreferences(Path(folder)/'preferences.json',is_busy=lambda:tasks.busy)
        controller=NativeController(tasks,prefs,None)
        state=controller.snapshot()
        assert state['preferences']['booking']['time_slots']==['19:00-20:00','20:00-21:00']
        assert state['preferences']['booking']['allow_single_fallback'] is True
        assert 'password' not in str(state) and 'username' not in str(state)
        with pytest.raises(ValueError):controller.save_booking({'password':'secret'},0)
        controller.save_booking({'display_name':'离线测试','time_slots':['19:00-20:00'],'operation_mode':'scavenge'},0)
        assert prefs.snapshot()['booking']['time_slots']==['19:00-20:00']
        with pytest.raises(ValueError):controller.save_booking({'time_slots':['19:00-20:00','19:00-20:00']},1)
        tasks.state='monitoring';tasks.result={'monitoring':True}
        with pytest.raises(ValueError):controller.save_booking({'display_name':'不能改变'},1)


def test_native_exclusion_and_revision_use_existing_shared_preferences():
    from utils.native_api import NativeController
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        prefs=SharedPreferences(Path(folder)/'preferences.json')
        controller=NativeController(TaskService(),prefs,None)
        controller.move_court('B6','excluded',0,0)
        assert prefs.snapshot()['groups']['excluded']==['B6']
        with pytest.raises(ValueError):controller.move_court('B7','excluded',0,0)
        assert prefs.snapshot()['groups']['high'][0]=='B7'


def test_native_payment_only_reports_real_verified_status_and_reuses_engine():
    from types import SimpleNamespace
    from datetime import datetime
    from booking.models import BookingRecord
    from config.settings import CHINA_TZ
    from utils.native_api import NativeController
    tasks=TaskService();now=datetime.now(CHINA_TZ)
    tasks.result={'records':[{'order_id':'offline','time_slot':'19:00-20:00','status':'未支付'}],'missing':[],'monitoring':False}
    async def checked(order):
        assert order=='offline'
        return BookingRecord('19:00-20:00','B6','offline','已支付',now)
    tasks.engine=SimpleNamespace(verify_payment_now=checked)
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        controller=NativeController(tasks,SharedPreferences(Path(folder)/'prefs.json'),None)
        async def run():
            result=await controller.payment('offline')
            assert '已支付' in result['message']
            assert tasks.result['records'][0]['status']=='已支付'
            with pytest.raises(ValueError):await controller.payment('other')
        asyncio.run(run())


def test_native_stale_draft_and_preview_never_overwrite_or_start_newer_settings():
    from utils.native_api import NativeController
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        tasks=TaskService();prefs=SharedPreferences(Path(folder)/'prefs.json')
        controller=NativeController(tasks,prefs,None)
        draft_revision=prefs.revision
        controller.save_booking({'display_name':'电脑的新设置','time_slots':['20:00-21:00']},draft_revision)
        with pytest.raises(ValueError):controller.save_booking({'display_name':'手机旧草稿','time_slots':['19:00-20:00']},draft_revision)
        assert controller.booking()['time_slots']==['20:00-21:00']
        async def run():
            with pytest.raises(ValueError):await controller.start(draft_revision)
            assert tasks.engine is None and not tasks.busy
        asyncio.run(run())
