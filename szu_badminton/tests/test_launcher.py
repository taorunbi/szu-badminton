import socket

from utils.launcher import find_available_port, find_running_booking_port, looks_like_booking_ui


def test_existing_booking_page_is_recognized() -> None:
    assert looks_like_booking_ui("<title>深大羽毛球智能预约</title>")
    assert not looks_like_booking_ui("<title>Other service</title>")


def test_busy_preferred_port_uses_next_available_port() -> None:
    with socket.socket() as occupied:
        occupied.bind(("0.0.0.0", 0))
        occupied.listen(1)
        busy_port = occupied.getsockname()[1]

        selected = find_available_port(busy_port, attempts=5)

    assert selected != busy_port
    assert busy_port < selected <= busy_port + 5


def test_existing_instance_is_found_on_fallback_port() -> None:
    assert find_running_booking_port(
        8102, attempts=3, checker=lambda port: port == 8103
    ) == 8103


def test_https_existing_instance_is_detected_and_opened_with_correct_scheme(monkeypatch):
    import utils.launcher as launcher
    class Page:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self,limit): return '<title>深大羽毛球智能预约</title>'.encode()
    def read(url,**kwargs):
        if url.startswith('http:'): raise OSError('TLS-only listener')
        assert url == 'https://127.0.0.1:8102/'
        return Page()
    monkeypatch.setattr(launcher,'urlopen',read)
    assert launcher.booking_ui_url(8102) == 'https://127.0.0.1:8102/'
    # 实例扫描先要求TCP监听；上方单独验证HTTP/HTTPS识别，不伪造一个不存在的监听。
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));listener.listen(4);port=listener.getsockname()[1]
        monkeypatch.setattr(launcher,'urlopen',lambda *args,**kwargs:Page())
        assert launcher.find_running_booking_port(port,attempts=0)==port


def test_empty_port_is_skipped_without_expensive_http_requests(monkeypatch):
    import utils.launcher as launcher
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1',0));port=reserve.getsockname()[1]
    calls=[]
    def fetch(*args,**kwargs):calls.append(args);raise OSError('No listener')
    monkeypatch.setattr(launcher,'urlopen',fetch)
    assert launcher.find_running_booking_port(port,attempts=0) is None
    assert not calls
