"""轻量通知队列：最多两条、去重、5秒自动关闭；不持有后台任务。"""
import json
from nicegui import ui


class NotificationCenter:
    def __init__(self):
        self.client = ui.context.client

    def show(self,message,kind='info'):
        kind = kind if kind in ('positive','info','warning','negative') else 'info'
        options = {'message':str(message),'type':kind,'position':'top-right','timeout':0,
            'closeBtn':'✕ 关闭','group':False,'multiLine':False,
            'icon':{'positive':'check_circle','info':'info','warning':'warning_amber','negative':'error_outline'}[kind],
            'classes':f'szu-toast toast-{kind}'}
        # 用 NiceGUI 已内置的 Quasar Notify，在同一个客户端消息中创建/关闭。
        # 避免独立 Vue 通知组件尚未挂载就被服务端关闭的竞态，不引入前端依赖。
        self.client.run_javascript('''(() => {
            const options = OPTIONS;
            const key = options.type + ':' + options.message;
            window.szuToasts ??= [];
            if (window.szuToasts.some(entry => entry.key === key)) return;
            const limit=matchMedia('(max-width:767px)').matches ? 1 : 2;
            while (window.szuToasts.length >= limit) window.szuToasts.shift().dismiss();
            const entry = {key};
            options.onDismiss = () => {
                clearTimeout(entry.timer);
                window.szuToasts = window.szuToasts.filter(item => item !== entry);
            };
            entry.dismiss = Quasar.Notify.create(options);
            // Quasar 内置 timeout 另加1秒入场时长；显式计时保证创建后5秒关闭。
            entry.timer = setTimeout(() => entry.dismiss(), 5000);
            window.szuToasts.push(entry);
        })();'''.replace('OPTIONS',json.dumps(options,ensure_ascii=False)))

    def close(self):
        self.client.run_javascript('''(() => {
            const active = window.szuToasts || []; window.szuToasts = [];
            active.forEach(entry => entry.dismiss());
        })();''')
