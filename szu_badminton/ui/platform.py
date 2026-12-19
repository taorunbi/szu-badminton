"""本人 Windows 的可选账号绑定入口，不包含学校凭据输入。"""
from nicegui import ui

from utils.platform_client import PlatformError
from ui.notifications import NotificationCenter


def build_platform_ui(binding):
    import asyncio
    client=ui.context.client
    from utils.platform_pairing import PairingReturnGate
    return_gate=PairingReturnGate(binding.pairing)
    ui.colors(primary='#0f8f87')
    notices=NotificationCenter()
    with ui.column().classes('w-full max-w-xl mx-auto p-6 gap-4'):
        with ui.row().classes('items-center gap-3'):
            ui.image('/pwa/icon.svg').classes('w-12 h-12 rounded-xl')
            with ui.column().classes('gap-1'):
                ui.label('深羽有约').classes('text-2xl font-bold text-teal-800')
                ui.label('深大羽毛球智能预约助手 · 好场不再错过').classes('text-sm text-slate-600')
        ui.label('平台账号 · 绑定这台电脑').classes('text-2xl font-bold text-teal-800')
        ui.label('本机独立抢场无需登录平台。绑定后，可通过本人 APK 远程控制这台电脑。').classes('text-sm text-slate-600')
        with ui.card().classes('w-full p-5 gap-3'):
            status=ui.label(binding.status).classes('font-semibold text-teal-800')
            account=ui.label().classes('text-sm text-slate-600')
            email=ui.input('平台邮箱').props('outlined type=email autocomplete=username').classes('w-full')
            password=ui.input('平台密码',password=True,password_toggle_button=True).props('outlined autocomplete=current-password').classes('w-full')
            ui.label('这是预约平台账号，不是深大学号密码。登录信息仅保留在本次主机进程中。').classes('text-sm text-slate-600')
            async def login():
                name,secret=email.value.strip(),password.value
                password.set_value('')
                if not name or not secret:
                    notices.show('请填写平台邮箱和密码','warning');return
                login_button.disable()
                try:
                    await binding.login(name,secret)
                    notices.show('本人电脑已绑定平台','positive')
                except (PlatformError,ValueError) as exc:
                    notices.show(str(exc),'warning')
                finally:
                    secret=None
                    refresh()
            async def disconnect():
                disconnect_button.disable()
                try:
                    await binding.disconnect()
                    notices.show('已解除平台连接；学校已有订单保留','info')
                except (PlatformError,ValueError) as exc:
                    notices.show(str(exc),'warning')
                finally:refresh()
            async def register():
                name,secret=email.value.strip(),password.value
                password.set_value('')
                register_button.disable()
                try:
                    result=await binding.register(name,secret)
                    notices.show(result['message'],'info')
                except (PlatformError,ValueError) as exc:
                    notices.show(str(exc),'warning')
                finally:
                    secret=None
                    refresh()
            with ui.row().classes('w-full gap-3'):
                login_button=ui.button('登录并绑定电脑',on_click=login)
                disconnect_button=ui.button('解除本次连接',on_click=disconnect).props('outline color=negative')
            register_button=ui.button('首次使用：注册平台账号',on_click=register).props('flat color=teal')
            ui.label('解除连接会停止本次远控监测；本机独立任务和学校已创建的订单保留。').classes('text-xs text-slate-600')
        ui.button('返回抢场控制台',on_click=lambda:ui.navigate.to('/')).props('flat')
        with ui.card().classes('w-full p-5 gap-3'):
            ui.label('配对本人手机').classes('text-lg font-semibold text-teal-800')
            code_label=ui.label('尚未生成配对码').classes('text-3xl tracking-widest font-bold text-teal-800')
            code_time=ui.label().classes('text-sm text-slate-600')
            pairing_message=ui.label().classes('text-sm text-slate-600')
            async def generate():
                generate_button.disable()
                try:
                    await asyncio.shield(binding.pairing.generate())
                    return_gate.arm(binding.pairing)
                    notices.show('配对码已生成，5分钟内有效','info')
                except (PlatformError,ValueError) as exc:notices.show(str(exc),'warning')
                finally:refresh()
            async def revoke():
                try:
                    await binding.pairing.revoke_code()
                    notices.show('配对码已撤销','info')
                except (PlatformError,ValueError) as exc:notices.show(str(exc),'warning')
            with ui.row().classes('gap-3'):
                generate_button=ui.button('生成6位配对码',on_click=generate)
                ui.button('撤销配对码',on_click=revoke).props('outline')
            ui.label('手机使用相同平台账号登录，选择这台电脑。普通会话最长12小时，可选信任3天。').classes('text-sm text-slate-600')
            with ui.expansion('已授权手机 · 查看与撤销').classes('w-full'):
                controls=ui.column().classes('w-full')
                async def load_controls():
                    try:
                        rows=await binding.pairing.list_controls()
                        controls.clear()
                        with controls:
                            if not rows:ui.label('暂无已授权手机').classes('text-sm text-slate-600')
                            for row in rows:
                                with ui.row().classes('w-full items-center justify-between'):
                                    ui.label(str(row.get('label','手机')))
                                    ui.label('已撤销' if row.get('revoked') else ('信任3天' if row.get('trusted') else '临时会话')).classes('text-sm')
                                    async def remove(control=row['id']):
                                        await binding.pairing.revoke_control(control)
                                        await load_controls()
                                        notices.show('手机授权已撤销；已接收任务保留','info')
                                    ui.button('撤销授权',on_click=remove).props('flat color=negative')
                    except (PlatformError,ValueError) as exc:notices.show(str(exc),'warning')
                ui.button('刷新授权列表',on_click=load_controls).props('flat')
        with ui.card().classes('w-full p-5 gap-3'):
            ui.label('待人工核验的远控任务').classes('text-lg font-semibold text-teal-800')
            ui.label('若远控任务因电脑断网或休眠进入待核验状态，同日期会被锁定以防重复下单。请先到学校“我的预约”确认订单后，再在此处解除锁定。').classes('text-sm text-slate-600')
            review_list=ui.column().classes('w-full gap-2')
            async def load_reviews():
                try:
                    rows=await binding.list_needs_review_tasks()
                    review_list.clear()
                    with review_list:
                        if not rows:
                            ui.label('当前没有待核验的远控任务').classes('text-sm text-slate-600')
                        for row in rows:
                            with ui.row().classes('w-full items-center justify-between gap-2'):
                                target_date=str(row.get('target_date','未知日期'))
                                snap_status=str((row.get('snapshot') or {}).get('status') or '连接中断，待核验')
                                ui.label(f'{target_date} · {snap_status}').classes('text-sm')
                                def open_confirm(task_id=row['id'],date_label=target_date):
                                    with ui.dialog() as dlg, ui.card():
                                        ui.label('确认解除待核验状态？').classes('text-lg font-semibold')
                                        ui.label(f'请确认您已检查学校 {date_label} 的“我的预约”订单。解除后不会取消任何学校订单，并允许重新发起同日远控任务。')
                                        async def do_clear():
                                            dlg.close()
                                            try:
                                                await binding.acknowledge_review(task_id)
                                                notices.show('已解除待核验状态；学校已有订单保留','positive')
                                                await load_reviews()
                                            except (PlatformError,ValueError) as exc:
                                                notices.show(str(exc),'warning')
                                        with ui.row():
                                            ui.button('取消',on_click=dlg.close).props('flat')
                                            ui.button('已核对，确认解除',on_click=do_clear,color='primary')
                                    dlg.open()
                                ui.button('我已核对 · 解除待核验',on_click=open_confirm).props('outline color=teal')
                except (PlatformError,ValueError) as exc:
                    notices.show(str(exc),'warning')
            ui.button('刷新待核验任务',on_click=load_reviews).props('flat')
        async def poll_pairing():
            try:
                await binding.pairing.refresh_from_view()
                if client.is_deleted or not client.has_socket_connection:return
                pair=binding.pairing
                if return_gate.consume(pair):
                    notices.show('设备配对成功，即将返回控制台','positive')
                    ui.timer(1,lambda:ui.navigate.to('/'),once=True)
            except (PlatformError,ValueError):
                if not client.is_deleted:
                    pairing_message.set_text('配对结果暂未同步，请检查平台连接；未判定成功')
        def refresh():
            if client.is_deleted:return
            status.set_text(binding.status)
            account.set_text(f'平台账号：{binding.email}' if binding.email else '尚未登录平台')
            login_button.set_enabled(not binding.connected and not binding._lock.locked())
            register_button.set_enabled(not binding.connected and not binding._lock.locked())
            disconnect_button.set_enabled(binding.client is not None and not binding._lock.locked())
            pair=binding.pairing
            generate_button.set_enabled(binding.connected and not pair._lock.locked())
            code_label.set_text(pair.code if pair.code and pair.remaining>0 and not pair.completed else ('设备配对成功' if pair.completed else '请生成配对码'))
            code_time.set_text(f'剩余 {pair.remaining//60:02d}:{pair.remaining%60:02d}' if pair.code and pair.remaining>0 and not pair.completed else '')
            pairing_message.set_text(pair.message)
        refresh()
        timer=ui.timer(1,refresh)
        polling=ui.timer(2,poll_pairing)
        ui.context.client.on_disconnect(lambda:[setattr(t,'active',False) for t in (timer,polling)])
        ui.context.client.on_connect(lambda:[setattr(t,'active',True) for t in (timer,polling)])
        ui.context.client.on_delete(lambda:[setattr(t,'active',False) for t in (timer,polling)])
