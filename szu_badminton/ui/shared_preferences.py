"""共享偏好广播：所有控制台使用同一配置，并拒绝过期的批量写入。"""
from copy import deepcopy
from config import preferences as store


class PreferenceConflict(ValueError):
    pass


class SharedPreferences:
    def __init__(self,path=None,is_busy=lambda:False,court_writer=None):
        self.path = path or store.PREFERENCES_PATH
        self.is_busy = is_busy
        self.court_writer = court_writer
        self.revision = 0
        self.listeners = {}

    def snapshot(self):
        return {'revision':self.revision,'booking':store.load_booking_settings(self.path),
                'groups':store.load_court_groups(self.path)}

    def subscribe(self,callback):
        key = object()
        self.listeners[key] = callback
        callback(self.snapshot())
        return key

    def unsubscribe(self,key):
        self.listeners.pop(key,None)

    def _check(self,revision):
        if revision != self.revision:
            raise PreferenceConflict('设置已被另一设备更新，请使用最新设置重试')

    def _emit(self):
        self.revision += 1
        snapshot = self.snapshot()
        for key,callback in list(self.listeners.items()):
            try:
                callback(deepcopy(snapshot))
            except Exception:
                # 保存已经成功；失效页面不应令其他设备丢失更新或误报保存失败。
                self.listeners.pop(key,None)

    def save_booking(self,values,revision):
        self._check(revision)
        if self.is_busy():
            raise PreferenceConflict('任务运行中，预约配置已锁定')
        store.save_booking_settings(values,self.path)
        self._emit()

    def save_courts(self,groups,revision):
        self._check(revision)
        saved = self.court_writer(groups) if self.court_writer else store.save_court_groups(groups,self.path)
        self._emit()
        return saved

    def move_court(self,court,target,index,revision):
        self._check(revision)
        groups = self.snapshot()['groups']
        if target not in groups or not any(court in g for g in groups.values()):
            raise ValueError('场地或目标分组无效')
        for values in groups.values():
            if court in values: values.remove(court)
        groups[target].insert(max(0,min(index,len(groups[target]))),court)
        return self.save_courts(groups,revision)
