import asyncio
from copy import deepcopy
from types import SimpleNamespace

from config.settings import default_court_groups
from utils.platform_preferences import PlatformPreferences


def test_running_task_accepts_exclusions_but_keeps_date_and_slots():
    async def scenario():
        groups={**default_court_groups(),'excluded':[]}
        class Preferences:
            revision=0
            def snapshot(self):return {'groups':deepcopy(groups)}
            def save_courts(self,value,revision):groups.clear();groups.update(deepcopy(value));self.revision+=1
        settings=dict(operation_mode='scavenge',date_choice='明天',time_slots=['19:00-20:00'],monitor_duration_seconds=900,
            allow_different_courts=True,allow_single_fallback=True,display_name='离线测试',court_groups=deepcopy(groups))
        settings['court_groups']['high'].remove('B6');settings['court_groups']['excluded']=['B6']
        class Client:
            async def get_rows(self,*args):return [{'revision':1,'settings':settings}]
            async def rpc(self,*args):raise AssertionError('不应将旧本机配置反向覆盖云端')
        changes=[]
        controller=SimpleNamespace(preferences=Preferences(),tasks=SimpleNamespace(busy=True),
            save_booking=lambda *args:changes.append(args),booking=lambda:{k:v for k,v in settings.items() if k!='court_groups'})
        sync=PlatformPreferences(Client(),controller)
        await sync.tick()
        assert groups['excluded']==['B6'] and changes==[]
        controller.tasks.busy=False
        await sync.tick()
        assert len(changes)==1 and changes[0][0]['time_slots']==['19:00-20:00']
    asyncio.run(scenario())
