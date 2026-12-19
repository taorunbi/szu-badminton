"""原生客户端适配层，只调用已有共享任务/偏好，不复制预约算法。"""
from copy import deepcopy
from datetime import datetime
from config.settings import AppSettings,CHINA_TZ,TIME_SLOTS,MONITOR_DURATION_OPTIONS,today,tomorrow,future_time_slots,expected_release_at
from config.preferences import apply_booking_preferences,court_order_from_groups,court_tiers_from_groups


EDITABLE={'operation_mode','date_choice','time_slots','display_name','allow_different_courts','allow_single_fallback','monitor_duration_seconds'}


class NativeController:
    def __init__(self,tasks,preferences,school,engine_factory=None):
        self.tasks,self.preferences,self.school,self.engine_factory=tasks,preferences,school,engine_factory
        # 配置同步不能依赖任何网页存活；APK或平台改场地后也必须即时过滤。
        self._court_subscription=preferences.subscribe(self._sync_courts)

    def _sync_courts(self, snapshot):
        engine=self.tasks.engine
        if engine and hasattr(engine,'update_court_priorities'):
            groups=snapshot['groups']
            engine.update_court_priorities(court_order_from_groups(groups),court_tiers_from_groups(groups),set(groups['excluded']))

    def close(self):
        self.preferences.unsubscribe(self._court_subscription)

    def _make_engine(self,*args):
        if self.engine_factory:return self.engine_factory(*args)
        from booking.engine import BookingEngine
        engine=BookingEngine(*args)
        if self.school:
            browser=self.school.take_browser(engine.settings,engine.logger)
            if browser:engine.browser=browser
        return engine

    def booking(self):
        settings=AppSettings();saved=self.preferences.snapshot()['booking'];apply_booking_preferences(settings,saved)
        result={k:deepcopy(getattr(settings,k)) for k in EDITABLE if hasattr(settings,k)}
        result['time_slots']=list(settings.time_slots);result['date_choice']=saved.get('date_choice','明天')
        if settings.operation_mode=='release':result['date_choice']='明天'
        return result

    def snapshot(self):
        snap=self.tasks.snapshot();prefs=self.preferences.snapshot();prefs['booking']=self.booking()
        from ui.presentation import result_heading,format_user_log
        view=deepcopy(snap['result']) if snap['result'] else None
        if view and snap['state'] in ('stopped','stopping'):view['monitoring']=False
        target=self.tasks.settings.target_date if self.tasks.busy and self.tasks.settings else (
            today() if prefs['booking']['date_choice']=='今天' else tomorrow())
        return {'state':snap['state'],'status':snap['status'],'login_status':snap['login_status'],
            'busy':self.tasks.busy,'result':view,'logs':[text for line in snap['logs'][-100:] if (text:=format_user_log(line))],'decisions':snap['decisions'],
            'result_heading':result_heading(view) if view else '尚未开始预约','release_at':expected_release_at(target).isoformat(),
            'preferences':prefs,'time_slots':TIME_SLOTS,'today_time_slots':future_time_slots(),'durations':list(MONITOR_DURATION_OPTIONS.values()),
            'today':today().isoformat(),'tomorrow':tomorrow().isoformat(),'server_time':datetime.now(CHINA_TZ).isoformat()}

    def save_booking(self,values,revision):
        if not isinstance(values,dict) or set(values)-EDITABLE:raise ValueError('只能修改预约偏好，不能写入账号或凭据')
        merged={**self.booking(),**values}
        if merged['operation_mode'] not in ('release','scavenge'):raise ValueError('预约模式无效')
        slots=merged['time_slots']
        if not isinstance(slots,list) or not 1<=len(slots)<=2 or len(set(slots))!=len(slots) or any(s not in TIME_SLOTS for s in slots):
            raise ValueError('请选择一个或两个不同的合法时间段')
        if merged['monitor_duration_seconds'] not in MONITOR_DURATION_OPTIONS.values():raise ValueError('监测时长无效')
        if merged['date_choice'] not in ('今天','明天'):raise ValueError('预约日期无效')
        if merged['operation_mode']=='release':merged['date_choice']='明天'
        if merged['date_choice']=='今天' and any(s not in future_time_slots() for s in slots):raise ValueError('今天只能选择尚未开场的时段')
        if not isinstance(merged['display_name'],str) or len(merged['display_name'])>60:raise ValueError('预约人姓名无效')
        for flag in ('allow_different_courts','allow_single_fallback'):
            if not isinstance(merged[flag],bool):raise ValueError('预约策略必须为开或关')
        self.preferences.save_booking(merged,revision)

    def move_court(self,court,group,index,revision):
        if not isinstance(index,int):raise ValueError('场地顺序无效')
        return self.preferences.move_court(court,group,index,revision)

    async def start(self,revision):
        self.preferences._check(revision)
        if self.tasks.busy:return {'ok':False,'message':'已有任务正在运行，请勿重复启动'}
        if self.school and self.school.is_initializing:raise ValueError('学校浏览器正在准备，请稍后启动')
        values=self.booking();self.save_booking(values,revision)
        if not values['display_name'].strip():raise ValueError('请填写预约人真实姓名')
        groups=self.preferences.snapshot()['groups'];settings=AppSettings.from_env();apply_booking_preferences(settings,values)
        settings.target_date=today() if values['operation_mode']=='scavenge' and values['date_choice']=='今天' else tomorrow()
        settings.court_order=court_order_from_groups(groups);settings.court_tiers=court_tiers_from_groups(groups);settings.excluded_courts=set(groups['excluded'])
        if len(settings.excluded_courts)==32:raise ValueError('所有场地均已禁止预约，请先恢复至少一个场地')
        started=await self.tasks.start(settings,self._make_engine)
        return {'ok':started,'message':'正在启动抢场任务' if started else '已有任务正在运行'}

    async def start_platform(self, row):
        """已授权云指令只适配到原引擎；不复制排序/提交逻辑。"""
        from time import perf_counter
        from utils.platform_client import _settings
        from utils.platform_agent import timestamp
        if self.tasks.busy:return {'ok':False,'message':'本机已有任务正在运行'}
        if self.school and self.school.is_initializing:
            return {'ok':False,'message':'学校浏览器正在准备，请稍后重试'}
        values=deepcopy(row['settings'])
        _settings(values)
        target=datetime.fromisoformat(row['target_date']).date()
        if target not in (today(),tomorrow()) or (values['operation_mode']=='release' and target!=tomorrow()):
            raise ValueError('目标日期已失效，请重新配置任务')
        deadline=timestamp(row['deadline']);created=timestamp(row['created_at'])
        remaining=(deadline-datetime.now(CHINA_TZ)).total_seconds()
        if remaining<=0 or deadline<=created:raise ValueError('远程任务监测期限已到，未启动预约')
        if target==today() and any(s not in future_time_slots() for s in values['time_slots']):
            raise ValueError('所选场次已开场，请重新选择')
        groups=values.pop('court_groups')
        if len(groups['excluded'])==32:raise ValueError('所有场地均已禁止预约')
        settings=AppSettings.from_env();apply_booking_preferences(settings,values)
        settings.target_date=target
        settings.court_order=court_order_from_groups(groups)
        settings.court_tiers=court_tiers_from_groups(groups)
        settings.excluded_courts=set(groups['excluded'])
        # 先通过完整校验，再保存公开偏好；不接收学校凭据。
        self.preferences.save_booking({**values,'date_choice':'今天' if target==today() else '明天'},self.preferences.revision)
        self.preferences.save_courts(groups,self.preferences.revision)
        def factory(*args):
            engine=self._make_engine(*args)
            # 引擎已有该时钟接口；注入指令原始期限，登录/重连不得重置。
            engine._monitor_deadline=perf_counter()+max(0,(deadline-datetime.now(CHINA_TZ)).total_seconds())
            engine._monitor_started_at=row['created_at']
            engine._monitor_deadline_at=row['deadline']
            return engine
        started=await self.tasks.start(settings,factory)
        return {'ok':started,'message':'正在启动抢场任务' if started else '本机已有任务正在运行'}

    def stop(self):
        stopped=self.tasks.stop()
        return {'ok':True,'message':'正在停止监测' if stopped else '当前没有需要停止的任务'}

    async def payment(self,order_id):
        from booking.engine import BookingEngine
        from ui.presentation import merge_verified_record
        record=next((r for r in (self.tasks.result or {}).get('records',[]) if r.get('order_id')==order_id),None)
        if not record:raise ValueError('未找到对应订单，无法核验支付状态')
        updated=await self.tasks.engine.verify_payment_now(order_id) if self.tasks.engine else None
        if updated is None:raise ValueError('订单核验连接尚未就绪，请重新完成学校登录；当前不将订单标记为已支付')
        self.tasks._result(merge_verified_record(self.tasks.result,BookingEngine._record_dict(updated)))
        return {'ok':True,'message':f'学校系统核验结果：{updated.time_slot} · {updated.status}'}
