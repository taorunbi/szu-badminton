from __future__ import annotations

import socket
import ssl
from collections.abc import Callable
from urllib.request import urlopen


def looks_like_booking_ui(html: str) -> bool:
    return "深大羽毛球智能预约" in (html or "")


def booking_ui_is_running(port: int, timeout: float = 0.6) -> bool:
    return booking_ui_url(port,timeout) is not None


def booking_ui_url(port:int,timeout:float=0.6) -> str | None:
    for scheme in ('http','https'):
        url = f'{scheme}://127.0.0.1:{port}/'
        try:
            # 仅用于本机存活/标题识别，不发送Cookie或口令；不要求证书包含127.0.0.1。
            # 学校访问及手机HTTPS不使用此诊断上下文，仍需正常证书校验。
            options = {'context':ssl._create_unverified_context()} if scheme=='https' else {}
            with urlopen(url,timeout=timeout,**options) as response:
                if looks_like_booking_ui(response.read(200_000).decode('utf-8',errors='ignore')):
                    return url
        except Exception:
            continue
    return None


def find_running_booking_port(
    preferred: int,
    attempts: int = 10,
    checker: Callable[[int], bool] = booking_ui_is_running,
) -> int | None:
    for port in range(preferred, preferred + attempts + 1):
        if checker is booking_ui_is_running:
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as probe:
                probe.settimeout(.08)
                if probe.connect_ex(('127.0.0.1',port))!=0:continue
        if checker(port):
            return port
    return None


def find_available_port(preferred: int, attempts: int = 10) -> int:
    """只绑定本机回环地址；首选端口被其他程序占用时顺延。"""
    for port in range(preferred, preferred + attempts + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                # NiceGUI 默认监听 0.0.0.0；必须用相同地址探测，Windows 上仅探测
                # 127.0.0.1 可能把已被 0.0.0.0 占用的端口误判为空闲。
                probe.bind(("0.0.0.0", port))
            except OSError:
                continue
            return port
    raise OSError(f"端口 {preferred}-{preferred + attempts} 均已被占用")
