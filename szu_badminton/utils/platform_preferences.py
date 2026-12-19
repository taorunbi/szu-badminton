"""可选平台偏好同步。忙碌时只应用场地分组，不修改任务日期/时段。"""
from copy import deepcopy

from utils.platform_client import _settings


class PlatformPreferences:
    def __init__(self, client, controller):
        self.client,self.controller=client,controller
        self.cloud_revision=None
        self.local_revision=controller.preferences.revision
        self.pending_booking=None

    def local(self):
        return {**self.controller.booking(), 'court_groups':self.controller.preferences.snapshot()['groups']}

    async def tick(self):
        prefs=self.controller.preferences
        rows=await self.client.get_rows('platform_configs',{'limit':'1'})
        row=rows[0] if rows else None
        if row and row['revision']!=self.cloud_revision:
            values=deepcopy(row['settings']);_settings(values)
            groups=values.pop('court_groups')
            self.pending_booking=values
            # 整体分组进入原共享偏好；最终提交仍由原引擎排除名单再次过滤。
            if groups!=prefs.snapshot()['groups']:
                prefs.save_courts(groups,prefs.revision)
            self.cloud_revision=row['revision']
            self.local_revision=prefs.revision
        if self.pending_booking and not self.controller.tasks.busy:
            try:
                self.controller.save_booking(self.pending_booking,prefs.revision)
            except ValueError:
                # 今天的时段可能已过期，保留现有合法配置；不影响场地排除同步。
                pass
            self.pending_booking=None
            self.local_revision=prefs.revision
        local=self.local()
        if row is None or prefs.revision!=self.local_revision:
            try:_settings(local)
            except (ValueError,TypeError):return  # 姓名尚未填写时不上传半成品。
            saved=await self.client.rpc('platform_save_config',{'p_settings':local,'p_revision':row['revision'] if row else 0})
            self.cloud_revision=saved['revision']
            self.local_revision=prefs.revision
