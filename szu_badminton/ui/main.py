from __future__ import annotations

import asyncio
import os
from copy import deepcopy
from datetime import datetime, timedelta

from nicegui import ui

from booking.engine import BookingEngine
from booking.availability import normalize_court_name
from booking.task_service import task_service, STATE_LABELS
from booking.models import BookingRecord
from booking.payment import (
    EXPIRED_MARKERS,
    cancellation_allowed,
    is_paid_status,
    is_pending_status,
    payment_seconds_remaining,
)
from booking.payment_checker import PaymentStatusChecker
from config.preferences import (
    court_order_from_groups,
    court_tiers_from_groups,
    load_court_groups,
    save_court_groups,
    load_booking_settings,
    save_booking_settings,
    apply_booking_preferences,
)
from config.settings import (
    AppSettings,
    CHINA_TZ,
    LOG_DIR,
    MONITOR_DURATION_OPTIONS,
    TIME_SLOTS,
    future_time_slots,
    expected_release_at,
    preferred_second_slot,
    second_slot_options,
    today,
    tomorrow,
)
from ui.presentation import (
    RebookPromptState,
    format_user_log,
    merge_verified_record,
    missing_status_badge,
    payment_order_display,
    result_heading,
    success_message,
)
from ui.notifications import NotificationCenter
from ui.mobile import add_mobile_assets
from ui.shared_preferences import SharedPreferences, PreferenceConflict
from utils.logging import build_logger


APP_VERSION = "v1.21.1"
connection_service = None
school_login_service = None
MODE_RELEASE = "集中抢场"
MODE_SCAVENGE = "持续捡漏"
SINGLE_SLOT = "不选择第二时间段"
preferences_service = SharedPreferences(is_busy=lambda:task_service.busy)


