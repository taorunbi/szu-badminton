import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest

from booking.task_service import TaskService
from config.settings import CHINA_TZ, default_court_groups, tomorrow
from ui.shared_preferences import SharedPreferences
from utils.native_api import NativeController


def row():
    now=datetime.now(CHINA_TZ)
    return dict(id=str(uuid4()),target_date=tomorrow().isoformat(),created_at=now.isoformat(),
        deadline=(now+timedelta(minutes=7)).isoformat(),settings=dict(operation_mode='scavenge',
        time_slots=['19:00-20:00','20:00-21:00'],display_name='离线测试',monitor_duration_seconds=900,
        allow_single_fallback=True,allow_different_courts=True,court_groups={**default_court_groups(),'excluded':[]}))


def test_platform_uses_existing_task_service_and_original_deadline(tmp_path):
    async def scenario():
        captured={}
        class Engine:
            def __init__(self,settings,*callbacks): captured['engine']=self;captured['settings']=settings
            async def run(self): await asyncio.Event().wait()
            def stop(self): pass
            async def shutdown(self): pass
        tasks=TaskService();prefs=SharedPreferences(tmp_path/'prefs.json',is_busy=lambda:tasks.busy)
        controller=NativeController(tasks,prefs,None,engine_factory=Engine)
        task=row();groups=task['settings']['court_groups'];groups['high'].remove('B6');groups['excluded']=['B6']
        try:
            result=await controller.start_platform(task)
            assert result['ok'] and tasks.busy
            settings=captured['settings'];engine=captured['engine']
            assert settings.excluded_courts=={'B6'} and 'B6' not in settings.court_order
            assert engine._monitor_deadline_at==task['deadline']
            assert engine._monitor_started_at==task['created_at']
            assert 400 < engine._monitor_deadline - __import__('time').perf_counter() <= 420
            assert not (await controller.start_platform(task))['ok']
        finally: await tasks.shutdown()
    asyncio.run(scenario())


def test_invalid_or_expired_platform_command_does_not_change_preferences(tmp_path):
    async def scenario():
        tasks=TaskService();prefs=SharedPreferences(tmp_path/'prefs.json')
        controller=NativeController(tasks,prefs,None)
        before=prefs.snapshot()
        task=row();task['deadline']=(datetime.now(CHINA_TZ)-timedelta(seconds=1)).isoformat()
        with pytest.raises(ValueError):await controller.start_platform(task)
        assert prefs.snapshot()==before and tasks.engine is None
        task=row();task['settings']['password']='not-allowed'
        with pytest.raises(ValueError):await controller.start_platform(task)
        assert prefs.snapshot()==before and tasks.engine is None
    asyncio.run(scenario())


def test_exclusions_update_engine_without_any_webpage_subscriber(tmp_path):
    calls=[]
    tasks=TaskService();tasks.engine=SimpleNamespace(update_court_priorities=lambda *args:calls.append(args))
    prefs=SharedPreferences(tmp_path/'prefs.json')
    NativeController(tasks,prefs,None)
    prefs.move_court('B6','excluded',0,prefs.revision)
    assert calls[-1][2]=={'B6'} and 'B6' not in calls[-1][0]


def test_engine_factory_failure_returns_task_service_to_stopped(tmp_path):
    async def scenario():
        def broken(*args):raise OSError('offline constructor failure')
        tasks=TaskService();prefs=SharedPreferences(tmp_path/'prefs.json',is_busy=lambda:tasks.busy)
        controller=NativeController(tasks,prefs,None,engine_factory=broken)
        with pytest.raises(OSError):await controller.start_platform(row())
        assert not tasks.busy and tasks.state=='stopped'
        assert '失败' in tasks.status
    asyncio.run(scenario())
