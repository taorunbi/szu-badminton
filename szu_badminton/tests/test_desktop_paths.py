from pathlib import Path

def test_source_keeps_existing_data_location():
    from utils.desktop_runtime import state_root
    assert state_root(Path('source'),frozen=False,environ={})==Path('source')

def test_exe_data_is_outside_bundle_and_respects_explicit_profile():
    from utils.desktop_runtime import state_root
    assert state_root(Path('bundle/_internal'),frozen=True,environ={'LOCALAPPDATA':'C:/User/Local'})==Path('C:/User/Local/SZU-Badminton')
    assert state_root(Path('bundle'),frozen=True,environ={'SZU_STATE_ROOT':'C:/custom'})==Path('C:/custom')

def test_frozen_helpers_never_relaunch_python_module():
    from utils.desktop_runtime import helper_command
    assert helper_command('utils.ngrok_credential',executable='app.exe',frozen=True)==['app.exe','--ngrok-credential']
    assert helper_command('utils.ngrok_credential',executable='python.exe',frozen=False)==['python.exe','-m','utils.ngrok_credential']

def test_frozen_startup_uses_exe_not_missing_virtual_environment(monkeypatch):
    import sys
    from utils.startup import startup_command
    monkeypatch.setattr(sys,'frozen',True,raising=False)
    monkeypatch.setattr(sys,'executable','C:/App/SZU-Badminton.exe')
    assert '.venv' not in startup_command('C:/App')

def test_exit_permission_fails_closed_for_proxy_and_accepts_direct_host():
    from types import SimpleNamespace
    from utils.desktop_runtime import host_exit_allowed
    from utils.connections import ConnectionConfig
    service=SimpleNamespace(config=ConnectionConfig(remote_mode='ngrok',remote_url='https://example.ngrok-free.dev',users=('owner@example.com',)),proxy_secret='test')
    local={'client':('127.0.0.1',123),'scheme':'http','headers':[(b'host',b'127.0.0.1:8102')]}
    assert host_exit_allowed(local,service)
    proxy={**local,'headers':[(b'host',b'example.ngrok-free.dev'),(b'x-forwarded-proto',b'https')]}
    assert not host_exit_allowed(proxy,service)