def build_ui() -> None:
    client = ui.context.client
    is_host=True
    settings = AppSettings.from_env()
    initial_preferences = preferences_service.snapshot()
    saved_booking = initial_preferences['booking']
    apply_booking_preferences(settings, saved_booking)
    if task_service.busy and task_service.settings:
        settings = deepcopy(task_service.settings)
        saved_booking = {**saved_booking, "date_choice": "今天" if settings.target_date == today() else "明天"}
    court_groups = initial_preferences['groups']
    settings.court_order = court_order_from_groups(court_groups)
    settings.court_tiers = court_tiers_from_groups(court_groups)
    settings.excluded_courts = set(court_groups["excluded"])
    runtime: dict = {
        "engine": task_service.engine,
        "task": task_service.task,
        "result": None,
        "syncing_slots": False,
        "slot_signature": None,
        "payment_warning_notified": task_service.payment_warning_notified,
        "payment_checks": set(),
        "payment_tasks": set(),
        "payment_feedback": {},
        "court_groups": court_groups,
        "rebook_slot": None,
        "rebook_timer": None,
        "rebook_queue": [],
        "rebook_prompt": RebookPromptState(),
        "rebook_deadline": None,
        "has_run": task_service.settings is not None,
        "cancel_prompt_seen": set(),
        "visible_logs": [],
        "payment_views": {},
        "preference_revision":initial_preferences['revision'],
        "mobile":False,
    }

    notifications = NotificationCenter()
    ui.add_head_html(f"<script>window.szuPreferenceRevision={initial_preferences['revision']};</script>")
    def notify_user(message: str, type: str = "info") -> None:
        """所有底部提示均可手动关闭，并在无操作时 5 秒后收起。"""
        notifications.show(message,type)

    ui.add_head_html(
        """
        <style>
          body { background: #f5f7fb; color: #172033; }
          .hero { background: linear-gradient(135deg,#0f766e,#155e75); color:white; border-radius:22px; }
          .card { background:white; border:1px solid #e7ebf2; border-radius:18px; box-shadow:0 10px 30px rgba(20,35,60,.06); }
          .metric { background:#f8fafc; border:1px solid #e5eaf1; border-radius:14px; }
          .q-field--outlined .q-field__control { border-radius:12px; }
          @keyframes softPulse { 0%,100% { opacity:.55; transform:scale(.96) } 50% { opacity:1; transform:scale(1) } }
          @keyframes resultEnter { from { opacity:0; transform:translateY(8px) } to { opacity:1; transform:translateY(0) } }
          @keyframes scanPulse { 0%,100% { opacity:.65 } 50% { opacity:1 } }
          @keyframes settle { from { transform:scale(.96) } to { transform:scale(1) } }
          .running-dot { animation:softPulse 1.1s ease-in-out infinite; }
          .scanning-pulse { animation:scanPulse 1.2s ease-in-out infinite; }
          .result-enter { animation:resultEnter .28s ease-out both; }
          .card { transition:transform .2s ease, box-shadow .2s ease; }
          .card:hover { box-shadow:0 14px 34px rgba(20,35,60,.09); }
          .action-button { transition:transform .16s ease, filter .16s ease; }
          .action-button:hover { transform:translateY(-1px); filter:brightness(1.04); }
          .court-chip { user-select:none; cursor:grab; flex:1 1 54px; min-width:44px; max-width:82px; justify-content:center; }
          .court-chip:active { cursor:grabbing; }
          .court-chip { animation:settle .2s ease-out; transition:transform .16s ease, box-shadow .16s ease; }
          .court-chip:hover { transform:translateY(-2px); box-shadow:0 5px 12px rgba(15,118,110,.18); }
          .priority-track { display:flex; flex-wrap:wrap; align-content:flex-start; overflow-x:hidden; }
          .user-log { background:linear-gradient(145deg,#f8fafc,#eef6f6); color:#334155; border:1px solid #dce7e7; }
          .q-notification__actions .q-btn { background:rgba(255,255,255,.24); border:1px solid rgba(255,255,255,.72); border-radius:9px; padding:4px 11px; font-weight:800; }
          .q-notification__actions .q-btn:hover { background:rgba(255,255,255,.38); }
          .payment-order { background:linear-gradient(145deg,#fffaf0,#ffffff); border:1px solid #f4d9a4; border-radius:14px; }
          .payment-order-paid { background:linear-gradient(145deg,#ecfdf5,#ffffff); border:1px solid #99e3c7; border-radius:14px; }
          .success-banner { background:linear-gradient(135deg,#ecfdf5,#f0fdfa); border:1px solid #99e3c7; border-radius:14px; }
          .q-field, .q-card, .metric, .card { min-width:0; }
          .card, .metric, .q-notification { overflow-wrap:anywhere; }
          body { font-size:14px; }
          .text-xs { font-size:13px!important; line-height:1.5; }
          .text-slate-400,.text-slate-500 { color:#64748b!important; }
          .dashboard-grid { display:grid; grid-template-columns:minmax(380px,.95fr) minmax(460px,1.25fr); align-items:stretch; gap:20px; }
          .dashboard-grid>.config-card { width:100%; }
          /* 左配置与右侧主信息共同占据第一行，日志独立，不拉高左栏。 */
          .primary-stack { align-self:stretch; }
          .primary-stack>.results-card { flex:1; }
          .dashboard-grid>.log-card { grid-column:2; }
          .card { border-radius:16px; padding:20px; gap:14px; box-shadow:0 5px 22px rgba(20,35,60,.045); }
          .hero { border-radius:18px; padding:22px 26px; }
          .summary-row { gap:16px; }
          .summary-row>.summary-item { flex:1; min-width:0; }
          .summary-row>.summary-item+ .summary-item { border-left:1px solid #e2e8f0; padding-left:18px; }
          .summary-value { font-size:18px; line-height:1.4; }
          .config-card .q-field__control { height:48px; min-height:48px; }
          .config-card .q-field__native { min-height:0; }
          .config-card .q-field__marginal { height:48px; }
          .config-card .q-toggle__label { font-size:14px; }
          .config-fields { display:grid; grid-template-columns:1fr 1fr; gap:12px; }
          .name-field { border:1px solid transparent; border-radius:12px; padding:0; }
          .name-field-invalid { border-color:#f5cf87; background:#fffbeb; padding:10px; }
          .name-field-invalid .q-field__control { background:white; }
          .actions .q-btn { min-height:44px; border-radius:10px; }
          .court-summary { display:flex; flex-wrap:wrap; gap:8px; }
          .court-summary .q-badge { background:#f0fdfa!important; color:#115e59!important; font-size:13px; padding:6px 9px; border-radius:7px; }
          .court-summary .excluded-count { background:#fff1f2!important; color:#9f1239!important; }
          .court-manager-grid { display:grid; grid-template-columns:1fr 1fr; gap:16px; width:100%; }
          .court-group { border:1px solid #e2e8f0; border-radius:14px; padding:14px; background:#fbfcfd; }
          .court-group-excluded { border-color:#fecdd3; background:#fff7f8; }
          .court-group .priority-track { background:transparent; border:0; padding:4px 0; min-height:78px; }
          .court-chip { min-height:34px; border-radius:8px; }
          .court-group-excluded .court-chip { background:#be5364!important; }
          .sortable-chosen { box-shadow:0 0 0 3px rgba(13,148,136,.25); }
          .sortable-ghost { opacity:.35; }
          .result-slot { padding:12px 14px; }
          .result-success { background:linear-gradient(135deg,#f0fdf8,#f8fffd); border-color:#b8e3d3; }
          .court-code { font-size:28px; font-weight:800; color:#0f766e; line-height:1.1; min-width:50px; }
          .result-time { font-size:17px; font-weight:700; color:#1e293b; }
          .result-success .q-badge { padding:6px 10px; border-radius:7px; font-size:14px; }
          .result-progress { background:#f0fdfa!important; color:#0f766e!important; padding:6px 9px; font-size:13px; }
          .result-progress-complete { border:1px solid #9cd9c6; }
          .recent-log-line { width:100%; font-size:13px; line-height:1.55; }
          .payment-order { padding:12px 14px; gap:8px; min-width:0; width:100%; }
          .payment-order-paid { padding:9px 14px; gap:4px; min-width:0; width:100%; }
          .payment-clock { font-size:26px; line-height:1.15; }
          .section-title { font-size:17px; font-weight:700; color:#1e293b; }
          .q-dialog .q-card { border-radius:16px; }
          .szu-toast { width:380px; max-width:calc(100vw - 32px); padding:12px 14px; border:1px solid; border-radius:14px; box-shadow:0 8px 28px rgba(15,45,55,.12); transition:transform .18s ease,opacity .18s ease; }
          /* NiceGUI 的 Quasar important 样式有独立层；使用已声明的首层正确覆盖。 */
          @layer theme {
          .szu-toast.toast-positive { background:#f0fdf8!important; color:#115e59!important; border-color:#b8e3d3!important; }
          .szu-toast.toast-info { background:#f0f7fb!important; color:#164e63!important; border-color:#c7e2ed!important; }
          .szu-toast.toast-warning { background:#fffaf0!important; color:#92400e!important; border-color:#f4d9a4!important; }
          .szu-toast.toast-negative { background:#fff3f5!important; color:#9f1239!important; border-color:#efc4ce!important; }
          .q-field--disabled .q-field__control>div { opacity:1!important; }
          .q-field--disabled .q-field__native,.q-field--disabled .q-field__label { opacity:1!important; color:#334155!important; }
          }
          .szu-toast .q-notification__message { font-size:14px; line-height:1.5; overflow-wrap:anywhere; }
          .szu-toast .q-notification__icon { font-size:22px; align-self:center; margin-right:10px; }
          .szu-toast .q-notification__actions .q-btn { color:inherit; background:rgba(255,255,255,.65)!important; border:1px solid currentColor; padding:3px 9px; font-weight:700; border-radius:8px; }
          .q-btn { border-radius:9px; }
          .q-field--disabled { opacity:1!important; }
          .q-toggle.disabled { opacity:1!important; }
          .q-toggle.disabled .q-toggle__label { color:#334155!important; }
          .q-toggle.disabled .q-toggle__inner--truthy { color:#0f8f87!important; }
          .q-toggle.disabled .q-toggle__inner--truthy .q-toggle__track { opacity:.45; }
          .q-toggle.disabled .q-toggle__inner--falsy { color:#94a3b8!important; }
          .q-field--disabled .q-field__native,.q-field--disabled .q-field__label { opacity:1!important; color:#334155!important; }
          @media(min-width:1700px) { .dashboard-grid { grid-template-columns:minmax(460px,1fr) minmax(600px,1.25fr); } }
          @media(max-width:1000px) { .dashboard-grid { grid-template-columns:1fr; } .dashboard-grid>.log-card { grid-column:1; } }
          @media(max-width:600px) { .summary-row { flex-direction:column; } .summary-row>.card { flex-basis:auto; min-height:155px; } .card { min-width:0!important; width:100%; padding:16px; } .payment-order,.payment-order-paid { min-width:0!important; } .court-chip { flex-basis:44px; min-width:38px; } .q-btn { white-space:normal; } }
        </style>
        """
    )

    add_mobile_assets()
    ui.colors(primary='#0f766e', secondary='#155e75', accent='#0d9488', positive='#0f766e', negative='#be3455')
    with ui.column().classes("app-shell w-full max-w-[1480px] mx-auto p-6 gap-5").props('data-view=booking') as shell:
        with ui.row().classes("hero w-full items-center justify-between"):
            with ui.row().classes('items-center gap-3'):
                ui.image('/pwa/icon.svg').classes('w-14 h-14 rounded-xl').props('alt="深羽有约 szu羽毛球标志"')
                with ui.column().classes("gap-1"):
                    ui.label("深羽有约").classes("text-2xl font-bold")
                    ui.label("深大羽毛球智能预约助手").classes("text-sm opacity-90")
                    ui.label("好场不再错过").classes("text-sm opacity-90")
            with ui.row().classes("items-center gap-4"):
                date_label = ui.label(f"预约日期  {tomorrow().isoformat()}").classes("text-base font-medium")
                if connection_service:
                    from utils.access import access_context
                    request = client.request
                    try:
                        is_host = bool(request and access_context(request.scope,connection_service)['admin'])
                    except ValueError:
                        is_host = False
                    if is_host:
                        ui.button('手机连接',icon='qr_code_2',on_click=lambda:ui.navigate.to('/connection')).props('flat color=white').tooltip('固定地址、二维码和设备配对')
                    ui.button('学校账号登录',icon='login',on_click=lambda:ui.navigate.to('/school/login')).props('flat color=white').tooltip('已认证HTTPS设备可操作主机学校认证页')
                ui.button(icon='info_outline', on_click=lambda: about_dialog.open()).props('flat round color=white').tooltip('关于与运行说明')

        with ui.row().classes("dashboard-grid w-full"):
            with ui.column().classes("card config-card w-full"):
                with ui.row().classes('w-full items-center justify-between'):
                    ui.label("预约配置").classes("section-title")
                    ui.label("修改自动保存").classes('text-xs text-slate-500')
                with ui.row().classes("config-fields w-full"):
                    operation_mode = ui.select(
                        [MODE_RELEASE, MODE_SCAVENGE], value=MODE_SCAVENGE if settings.operation_mode == "scavenge" else MODE_RELEASE, label="运行模式"
                    ).props("outlined").classes("flex-1")
                    booking_date = ui.select(
                        ["今天", "明天"] if settings.operation_mode == "scavenge" else ["明天"],
                        value="今天" if settings.operation_mode == "scavenge" and saved_booking.get("date_choice") == "今天" else "明天", label="预约日期"
                    ).props("outlined").classes("flex-1")
                mode_help = ui.label("集中抢场只预约明天场次，请在放场前提前启动。").classes(
                    "text-xs text-slate-500"
                )
                with ui.column().classes("name-field w-full gap-1") as name_container:
                    display_name = ui.input(
                        label='预约人姓名 · 必填',
                        placeholder="请填写与校园账号一致的真实姓名",
                        value=settings.display_name,
                        validation={"请填写预约人真实姓名": lambda value: bool((value or "").strip())},
                    ).props("outlined color=primary hide-bottom-space").classes("w-full")
                    name_warning = ui.label("请填写与校园账号一致的真实姓名").classes("name-warning text-xs text-amber-800")
                with ui.row().classes("config-fields w-full"):
                    slot1 = ui.select(TIME_SLOTS, value=settings.time_slots[0], label="时间段一").props("outlined").classes("flex-1")
                    initial_slot2 = preferred_second_slot(settings.time_slots[0], settings.time_slots[1]) if len(settings.time_slots) > 1 else SINGLE_SLOT
                    slot2 = ui.select(
                        [SINGLE_SLOT, *second_slot_options(settings.time_slots[0])],
                        value=initial_slot2,
                        label="时间段二",
                    ).props("outlined").classes("flex-1")
                empty_slots = ui.label("").classes("text-sm text-amber-700")
                empty_slots.set_visibility(False)
                slot_rule_warning = ui.label("").classes("text-sm font-medium text-rose-700")
                slot_rule_warning.set_visibility(False)
                with ui.column().classes("w-full gap-0"):
                    allow_different = ui.switch("允许不同场地", value=settings.allow_different_courts)
                    allow_single = ui.switch("允许单时段保底（默认开启）", value=settings.allow_single_fallback)
                ui.label("优先两时段，暂时无法同时预约时可先抢一个、继续补齐。").classes("text-xs text-slate-500")
                allow_single.tooltip("关闭保底只是不主动选择单场；两次提交仍可能部分成功，已创建订单不会取消。")
                duration_label = next(
                    (
                        label
                        for label, seconds in MONITOR_DURATION_OPTIONS.items()
                        if seconds == settings.monitor_duration_seconds
                    ),
                    "60 分钟",
                )
                monitor_duration = ui.select(
                    list(MONITOR_DURATION_OPTIONS),
                    value=duration_label,
                    label="捡漏持续监测时长",
                ).props("outlined").classes("w-full")
                with ui.column().classes('w-full gap-2 border-t border-slate-200 pt-3'):
                    with ui.row().classes('w-full items-center justify-between'):
                        ui.label('场地偏好').classes('font-semibold text-slate-700')
                    ui.button('管理场地',icon='tune',on_click=lambda:open_courts()).props('flat dense color=primary')
                    with ui.row().classes('court-summary w-full'):
                        group_counts = {key: ui.badge(f'{label} {len(court_groups[key])}',color=None,text_color='#9f1239' if key=='excluded' else '#115e59').style('background:#fff1f2' if key=='excluded' else 'background:#f0fdfa').classes('excluded-count' if key == 'excluded' else '')
                            for key,label in (('high','最高'),('normal','普通'),('low','最低'),('excluded','禁止'))}
                with ui.row().classes("actions w-full gap-3 pt-3 border-t border-slate-200"):
                    start_button = ui.button("开始抢场", icon="rocket_launch").classes(
                        "action-button flex-1"
                    )
                    start_button.tooltip("按当前配置持续监测，并在发现空场时创建预约订单")
                    stop_button = ui.button("停止监测", icon="stop").props("outline color=negative").classes(
                        "action-button flex-1"
                    )
                    stop_button.tooltip("安全停止后续监测；已经创建的订单不会被取消")
                    stop_button.disable()

            with ui.column().classes("primary-stack w-full min-w-0 gap-4"):
                with ui.row().classes('card summary-row w-full items-stretch'):
                    with ui.column().classes('summary-item gap-2'):
                        with ui.row().classes('w-full items-center justify-between'):
                            ui.label('运行状态').classes('text-sm text-slate-500')
                            with ui.row().classes('items-center gap-2'):
                                run_spinner = ui.spinner(size='sm',color='teal').classes('running-dot')
                                run_state_badge = ui.badge('已停止',color='grey')
                            run_spinner.set_visibility(False)
                        status_label = ui.label('未启动').classes('summary-value font-semibold text-slate-800')
                        with ui.row().classes('items-center gap-2'):
                            ui.label('登录：').classes('text-xs text-slate-500')
                            login_badge = ui.badge('未检测',color='grey')
                    with ui.column().classes('summary-item gap-2'):
                        release_title = ui.label('预计放场').classes('text-sm text-slate-500')
                        countdown_label = ui.label('--:--:--').classes('summary-value font-semibold text-teal-700')
                        release_hint = ui.label('提前启动，出现空场后立即尝试').classes('text-xs text-slate-500')
                with ui.column().classes("card results-card w-full"):
                    with ui.row().classes('w-full items-center justify-between'):
                        ui.label("预约结果").classes("section-title")
                        result_progress = ui.badge(color=None).classes('result-progress')
                    result_area = ui.column().classes("w-full gap-2 result-enter")
                with ui.column().classes("card payment-card w-full") as payment_card:
                    with ui.row().classes("w-full items-center justify-between"):
                        ui.label("支付提醒").classes("section-title")
                        ui.icon("schedule",color="amber-700")
                    payment_orders_area = ui.column().classes("w-full gap-2")
                    payment_hint = ui.label('不会自动支付；请到学校系统完成付款。').classes('text-xs text-slate-500')
                    payment_card.set_visibility(False)
            with ui.column().classes("card log-card w-full gap-2"):
                with ui.row().classes("w-full justify-between items-center"):
                    ui.label("运行日志").classes("section-title")
                    ui.icon('history',color='teal')
                recent_logs = ui.column().classes('w-full gap-1')
                with recent_logs:
                    ui.label('暂无运行记录').classes('text-sm text-slate-500')
                with ui.expansion('查看完整日志',icon='unfold_more').classes('w-full text-sm') as log_expansion:
                    log_view = ui.log(max_lines=200).classes('full-log user-log w-full h-[220px] rounded-xl p-3 text-sm leading-relaxed')
                log_expansion.set_visibility(False)

        mobile_court_page = ui.column().classes('mobile-court-page w-full gap-3')

    def mobile_view(view):
        shell.props(f'data-view={view}')
        for key,button in mobile_tabs.items():
            button.classes(add='active' if key==view else '',remove='' if key==view else 'active')
        client.run_javascript('window.scrollTo(0,0)')

    def open_courts():
        if runtime['mobile']: mobile_view('courts')
        else: court_dialog.open()

    with ui.row().classes('mobile-nav'):
        mobile_tabs = {key:ui.button(label,icon=icon,on_click=lambda k=key:mobile_view(k)).props('flat').classes('active' if key=='booking' else '')
            for key,label,icon in (('booking','预约','event_available'),('courts','场地','grid_view'),('records','记录','receipt_long'))}

    with ui.dialog() as about_dialog, ui.card().classes('w-[480px] max-w-[95vw]'):
        ui.image('/pwa/icon.svg').classes('w-16 h-16 rounded-2xl')
        ui.label('深羽有约').classes('section-title')
        ui.label('深大羽毛球智能预约助手 · 好场不再错过').classes('text-sm text-teal-800')
        ui.label(f'{APP_VERSION} · 本地端口 {os.getenv("SZU_UI_PORT", "8102")}').classes('text-sm text-slate-600')
        ui.label('刷新或关闭控制台页面不会中断任务；关闭启动窗口才会退出程序。').classes('text-sm text-slate-600')
        ui.label('每个用户每个目标日期最多两个不同时段；支付与取消以学校系统为准。').classes('text-sm text-slate-600')
        ui.label('已认证HTTPS手机可点击“学校账号登录”操作主机认证页面；学校输入值不保存到手机配置。').classes('text-sm text-slate-600')
        ui.label('手机远控使用原统一平台账号和设备配对，无需自行配置公网域名。主机关机、休眠或退出时，Windows任务无法继续。').classes('text-sm text-slate-600')
        ui.label('HTTPS 下可用浏览器“添加到主屏幕”；局域网 HTTP 使用普通网页。没有后台手机推送。').classes('text-sm text-slate-600')
        if connection_service and not is_host:
            ui.button('退出此设备',icon='logout',on_click=lambda:ui.navigate.to('/connect/exit')).props('outline color=negative')
        ui.button('关闭',on_click=about_dialog.close).props('flat color=primary').classes('self-end')

    with ui.dialog() as court_dialog, ui.card().classes("court-manager w-[980px] max-w-[95vw]") as court_manager:
            with ui.row().classes("w-full items-center justify-between gap-3"):
                with ui.column().classes("gap-0"):
                    ui.label("管理场地").classes("section-title")
                    ui.label("组内从左到右排序；跨组可调整优先级。拖入禁止区排除，拖回恢复。未提交的预约即时生效。").classes(
                        "text-xs text-slate-500"
                    )
                ui.button(icon='close',on_click=court_dialog.close).props('flat round color=grey-7').classes('court-manager-close').tooltip('关闭场地管理')

            priority_rows: dict[int, str] = {}
            court_items: dict[int, str] = {}
            group_meta = (
                ("high", "最高优先", "teal"),
                ("normal", "普通优先", "blue-grey"),
                ("low", "最低优先", "grey"),
                ("excluded", "禁止预约", "negative"),
            )
            group_labels = {key: label for key, label, _ in group_meta}
            group_colors = {key: color for key, _, color in group_meta}
            group_empty = {}
            tracks = {}
            chips = {}

            def create_priority_track(key: str, label: str, color: str) -> None:
                ui.label(label).classes("font-semibold text-slate-700")
                group_empty[key] = ui.label('暂无排除场地，可拖入这里' if key == 'excluded' else '此组暂无场地，可从其他组拖入').classes('text-xs text-slate-500')
                group_empty[key].set_visibility(not runtime['court_groups'][key])
                row = ui.row(wrap=True).classes(
                    "priority-track w-full min-h-[58px] gap-2 items-center "
                    "bg-slate-50 border border-slate-200 rounded-xl p-3"
                )
                if key == "excluded":
                    row.classes("border-dashed border-rose-300 bg-rose-50")
                    row.tooltip("将不想预约的场地拖到这里；此区场地不会作为任何兜底候选")
                priority_rows[row.id] = key
                tracks[key] = row
                with row:
                    for court in runtime["court_groups"][key]:
                        badge = ui.badge(color=color).classes("court-chip px-2 py-2 text-sm")
                        court_items[badge.id] = court
                        chips[court] = badge
                        badge.props(f'tabindex=0 role=button aria-label="移动场地 {court}"')
                        choice_js = f"()=>emitEvent('szuCourtChoice',{{court:'{court}',revision:window.szuPreferenceRevision}})"
                        badge.on('click',js_handler=choice_js)
                        badge.on('keydown.enter',js_handler=choice_js)
                        with badge:
                            ui.icon("drag_indicator", size="xs").classes("drag-handle mr-1")
                            ui.label(court).classes("drag-handle")

                def on_sort(event) -> None:
                    args = event.args
                    if args['from_id'] == args['to_id'] and args['old_index'] == args['new_index']:
                        return  # 未改变位置的拖拽不误报保存成功。
                    try:
                        source_key = priority_rows[args['from_id']]
                        target_key = priority_rows[args['to_id']]
                        court = court_items[args['item_id']]
                        groups = deepcopy(runtime["court_groups"])
                        groups[source_key].remove(court)
                        groups[target_key].insert(args['new_index'], court)
                        preferences_service.save_courts(groups,args.get('revision',-1))
                        notify_user("场地顺序已更新" if source_key == target_key else f"{court} 已调整为{group_labels[target_key]}", type="positive")
                    except (OSError, KeyError, ValueError):
                        receive_preferences(preferences_service.snapshot(),force_courts=True)
                        notify_user('场地调整未保存；设置可能已被其他设备更新，请重试或检查目录写入权限',type='negative')

                controller = row.make_sortable(
                    handle=".drag-handle",
                    animation=0.2,
                    group="court-priority",
                    options={'delay':220,'delayOnTouchOnly':True,'touchStartThreshold':6,'fallbackTolerance':6},
                )
                row.on('sortend',on_sort,js_handler="e=>emit({...e.detail,revision:window.szuDragRevision ?? window.szuPreferenceRevision})")
                # NiceGUI默认把控制器挂在页面根节点；弹窗内容按需挂载，
                # 控制器必须随同分组挂载/卸载，才能在每次打开时找到真实拖拽容器。
                controller.move(row.parent_slot.parent)

            with ui.row().classes('court-manager-grid'):
                for group_key, group_label, group_color in group_meta:
                    with ui.column().classes('court-group w-full gap-2' + (' court-group-excluded' if group_key == 'excluded' else '')):
                        create_priority_track(group_key, group_label, group_color)
            ui.label('长按拖动手柄；也可点击场地选择分组或前后移动。').classes('text-xs text-slate-500')
            ui.button('完成',on_click=court_dialog.close).props('color=primary').classes('court-manager-done self-end')

    def open_court_choice(event):
        court = event.args.get('court')
        revision = event.args.get('revision',-1)
        if court not in chips or revision != preferences_service.revision:
            receive_preferences(preferences_service.snapshot())
            notify_user('场地设置已在其他设备更新，请重新选择',type='warning')
            return
        runtime['selected_court'] = court
        runtime['court_choice_revision'] = revision
        court_choice_title.set_text(f'调整场地 {court}')
        court_choice.open()

    def move_selected(target=None,delta=0):
        court = runtime['selected_court']
        groups = runtime['court_groups']
        source = next(k for k,v in groups.items() if court in v)
        index = max(0,groups[source].index(court)+delta) if target is None else len(groups[target])
        try:
            preferences_service.move_court(court,target or source,index,runtime['court_choice_revision'])
            notify_user('场地顺序已更新' if target is None or target==source else f'{court} 已调整为{group_labels[target]}',type='positive')
        except (OSError,ValueError) as exc:
            receive_preferences(preferences_service.snapshot())
            notify_user(f'场地调整未保存：{exc}',type='negative')
        court_choice.close()

    ui.on('szuCourtChoice',open_court_choice)

    with ui.dialog() as court_choice,ui.card().classes('w-[400px] max-w-[95vw]'):
        court_choice_title = ui.label().classes('section-title')
        ui.label('选择分组将移到该组末尾；同组可逐位调整顺序。').classes('text-sm text-slate-500')
        with ui.row().classes('w-full gap-2'):
            for key,label,_ in group_meta:
                ui.button(label,on_click=lambda k=key:move_selected(k)).props('outline color=negative' if key=='excluded' else 'outline color=primary').classes('flex-1 min-w-[130px]')
        with ui.row().classes('w-full gap-2'):
            ui.button('前移一位',icon='arrow_back',on_click=lambda:move_selected(delta=-1)).props('flat')
            ui.button('后移一位',icon='arrow_forward',on_click=lambda:move_selected(delta=1)).props('flat')
        ui.button('关闭',on_click=court_choice.close).props('flat').classes('self-end')

    def update_viewport(event):
        mobile = bool(event.args.get('mobile'))
        if mobile != runtime['mobile']:
            court_dialog.close()
            court_manager.move(mobile_court_page if mobile else court_dialog)
            runtime['mobile'] = mobile

    ui.on('szuViewport',update_viewport)
    async def setup_viewport():
        await client.connected()
        client.run_javascript("(() => { const q=matchMedia('(max-width:767px)'); const update=()=>emitEvent('szuViewport',{mobile:q.matches}); update();q.addEventListener('change',update); })()")
    ui.timer(.1,setup_viewport,once=True)

    def selected_target_date():
        if task_service.busy and task_service.settings:
            return task_service.settings.target_date
        if booking_date.value == "今天":
            return today()
        return tomorrow()

    def update_name_style() -> None:
        missing = not (display_name.value or '').strip()
        name_container.classes(add='name-field-invalid' if missing else '', remove='' if missing else 'name-field-invalid')
        name_warning.set_visibility(missing)

    display_name.on_value_change(lambda _: update_name_style())
    update_name_style()

    def selectable_slots() -> list[str]:
        if booking_date.value == "今天":
            return future_time_slots()
        return list(TIME_SLOTS)

    def update_slot_rule_warning() -> None:
        selected = [slot1.value]
        if slot2.value and slot2.value != SINGLE_SLOT:
            selected.append(slot2.value)
        target_text = selected_target_date().isoformat()
        locked = [slot for slot in selected if slot and not cancellation_allowed(target_text, slot)]
        if locked:
            slot_rule_warning.set_text(
                f"提示：{'、'.join(locked)} 距离开场已不足 30 分钟；仍可预约，但预约成功后学校不允许取消。"
            )
            slot_rule_warning.set_visibility(True)
        else:
            slot_rule_warning.set_visibility(False)

    def refresh_slot_options() -> None:
        """按模式和当前时间刷新场次，并处理开场边界。"""
        if runtime["syncing_slots"]:
            return
        task = runtime.get("task")
        if task_service.busy:
            return  # 执行中的时段保持不变，避免界面与已启动任务不一致。
        runtime["syncing_slots"] = True
        try:
            available = selectable_slots()
            runtime["slot_signature"] = tuple(available)
            is_scavenge = operation_mode.value == MODE_SCAVENGE
            monitor_duration.set_visibility(is_scavenge)
            mode_help.set_text(
                "持续捡漏：默认监测明天，也可选择今天尚未开场的场次。"
                if is_scavenge
                else "集中抢场只预约明天场次，请在放场前提前启动。"
            )
            date_label.set_text(f"预约日期  {selected_target_date().isoformat()}")

            if not available:
                slot1.set_options([], value=None)
                slot2.set_options([], value=None)
                empty_slots.set_text("今天已无尚未开场的可选场次")
                empty_slots.set_visibility(True)
                start_button.disable()
                return

            empty_slots.set_visibility(False)
            task = runtime.get("task")
            if task and not task.done():
                start_button.disable()
            else:
                start_button.enable()
            first_value = slot1.value if slot1.value in available else available[0]
            slot1.set_options(available, value=first_value)
            second_options = second_slot_options(first_value, available)
            display_options = [SINGLE_SLOT, *second_options]
            second_value = slot2.value if slot2.value in display_options else (
                preferred_second_slot(first_value, None, available) or SINGLE_SLOT
            )
            slot2.set_options(display_options, value=second_value)
            update_slot_rule_warning()
        finally:
            runtime["syncing_slots"] = False

    slot1.on_value_change(lambda _: refresh_slot_options())
    slot2.on_value_change(lambda _: update_slot_rule_warning())

    def on_mode_change() -> None:
        if runtime['syncing_slots']:
            return
        if operation_mode.value == MODE_SCAVENGE:
            booking_date.set_options(["今天", "明天"], value="明天")
        else:
            booking_date.set_options(["明天"], value="明天")
        refresh_slot_options()

    operation_mode.on_value_change(lambda _: on_mode_change())
    booking_date.on_value_change(lambda _: refresh_slot_options())

    def collect_settings() -> AppSettings:
        current = AppSettings.from_env()
        current.display_name = (display_name.value or "").strip()
        if not slot1.value:
            raise ValueError("当前日期没有尚未开场的可选场次")
        selected_slots = [slot1.value]
        if slot2.value and slot2.value != SINGLE_SLOT:
            selected_slots.append(slot2.value)
        current.time_slots = tuple(selected_slots)
        current.operation_mode = "scavenge" if operation_mode.value == MODE_SCAVENGE else "release"
        current.allow_different_courts = allow_different.value
        current.allow_single_fallback = allow_single.value
        current.monitor_duration_seconds = MONITOR_DURATION_OPTIONS[monitor_duration.value]
        current.court_order = court_order_from_groups(runtime["court_groups"])
        current.court_tiers = court_tiers_from_groups(runtime["court_groups"])
        current.excluded_courts = set(runtime["court_groups"]["excluded"])
        if len(current.excluded_courts) == 32:
            raise ValueError("所有场地均已禁止预约，请至少将一个场地拖回优先级区域")
        # 集中抢场在执行层也强制锁定明天，避免前端状态异常导致抢错日期。
        current.target_date = tomorrow() if current.operation_mode == "release" else selected_target_date()
        date_label.set_text(f"预约日期  {current.target_date.isoformat()}")
        return current

    def persist_booking(revision=None) -> None:
        if runtime["syncing_slots"] or task_service.busy:
            return
        try:
            preferences_service.save_booking({
                "operation_mode": "scavenge" if operation_mode.value == MODE_SCAVENGE else "release",
                "date_choice": booking_date.value,
                "time_slots": [s for s in (slot1.value, slot2.value) if s and s != SINGLE_SLOT],
                "display_name": (display_name.value or "").strip(),
                "allow_different_courts": allow_different.value,
                "allow_single_fallback": allow_single.value,
                "monitor_duration_seconds": MONITOR_DURATION_OPTIONS[monitor_duration.value],
            },runtime['preference_revision'] if revision is None else revision)
            return True
        except PreferenceConflict as exc:
            receive_preferences(preferences_service.snapshot())
            notify_user(str(exc),type='warning')
        except OSError:
            notify_user("预约设置保存失败，请检查项目目录写入权限", type="warning")

    def save_client_change(event):
        # 使用浏览器发出事件时的修订，而不是已被广播更新的服务端页面修订。
        if task_service.busy:
            runtime.pop('execution_signature',None)
            receive_snapshot(task_service.snapshot())
            notify_user('任务运行中，预约配置已锁定',type='warning')
            return
        revision = event.args.get('revision',-1)
        own_continuation = (revision in runtime.get('own_edit_revisions',set()) and
            runtime.get('own_saved_revision') == preferences_service.revision)
        if revision != preferences_service.revision and not own_continuation:
            receive_preferences(preferences_service.snapshot())
            notify_user('设置已被另一设备更新，请使用最新设置重试',type='warning')
            return
        # 先正常解码控件原始值（select的值是选项索引），再执行一次保存。
        from nicegui.events import GenericEventArguments
        effective_revision = preferences_service.revision
        runtime['saving_booking'] = True
        try:
            value_handlers[event.sender.id](GenericEventArguments(sender=event.sender,client=client,args=event.args['value']))
            if persist_booking(effective_revision):
                # 连续键入的在途事件可沿本页面自己的保存链前进；其他设备广播会清空此链。
                revisions = runtime.setdefault('own_edit_revisions',set())
                revisions.update((revision,effective_revision,preferences_service.revision))
                runtime['own_edit_revisions'] = set(sorted(revisions)[-128:])
                runtime['own_saved_revision'] = preferences_service.revision
        finally:
            runtime['saving_booking'] = False

    value_handlers = {}
    for control in (operation_mode, booking_date, slot1, slot2, display_name, allow_different, allow_single, monitor_duration):
        # 包装NiceGUI自身的单一值事件，避免第二个保存事件抢先到达或旧事件先改值。
        listener = next(v for v in control._event_listeners.values() if v.type in ('update:modelValue','update:value'))
        value_handlers[control.id] = listener.handler
        listener.handler = save_client_change
        listener.args = None
        listener.js_handler = 'value=>emit({value,revision:window.szuPreferenceRevision})'
        control.update()

    def on_log(line: str) -> None:
        visible = format_user_log(line)
        if visible:
            log_view.push(visible)
            runtime['visible_logs'].append(visible)
            runtime['visible_logs'] = runtime['visible_logs'][-200:]
            recent_logs.clear()
            with recent_logs:
                for entry in runtime['visible_logs'][-4:]:
                    ui.label(entry).classes('recent-log-line text-slate-600')
            log_expansion.set_visibility(True)

    def reset_log_views() -> None:
        """新任务和重连共用空态，近期视图与完整日志始终属于同一任务。"""
        log_view.clear()
        runtime['visible_logs'].clear()
        recent_logs.clear()
        with recent_logs:
            ui.label('暂无运行记录').classes('text-sm text-slate-500')
        log_expansion.set_value(False)
        log_expansion.set_visibility(False)

    def on_status(value: str) -> None:
        status_label.set_text(value)

    def on_login_status(value: str) -> None:
        colors = {"检测中": "info", "已登录": "positive", "未登录": "warning", "登录失败": "negative"}
        login_badge.set_text(value)
        login_badge.props(f"color={colors.get(value, 'grey')}")

    def show_rebook_prompt(time_slot: str) -> None:
        """检测到用户在学校系统取消预约后，进入 15 秒决策。"""
        if not time_slot:
            return
        task = runtime.get("task")
        engine = runtime.get("engine")
        if not engine or engine.stop_event.is_set():
            return
        current = runtime.get("rebook_slot")
        queue = runtime["rebook_queue"]
        if current is not None:
            if time_slot != current and time_slot not in queue:
                queue.append(time_slot)
            return
        runtime["rebook_slot"] = time_slot
        generation = runtime["rebook_prompt"].begin(time_slot)
        decision = next((d for d in task_service.pending_decisions.values() if d['time_slot'] == time_slot), None)
        if not decision:
            return
        runtime["rebook_deadline"] = datetime.fromisoformat(decision['deadline'])
        rebook_slot_label.set_text(f"检测到 {time_slot} 已取消，是否继续抢该时段？")
        rebook_countdown_label.set_text("15 秒后自动选择“否”并关闭")
        rebook_dialog.open()
        old_timer = runtime.get("rebook_timer")
        if old_timer:
            old_timer.cancel()
        runtime["rebook_timer"] = ui.timer(
            max(.01, (runtime["rebook_deadline"] - datetime.now(CHINA_TZ)).total_seconds()), lambda token=generation: timeout_rebook_prompt(token), once=True
        )

    def timeout_rebook_prompt(generation: int) -> None:
        """只允许当前弹窗自己的定时器关闭它，旧定时器直接失效。"""
        time_slot = runtime["rebook_prompt"].expire(generation)
        if time_slot is None:
            return
        resolve_rebook(False, slot_override=time_slot, timed_out=True)

    def on_result(result: dict) -> None:
        runtime["result"] = result
        status_label.set_text(result_heading(result))
        decision = result.get("cancel_decision_required") or {}
        decision_key = decision.get("order_id") or decision.get("time_slot")
        if decision.get("time_slot") and decision_key not in runtime["cancel_prompt_seen"]:
            runtime["cancel_prompt_seen"].add(decision_key)
            show_rebook_prompt(decision["time_slot"])
        records = result.get("records", [])
        active_count = sum(not any(m in r.get('status','') for m in EXPIRED_MARKERS) for r in records)
        total = len(task_service.settings.time_slots) if runtime['has_run'] and task_service.settings else len(
            [s for s in (slot1.value,slot2.value) if s and s != SINGLE_SLOT])
        result_progress.set_text(f'{active_count} / {total} 已预约')
        result_progress.classes(add='result-progress-complete' if active_count == total and total else '',
            remove='' if active_count == total and total else 'result-progress-complete')
        result_area.clear()
        result_area.classes(remove="result-enter")
        result_area.classes(add="result-enter")
        missing = result.get('missing', [])
        reasons = result.get('missing_reasons', {})
        with result_area:
            active_count = sum(not any(m in r.get('status','') for m in EXPIRED_MARKERS) for r in records)
            if records:
                congratulation = success_message(active_count,len(missing),bool(result.get('monitoring')),
                    all_paid=all(is_paid_status(r.get('status','')) for r in records),waiting_login=bool(result.get('waiting_login')),
                    all_completed=all(r.get('status')=='已完成' or is_paid_status(r.get('status','')) for r in records))
                if congratulation:
                    with ui.row().classes('w-full gap-2 items-start flex-nowrap text-teal-800'):
                        ui.icon('check_circle',size='sm',color='teal')
                        ui.label(congratulation).classes('text-sm flex-1 min-w-0')
            for record in records:
                # 同一目标只占一行；已结束订单保留在后台快照，状态并入待补齐行。
                if record.get('time_slot') in missing and any(m in record.get('status','') for m in EXPIRED_MARKERS):
                    continue
                pending = is_pending_status(record.get('status',''))
                color = 'orange' if pending else 'positive' if is_paid_status(record.get('status','')) else 'grey'
                terminal = any(m in record.get('status','') for m in EXPIRED_MARKERS)
                with ui.row().classes('metric result-slot w-full items-center justify-between gap-3' + (' result-success' if not terminal else '')):
                    with ui.row().classes('items-center gap-3 min-w-0'):
                        ui.label(normalize_court_name(record.get('court_name',''))).classes('court-code' if not terminal else 'text-lg font-semibold text-slate-500')
                        with ui.column().classes('gap-0 min-w-0'):
                            ui.label(record['time_slot']).classes('result-time')
                            ui.label(record.get('reservation_date') or result.get('date') or '日期待核验').classes('text-xs text-slate-500').tooltip(f"订单 {record.get('order_id','-')}")
                            ui.label('我作为' + record.get('role','待核验')).classes('text-xs text-slate-600')
                            if pending and not cancellation_allowed(record.get('reservation_date',''),record.get('time_slot','')):
                                ui.label('已进入不可取消时段').classes('text-xs text-amber-700')
                    ui.badge(record.get('status','状态待核验'),color=color)
            if missing:
                ui.label('尚未抢到的场次').classes('text-sm font-semibold text-slate-600')
                for time_slot in missing:
                    reason = ('登录已失效，等待重新登录；已暂停查询与预约' if result.get('waiting_login') else
                              reasons.get(time_slot,'当前暂无可预约场地'))
                    with ui.row().classes('metric result-slot w-full items-center justify-between gap-2'):
                        with ui.column().classes('gap-0 min-w-0 flex-1'):
                            ui.label(time_slot).classes('font-semibold')
                            previous = next((r for r in reversed(records) if r.get('time_slot') == time_slot and
                                any(m in r.get('status','') for m in EXPIRED_MARKERS)), None)
                            if previous:
                                with ui.row().classes('items-center gap-2'):
                                    ui.label(previous.get('court_name','')).classes('text-xs text-slate-500')
                                    ui.badge(previous.get('status',''),color='grey').tooltip(f"订单 {previous.get('order_id','-')}")
                            ui.label(reason).classes('text-xs text-slate-600')
                        badge_text,badge_color = missing_status_badge(reason,bool(result.get('monitoring')))
                        ui.badge(badge_text,color=badge_color)
            if not records and not missing:
                # 任务准备/等待放场期间可能尚未发布资源快照，不等于尚未启动。
                empty_phase = ('等待放场' if task_service.state == 'ready' and operation_mode.value == MODE_RELEASE else
                    STATE_LABELS.get(task_service.state,'准备中')) if task_service.busy else (
                    '尚未预约' if runtime['has_run'] else '待启动')
                for time_slot in [s for s in (slot1.value,slot2.value) if s and s != SINGLE_SLOT]:
                    with ui.row().classes('metric result-slot w-full items-center justify-between'):
                        ui.label(time_slot).classes('font-semibold')
                        ui.badge(empty_phase,color='teal' if task_service.busy else 'grey')
                ui.label('任务已启动，预约进度将在这里更新。' if task_service.busy else
                    '尚未创建订单。' if runtime['has_run'] else '启动后，预约进度将在这里更新。').classes('text-xs text-slate-500')
            if result.get('quota_reached'):
                ui.label('目标日期的预约额度已达上限').classes('text-sm font-semibold text-rose-700')
            for companion in result.get('participation_records',[]):
                with ui.row().classes('metric w-full items-center justify-between gap-2'):
                    with ui.column().classes('gap-0'):
                        ui.label(f"{companion.get('time_slot','')} · {normalize_court_name(companion.get('court_name',''))}").classes('text-sm')
                        ui.label('我作为同行人 · 不占本人预约额度，不计入抢场完成进度').classes('text-xs text-slate-600')
                    ui.badge(companion.get('status','待核验'),color='grey')
            if result.get('message') and any(result.get(flag) for flag in ('quota_reached','quota_unverified','submission_uncertain','submission_rejected','error')):
                ui.label(result['message']).classes('text-sm text-rose-700')
            latency = result.get('metrics',{}).get('detection_to_submit_ms')
            if latency is not None:
                with ui.expansion('查看执行统计',icon='speed').classes('w-full text-sm'):
                    ui.label(f'发现空场 → 首次提交：{latency} ms').classes('text-sm text-slate-600')

    async def run_engine() -> None:
        if runtime["payment_checks"]:
            notify_user("正在核验支付状态，请等待核验完成后再启动", type="warning")
            return
        if task_service.busy:
            notify_user("启动失败：已有抢场任务正在运行", type="warning")
            return
        try:
            current = collect_settings()
        except ValueError as exc:
            notify_user(str(exc), type="warning")
            return
        persist_booking()
        def engine_factory(*args):
            engine=BookingEngine(*args)
            if school_login_service:
                browser=school_login_service.take_browser(engine.settings,engine.logger)
                if browser:engine.browser=browser
            return engine
        if school_login_service and school_login_service.is_initializing:
            notify_user('学校浏览器正在准备，请稍后启动', type='info')
            return
        if not await task_service.start(current, engine_factory):
            notify_user("已有抢场任务正在运行，请勿重复启动", type="warning")

    async def verify_payment(order_id: str) -> None:
        if not order_id or order_id in runtime["payment_checks"]:
            return
        record_data = next(
            (
                record
                for record in (runtime.get("result") or {}).get("records", [])
                if record.get("order_id") == order_id
            ),
            None,
        )
        if not record_data:
            notify_user("未找到对应订单，无法核验支付状态", type="warning")
            return

        runtime["payment_checks"].add(order_id)
        checking_task = asyncio.current_task()
        runtime["payment_tasks"].add(checking_task)
        notify_user("正在打开学校系统核验真实支付状态…", type="info")
        try:
            engine = runtime.get("engine")
            task = runtime.get("task")
            updated = None
            if engine:
                updated = await engine.verify_payment_now(order_id)
            if updated is None:
                def parse_datetime(value):
                    return datetime.fromisoformat(value) if value else None

                updated = BookingRecord(
                    time_slot=record_data.get("time_slot", ""),
                    court_name=record_data.get("court_name", ""),
                    order_id=record_data.get("order_id", ""),
                    status=record_data.get("status", "待支付"),
                    submitted_at=parse_datetime(record_data.get("submitted_at")) or datetime.now(CHINA_TZ),
                    confirmed_at=parse_datetime(record_data.get("confirmed_at")),
                    payment_deadline=parse_datetime(record_data.get("payment_deadline")),
                    origin=record_data.get("origin", "created"),
                    status_checked_at=parse_datetime(record_data.get("status_checked_at")),
                    server_time_at_submit=parse_datetime(record_data.get("server_time_at_submit")),
                    reservation_date=record_data.get("reservation_date", ""),
                    payment_deadline_source=record_data.get("payment_deadline_source", "estimated"),
                )
                checker = PaymentStatusChecker(
                    AppSettings.from_env(),
                    build_logger(LOG_DIR, task_service._log),
                    task_service._login,
                )
                updated = await checker.check(updated)

            merged = merge_verified_record(
                runtime.get("result") or {}, BookingEngine._record_dict(updated)
            )
            task_service._result(merged)
            if is_paid_status(updated.status):
                runtime["payment_feedback"][order_id] = {
                    "type": "positive",
                    "text": "学校系统已确认支付成功。",
                }
                notify_user(f"{updated.time_slot} 已由学校系统确认为已支付", type="positive")
            else:
                runtime["payment_feedback"][order_id] = {
                    "type": "warning",
                    "text": (
                        f"核验结果：学校系统仍显示“{updated.status}”，尚未确认支付。"
                        "请稍后重试或查看学校“我的预约”。"
                    ),
                }
                notify_user(
                    f"学校系统当前仍显示“{updated.status}”，状态未改为已支付",
                    type="warning",
                )
        except Exception as exc:
            runtime["payment_feedback"][order_id] = {
                "type": "negative",
                "text": f"本次真实状态核验失败：{exc}",
            }
            notify_user(f"支付状态核验失败：{exc}", type="negative")
        finally:
            runtime["payment_checks"].discard(order_id)
            runtime["payment_tasks"].discard(checking_task)

    async def show_preview() -> None:
        if task_service.busy:
            notify_user("已有抢场任务正在运行，请勿重复启动", type="warning")
            return
        try:
            current = collect_settings()
        except ValueError as exc:
            notify_user(str(exc), type="warning")
            return
        if len(current.time_slots) == 2 and current.time_slots[0] == current.time_slots[1]:
            notify_user("两个时间段不能相同", type="negative")
            return
        if not current.display_name:
            display_name.validate()
            notify_user("预约人姓名为必填项，请填写与当前登录人一致的真实姓名", type="negative")
            return
        preview_text.set_content(
            f"**日期**：{current.target_date.isoformat()}  \n"
            f"**模式**：{operation_mode.value}  \n"
            f"**时段**：{'、'.join(current.time_slots)}  \n"
            f"**首选规则**：优先同一场地；按“管理场地”中的分组和顺序执行  \n"
            f"**允许不同场地**：{'是' if current.allow_different_courts else '否'}  \n"
            f"**允许单时段保底**：{'是' if current.allow_single_fallback else '否'}  \n"
            f"**禁止预约**：{'、'.join(runtime['court_groups']['excluded']) or '无'}  \n"
            + (f"**捡漏持续监测**：{monitor_duration.value}" if current.operation_mode == 'scavenge' else '')
        )
        runtime['preview_revision'] = runtime['preference_revision']
        preview_dialog.open()

    async def confirmed_start() -> None:
        preview_dialog.close()
        if runtime.get('preview_revision') != preferences_service.revision:
            notify_user('预约设置已更新，请重新预览并确认',type='warning')
            return
        runtime["has_run"] = True
        await run_engine()

    def stop_click() -> None:
        if task_service.stop():
            clear_rebook_prompt()
            status_label.set_text("正在停止监测")
            run_state_badge.set_text("停止中")
            run_state_badge.props("color=warning")
            notify_user("正在停止监测；已创建的订单不会被取消", type="info")
        else:
            notify_user("当前没有需要停止的任务", type="info")

    start_button.on_click(show_preview)
    stop_button.on_click(stop_click)

    with ui.dialog() as preview_dialog, ui.card().classes("w-[560px] max-w-[95vw] p-6 rounded-2xl"):
        ui.label("预约方案预览").classes("text-xl font-semibold")
        preview_text = ui.markdown()
        ui.label("确认后程序会等待真实放场并创建预约订单；不会自动支付。").classes("text-sm text-amber-700")
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("返回修改", on_click=preview_dialog.close).props("flat")
            ui.button("确认启动", on_click=confirmed_start).classes("bg-teal-700")

    def resolve_rebook(
        continue_booking: bool,
        *,
        slot_override: str | None = None,
        timed_out: bool = False,
    ) -> None:
        timer = runtime.get("rebook_timer")
        if timer and not timed_out:
            timer.cancel()
        runtime["rebook_timer"] = None
        runtime["rebook_deadline"] = None
        rebook_dialog.close()
        time_slot = slot_override or runtime["rebook_prompt"].resolve() or runtime.get("rebook_slot")
        engine = runtime.get("engine")
        if not time_slot:
            return
        if continue_booking and (not engine or engine.stop_event.is_set()):
            continue_booking = False
            notify_user("任务已停止，未恢复该时段监测", type="warning")
        key = next((key for key, d in task_service.pending_decisions.items() if d['time_slot'] == time_slot), None)
        if key:
            task_service.resolve_decision(key, continue_booking, timed_out=timed_out)
        runtime["rebook_slot"] = None
        if runtime["rebook_queue"]:
            next_slot = runtime["rebook_queue"].pop(0)
            ui.timer(0.1, lambda: show_rebook_prompt(next_slot), once=True)

    with ui.dialog() as rebook_dialog, ui.card().classes("w-[500px] max-w-[95vw] p-6 rounded-2xl"):
        rebook_slot_label = ui.label().classes("text-xl font-semibold")
        ui.label("15 秒内未选择将默认为“否”，不会自动把刚取消的场地抢回。").classes(
            "text-sm text-slate-600"
        )
        rebook_countdown_label = ui.label("15 秒后自动选择“否”并关闭").classes(
            "text-sm font-semibold text-amber-700"
        )
        with ui.row().classes("w-full justify-end gap-2"):
            ui.button("否，停止抢该时段", on_click=lambda: resolve_rebook(False)).props("outline")
            ui.button("是，继续抢该时段", on_click=lambda: resolve_rebook(True)).classes("bg-teal-700")

    refresh_slot_options()

    def clear_rebook_prompt() -> None:
        timer = runtime.get("rebook_timer")
        if timer:
            timer.cancel()
        runtime["rebook_prompt"].resolve()
        runtime.update(rebook_timer=None, rebook_slot=None, rebook_deadline=None, rebook_queue=[])
        rebook_dialog.close()

    async def cleanup_on_disconnect() -> None:
        nonlocal subscription, preference_subscription
        task_service.unsubscribe(subscription)
        subscription = None
        preferences_service.unsubscribe(preference_subscription)
        preference_subscription = None
        clear_rebook_prompt()
        display_timer.deactivate()
        notifications.close()
        checking = list(runtime["payment_tasks"])
        for check_task in checking:
            check_task.cancel()
        if checking:
            await asyncio.gather(*checking, return_exceptions=True)

    client.on_disconnect(cleanup_on_disconnect)
    client.on_delete(cleanup_on_disconnect)

    def update_timers() -> None:
        now = datetime.now(CHINA_TZ)
        current_result = runtime.get('result') or {}
        rebook_deadline = runtime.get("rebook_deadline")
        if rebook_deadline and runtime.get("rebook_slot"):
            rebook_seconds = max(0, int((rebook_deadline - now).total_seconds() + 0.999))
            rebook_countdown_label.set_text(f"{rebook_seconds} 秒后自动选择“否”并关闭")
        current_signature = tuple(selectable_slots())
        if current_signature != runtime.get("slot_signature"):
            refresh_slot_options()

        if operation_mode.value == MODE_RELEASE:
            countdown_label.classes(remove="scanning-pulse")
            release_title.set_text("预计放场")
            release_hint.set_text("出现可预约场地后立即尝试")
            engine = runtime.get("engine")
            target = engine.settings.target_date if engine else selected_target_date()
            release = expected_release_at(target)
            seconds = max(0, int((release - now).total_seconds()))
            if runtime['has_run'] and not task_service.busy:
                countdown_label.set_text("监测已停止")
                release_hint.set_text("已创建的订单仍会独立同步支付状态" if (runtime.get('result') or {}).get('payment_monitoring') else "当前未进行空场扫描")
            elif now >= release:
                countdown_label.set_text("正在抢场" if task_service.state == 'booking' else (
                    "正在监测放场" if (runtime.get('result') or {}).get('monitoring') else (
                    "准备中" if task_service.busy else "监测已停止" if runtime['has_run'] else "等待启动")))
                release_hint.set_text("以真实可预约场地为准")
            else:
                countdown_label.set_text(f"{seconds // 3600:02d}:{seconds % 3600 // 60:02d}:{seconds % 60:02d}")
        else:
            release_title.set_text("捡漏监测")
            task = runtime.get("task")
            if (runtime.get("result") or {}).get("monitoring"):
                countdown_label.set_text("扫描中")
                countdown_label.classes(add="scanning-pulse")
                release_hint.set_text("正在扫描所选时段")
            else:
                countdown_label.classes(remove="scanning-pulse")
                if (runtime.get("result") or {}).get("payment_monitoring"):
                    countdown_label.set_text("订单同步中")
                    release_hint.set_text("当前未进行空场扫描，仅同步已预约订单")
                elif task and not task.done():
                    countdown_label.set_text("准备中")
                    release_hint.set_text("正在准备登录和预约检查，尚未扫描空场")
                elif runtime["has_run"]:
                    countdown_label.set_text("已停止")
                    release_hint.set_text("当前未进行空场扫描")
                else:
                    countdown_label.set_text("尚未启动")
                    release_hint.set_text("点击“开始抢场”后才会扫描空场")

        # 登录暂停及目标已完成优先于放场倒计时，不能同时显示“待支付/等待放场”。
        if current_result.get('waiting_login'):
            countdown_label.classes(remove='scanning-pulse')
            countdown_label.set_text('等待重新登录')
            release_hint.set_text('查询与预约已暂停，请在学校登录窗口完成验证')
        elif current_result.get('records') and not current_result.get('missing'):
            release_title.set_text('预约进度')
            countdown_label.classes(remove='scanning-pulse')
            countdown_label.set_text('目标已预约')
            release_hint.set_text('学校订单状态已核验' if all(r.get('status')=='已完成' or is_paid_status(r.get('status','')) for r in current_result['records']) else '请查看支付提醒，及时完成付款')
        if operation_mode.value == MODE_SCAVENGE and current_result.get('monitor_deadline_at') and task_service.busy:
            deadline = datetime.fromisoformat(current_result['monitor_deadline_at'])
            start = datetime.fromisoformat(current_result['monitor_started_at'])
            remaining = max(0,int((deadline-now).total_seconds()))
            elapsed = max(0,int((now-start).total_seconds()))
            release_hint.set_text(f'{release_hint.text} · 已运行 {elapsed//60} 分钟 · 剩余 {remaining//60:02d}:{remaining%60:02d}')

        records = (runtime.get("result") or {}).get("records", [])
        payment_records = []
        for record in records:
            status = record.get("status", "")
            if not (is_pending_status(status) or is_paid_status(status)):
                continue
            deadline_text = record.get("payment_deadline")
            if is_paid_status(status):
                remaining = None
            elif not deadline_text:
                remaining = None
            else:
                deadline = datetime.fromisoformat(deadline_text)
                remaining = payment_seconds_remaining(deadline, now)
                notify_key = record.get("order_id") or record.get("time_slot")
                if 0 < remaining < 10 * 60 and notify_key not in runtime["payment_warning_notified"]:
                    runtime["payment_warning_notified"].add(notify_key)
                    notify_user(
                        f"{record.get('time_slot', '订单')} 支付剩余不足10分钟，请尽快支付",
                        type="warning",
                    )
            payment_records.append((record, remaining))

        if payment_records:
            payment_card.set_visibility(True)
            is_running = bool((runtime.get("result") or {}).get("payment_monitoring"))
            waiting_login = bool((runtime.get('result') or {}).get('waiting_login'))
            payment_hint.set_text('登录已失效，订单同步暂停；请在学校登录窗口完成验证。' if waiting_login else ('后台同步订单状态；请到学校系统完成付款。' if
                any(is_pending_status(r.get('status','')) for r,_ in payment_records) else
                '支付已完成，订单状态继续在后台同步。') if is_running else
                '自动同步已停止，当前为最后核验结果；请以学校系统为准。')
            current_keys = set()
            for record,remaining in payment_records:
                order_id = record.get('order_id') or record['time_slot']
                current_keys.add(order_id)
                paid = is_paid_status(record.get('status',''))
                signature = (paid,record.get('time_slot'),record.get('court_name'))
                view = runtime['payment_views'].get(order_id)
                if view and view['signature'] != signature:
                    view['card'].delete()
                    view = None
                if view is None:
                    view = {'signature':signature}
                    with payment_orders_area:
                        if paid:
                            with ui.row().classes('payment-order-paid items-center justify-between') as card:
                                with ui.row().classes('items-center gap-2'):
                                    ui.icon('task_alt',size='sm',color='teal')
                                    ui.label(f"{record['time_slot']} · {normalize_court_name(record.get('court_name',''))}").classes('text-sm font-semibold')
                                    ui.label('支付已完成').classes('text-sm text-teal-700')
                                view['badge'] = ui.badge(record.get('status','已支付'),color='positive')
                        else:
                            with ui.column().classes('payment-order') as card:
                                with ui.row().classes('w-full items-start justify-between gap-2'):
                                    with ui.column().classes('gap-0 min-w-0'):
                                        ui.label(f"{record['time_slot']} · {normalize_court_name(record.get('court_name',''))}").classes('text-base font-bold text-slate-800')
                                        view['deadline'] = ui.label().classes('text-xs text-slate-500')
                                    view['clock'] = ui.label().classes('font-bold text-amber-700')
                                view['feedback'] = ui.label().classes('w-full rounded-lg border p-2 text-sm font-medium')
                                view['feedback'].set_visibility(False)
                                with ui.row().classes('w-full items-center justify-between gap-2'):
                                    with ui.icon('sync',size='xs',color='grey-6') as icon:
                                        view['sync_tip'] = ui.tooltip('')
                                    view['sync_icon'] = icon
                                    view['button'] = ui.button('我已支付，重新核验',icon='verified',
                                        on_click=lambda oid=order_id:verify_payment(oid)).props('outline color=primary dense')
                    view['card'] = card
                    runtime['payment_views'][order_id] = view
                if paid:
                    runtime['payment_feedback'].pop(order_id,None)
                    view['badge'].set_text(record.get('status','已支付'))
                    continue
                display = payment_order_display(record.get('status',''),remaining,is_running)
                view['clock'].set_text(display['headline'])
                view['clock'].classes(add='payment-clock' if remaining and remaining>0 else 'text-sm',
                    remove='text-sm' if remaining and remaining>0 else 'payment-clock')
                deadline_text = record.get('payment_deadline')
                view['deadline'].set_visibility(bool(deadline_text))
                if deadline_text:
                    prefix = '学校支付截止' if record.get('payment_deadline_source') == 'server' else '预计支付截止'
                    view['deadline'].set_text(f"{prefix} {datetime.fromisoformat(deadline_text).strftime('%H:%M:%S')}")
                view['sync_icon'].props('name=sync' if is_running else 'name=sync_disabled')
                view['sync_tip'].set_text('登录已失效，订单同步暂停' if waiting_login else display['sync_message'])
                feedback = runtime['payment_feedback'].get(order_id)
                view['feedback'].set_visibility(bool(feedback))
                if feedback:
                    view['feedback'].set_text(feedback['text'])
                    view['feedback'].classes(remove=view.get('feedback_class',''))
                    view['feedback_class'] = {'positive':'text-teal-800 bg-teal-50 border-teal-200',
                        'warning':'text-amber-800 bg-amber-50 border-amber-200','negative':'text-rose-700 bg-rose-50 border-rose-200'}.get(feedback['type'],'')
                    view['feedback'].classes(add=view['feedback_class'])
                view['button'].props('loading disable' if order_id in runtime['payment_checks'] else 'loading=false disable=false')
            for key in list(runtime['payment_views']):
                if key not in current_keys:
                    runtime['payment_views'].pop(key)['card'].delete()
        else:
            payment_card.set_visibility(False)
            for view in runtime['payment_views'].values(): view['card'].delete()
            runtime['payment_views'].clear()

    display_timer = ui.timer(1.0, update_timers)

    def receive_snapshot(snapshot) -> None:
        with client:
            if snapshot['task'] is not runtime.get('task') or (not snapshot['logs'] and runtime['visible_logs']):
                reset_log_views()
            runtime.update(engine=snapshot['engine'], task=snapshot['task'], has_run=snapshot['settings'] is not None)
            active_settings = snapshot.get('settings')
            signature = (active_settings.operation_mode, active_settings.target_date, active_settings.time_slots,
                active_settings.display_name, active_settings.allow_different_courts,
                active_settings.allow_single_fallback, active_settings.monitor_duration_seconds) if active_settings else None
            if task_service.busy and signature != runtime.get('execution_signature'):
                runtime['syncing_slots'] = True
                try:
                    operation_mode.set_value(MODE_SCAVENGE if active_settings.operation_mode == 'scavenge' else MODE_RELEASE)
                    booking_date.set_options(['今天','明天'] if active_settings.operation_mode == 'scavenge' else ['明天'],
                        value='今天' if active_settings.target_date == today() else '明天')
                    slot1.set_options(TIME_SLOTS, value=active_settings.time_slots[0])
                    slot2.set_options([SINGLE_SLOT,*second_slot_options(active_settings.time_slots[0])],
                        value=active_settings.time_slots[1] if len(active_settings.time_slots)>1 else SINGLE_SLOT)
                    display_name.set_value(active_settings.display_name)
                    monitor_duration.set_visibility(active_settings.operation_mode == 'scavenge')
                    allow_different.set_value(active_settings.allow_different_courts)
                    allow_single.set_value(active_settings.allow_single_fallback)
                    monitor_duration.set_value(next(label for label,seconds in MONITOR_DURATION_OPTIONS.items()
                                                    if seconds == active_settings.monitor_duration_seconds))
                    date_label.set_text(f'预约日期  {active_settings.target_date.isoformat()}')
                    runtime['execution_signature'] = signature
                finally:
                    runtime['syncing_slots'] = False
            on_login_status(snapshot['login_status'])
            event = snapshot.get('event') or {}
            if event.get('log'):
                on_log(event['log'])
            if snapshot.get('result') != runtime.get('result') or (snapshot['state'] != runtime.get('view_state') and
                    not (snapshot.get('result') or {}).get('records') and not (snapshot.get('result') or {}).get('missing')):
                on_result(snapshot['result'] or {})
            runtime['view_state'] = snapshot['state']
            if runtime.get('rebook_slot') and not any(d['time_slot'] == runtime['rebook_slot'] for d in snapshot['decisions'].values()):
                clear_rebook_prompt()
            for decision in snapshot['decisions'].values():
                show_rebook_prompt(decision['time_slot'])
            state = snapshot['state']
            only_order_sync = bool(snapshot.get('result') and not snapshot['result'].get('monitoring') and
                snapshot['result'].get('payment_monitoring') and state == 'monitoring')
            run_state_badge.set_text('订单同步中' if only_order_sync else STATE_LABELS[state])
            run_state_badge.props('color=warning' if state == 'stopping' else 'color=grey' if state == 'stopped' else 'color=positive')
            busy = task_service.busy
            run_spinner.set_visibility(busy)
            for control in (operation_mode, booking_date, slot1, slot2, display_name, allow_different, allow_single, monitor_duration):
                control.set_enabled(not busy)
            start_button.set_enabled(not busy and bool(selectable_slots()))
            stop_button.set_enabled(busy and state != 'stopping')
            if state in ('starting','ready','booking','stopping','waiting_login'):
                status_label.set_text(snapshot['status'])
            elif snapshot.get('result'):
                status_label.set_text(result_heading(snapshot['result']))
            else:
                status_label.set_text(snapshot['status'])
            if event.get('message'):
                notify_user(event['message'], type=event.get('type','info'))

    def receive_preferences(snapshot,force_courts=False):
        with client:
            runtime['preference_revision'] = snapshot['revision']
            client.run_javascript(f"window.szuPreferenceRevision={snapshot['revision']};")
            if not runtime.get('saving_booking'):
                runtime['own_edit_revisions'] = set()
                runtime['own_saved_revision'] = None
            courts_changed = runtime['court_groups'] != snapshot['groups'] or force_courts
            runtime['court_groups'] = snapshot['groups']
            if courts_changed:
                for key,label,_ in group_meta:
                    for index,court in enumerate(snapshot['groups'][key]):
                        chips[court].move(tracks[key],target_index=index)
                        chips[court].props(f'color={group_colors[key]}')
                    group_counts[key].set_text(f'{label.replace("优先", "").replace("预约", "")} {len(snapshot["groups"][key])}')
                    group_empty[key].set_visibility(not snapshot['groups'][key])
            if courts_changed and runtime.get('engine'):
                runtime['engine'].update_court_priorities(court_order_from_groups(snapshot['groups']),
                    court_tiers_from_groups(snapshot['groups']),set(snapshot['groups']['excluded']))
            values = snapshot['booking']
            if values and not task_service.busy and not runtime.get('saving_booking'):
                runtime['syncing_slots'] = True
                try:
                    operation_mode.set_value(MODE_SCAVENGE if values.get('operation_mode')=='scavenge' else MODE_RELEASE)
                    booking_date.set_options(['今天','明天'] if operation_mode.value==MODE_SCAVENGE else ['明天'],
                        value='今天' if operation_mode.value==MODE_SCAVENGE and values.get('date_choice')=='今天' else '明天')
                    times = values.get('time_slots') or list(settings.time_slots)
                    available = selectable_slots()
                    first = times[0] if times[0] in available else next(iter(available),None)
                    slot1.set_options(available,value=first)
                    opts = [SINGLE_SLOT,*second_slot_options(first,available)] if first else [SINGLE_SLOT]
                    second = times[1] if len(times)>1 and times[1] in opts else SINGLE_SLOT
                    slot2.set_options(opts,value=second)
                    display_name.set_value(values.get('display_name',settings.display_name))
                    allow_different.set_value(values.get('allow_different_courts',settings.allow_different_courts))
                    allow_single.set_value(values.get('allow_single_fallback',settings.allow_single_fallback))
                    seconds = values.get('monitor_duration_seconds',settings.monitor_duration_seconds)
                    monitor_duration.set_value(next((label for label,n in MONITOR_DURATION_OPTIONS.items() if n==seconds),'60 分钟'))
                    monitor_duration.set_visibility(operation_mode.value==MODE_SCAVENGE)
                    mode_help.set_text('持续捡漏：默认监测明天，也可选择今天尚未开场的场次。' if operation_mode.value==MODE_SCAVENGE else '集中抢场只预约明天场次，请在放场前提前启动。')
                    date_label.set_text(f'预约日期  {selected_target_date().isoformat()}')
                finally:
                    runtime['syncing_slots'] = False
                update_name_style()
                update_slot_rule_warning()
                for control in (operation_mode,booking_date,slot1,slot2,display_name,allow_different,allow_single,monitor_duration):
                    control.update()  # 旧值事件拒绝后，即使服务端值相同也恢复浏览器控件。
                if not runtime['has_run']:
                    on_result({})
                    status_label.set_text(task_service.status)

    preference_subscription = preferences_service.subscribe(receive_preferences)
    subscription = task_service.subscribe(receive_snapshot)
    if not runtime.get('result'):
        on_result({})
        status_label.set_text(task_service.status)
    def update_idle_slots() -> None:
        if not runtime['has_run']:
            on_result({})
            status_label.set_text(task_service.status)
    for control in (slot1,slot2):
        control.on_value_change(lambda _: update_idle_slots())
    for line in task_service.logs:
        on_log(line)
    update_timers()

    def reconnect() -> None:
        nonlocal subscription, preference_subscription
        if subscription is None:
            with client:
                preference_subscription = preferences_service.subscribe(receive_preferences)
                subscription = task_service.subscribe(receive_snapshot)
                reset_log_views()
                for line in task_service.logs:
                    on_log(line)
                display_timer.activate()
                update_timers()

    client.on_connect(reconnect)
