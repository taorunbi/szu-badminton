import os
import sys
from multiprocessing import freeze_support

# 必须在加载GUI前分流冻结子进程，不能把EXE当python.exe重新启动自身。
if __name__=='__main__':
    freeze_support()
    if '--ngrok-credential' in sys.argv:
        from utils.ngrok_credential import main
        main();raise SystemExit(0)
    if '--startup-settings' in sys.argv:
        from utils.startup import main
        main();raise SystemExit(0)
    if '--diagnose' in sys.argv:
        from utils.desktop_diagnostics import main
        raise SystemExit(main())
    if getattr(sys,'frozen',False):
        # windowed EXE没有控制台；保留有界启动诊断，不丢弃真正的启动错误。
        from pathlib import Path
        from utils.desktop_runtime import state_root
        log_dir=state_root(Path(__file__).resolve().parent)/'logs'
        log_dir.mkdir(parents=True,exist_ok=True)
        log_path=log_dir/'desktop-console.log'
        if log_path.exists() and log_path.stat().st_size>2_000_000:
            os.replace(log_path,log_path.with_suffix('.previous.log'))
        stream=open(log_path,'a',encoding='utf-8',buffering=1)
        if sys.stdout is None:sys.stdout=stream
        if sys.stderr is None:sys.stderr=stream
import webbrowser
from pathlib import Path
from dotenv import load_dotenv

from nicegui import app, ui
from booking.task_service import task_service

import ui.main as screen
from ui.main import build_ui
from utils.launcher import find_available_port, find_running_booking_port, booking_ui_url
from utils.access import LanAccess
from utils.pwa import register_pwa
from utils.connections import load_connection_config, ConnectionService, validate_backend_port
from config.settings import STATE_ROOT, DATA_DIR

load_dotenv(STATE_ROOT/'.env')

if __name__ in {"__main__", "__mp_main__"}:
    connection_path=DATA_DIR/'connection_config.json'
    connection_config = load_connection_config(connection_path)
    # NiceGUI 首次渲染页面时会在同一进程重新执行此脚本；端口选择只能在
    # 真正启动服务时执行一次，否则页面请求会把自己的监听端口误判为冲突。
    if os.getenv("SZU_UI_BOOTSTRAPPED") != "1":
        requested_port = int(os.getenv("SZU_UI_PORT", "8102"))
        existing_port = find_running_booking_port(requested_port)
        if existing_port is not None:
            url = booking_ui_url(existing_port) or f"http://127.0.0.1:{existing_port}/"
            print(f"预约系统已经在运行，正在打开现有页面：{url}")
            webbrowser.open(url)
            raise SystemExit(0)
        port = find_available_port(requested_port)
        validate_backend_port(connection_config,requested_port,port)
        os.environ["SZU_UI_PORT"] = str(port)
        os.environ["SZU_UI_BOOTSTRAPPED"] = "1"
        if port != requested_port:
            print(f"端口 {requested_port} 已被其他程序占用，已自动改用 {port}。")
    else:
        port = int(os.getenv("SZU_UI_PORT", "8102"))
    lan_enabled = connection_config.lan
    tls_cert,tls_key = os.getenv('SZU_TLS_CERT'),os.getenv('SZU_TLS_KEY')
    if bool(tls_cert)!=bool(tls_key):
        raise ValueError('HTTPS 必须同时设置 SZU_TLS_CERT 和 SZU_TLS_KEY')
    connections = ConnectionService(connection_config,port,
        path=DATA_DIR/'control_devices.json',tls=bool(tls_cert))
    screen.connection_service = connections
    from utils.ngrok_setup import NgrokService
    connections.ngrok=NgrokService(connections)
    connections.config_path=connection_path
    from utils.school_login import SchoolLoginService
    connections.school_login=SchoolLoginService(task_service)
    screen.school_login_service=connections.school_login
    from utils.native_auth import NativeAuth
    from utils.native_api import NativeController
    connections.native_auth=NativeAuth(lambda:connections.config.remote_url,lambda:connections.config.users,
        DATA_DIR/'native-signing.bin')
    connections.native=NativeController(task_service,screen.preferences_service,connections.school_login)
    app.on_shutdown(connections.native.close)
    from utils.platform_binding import PlatformBinding
    platform_binding=PlatformBinding(connections.native)
    app.on_shutdown(platform_binding.close)
    app.add_middleware(LanAccess,service=connections)
    register_pwa(app)
    app.on_startup(connections.start)
    app.on_shutdown(connections.shutdown)
    if lan_enabled:
        print('手机访问已开启：在本机控制台点击「手机连接」查看地址、二维码和短期配对码。')
    if os.getenv('SZU_CONTROL_TOKEN'):
        print('旧版 SZU_CONTROL_TOKEN 已停用；请在「手机连接」生成一次性数字配对码。')
    @ui.page('/')
    def index():
        build_ui()
        from utils.desktop_runtime import host_exit_allowed
        request=ui.context.client.request
        if getattr(sys,'frozen',False) and host_exit_allowed(request.scope,connections):
            def exit_host():
                if host_exit_allowed(request.scope,connections):app.shutdown()
            with ui.dialog() as exit_dialog, ui.card():
                ui.label('退出Windows主机？').classes('text-lg font-semibold')
                ui.label('正在运行的预约及订单同步将停止；学校已创建的订单会保留。')
                with ui.row():
                    ui.button('继续运行',on_click=exit_dialog.close)
                    ui.button('确认退出',on_click=exit_host,color='negative')
            ui.button('退出Windows主机',on_click=exit_dialog.open).props('flat color=grey').classes('self-end')
        if host_exit_allowed(request.scope,connections):
            ui.button('平台绑定（可选）',on_click=lambda:ui.navigate.to('/platform')).props('flat color=teal').classes('self-end')
    @ui.page('/platform')
    def platform_page():
        from utils.desktop_runtime import host_exit_allowed
        if not host_exit_allowed(ui.context.client.request.scope,connections):
            ui.label('请在 Windows 主机本机控制台管理平台绑定')
            return
        from ui.platform import build_platform_ui
        build_platform_ui(platform_binding)
    app.on_shutdown(task_service.shutdown)
    tls_options = {'ssl_certfile':tls_cert,'ssl_keyfile':tls_key} if tls_cert else {}
    ui.run(
        title="深羽有约 · 深大羽毛球智能预约助手",
        favicon=Path(__file__).resolve().parent/'static'/'pwa'/'icon-192.png',
        reload=False,
        show=os.getenv('SZU_NO_BROWSER')!='1',
        port=port,
        host='0.0.0.0' if lan_enabled else '127.0.0.1',
        proxy_headers=False,
        **tls_options,
    )
