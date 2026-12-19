import asyncio
import tempfile
import pytest
from pathlib import Path
from types import SimpleNamespace


def test_missing_cli_is_reported_not_online(monkeypatch):
    from utils.ngrok_setup import NgrokService
    service=SimpleNamespace(config=SimpleNamespace(remote_url='',users=()),port=8102,proxy_secret='')
    ng=NgrokService(service)
    monkeypatch.setattr(ng,'executable',lambda:None)
    result=asyncio.run(ng.detect())
    assert result['state']=='not_installed' and not result['installed']
    assert ng.status()['remaining_requests'] is None


def test_sanitized_ngrok_errors_never_echo_token_or_request_body():
    from utils.ngrok_setup import safe_error
    error=safe_error('secret TOKEN password username ERR_NGROK_4018 private URL?token=x')
    assert error['code']=='ERR_NGROK_4018'
    assert 'TOKEN' not in error['message'] and 'private' not in error['message']


def test_public_settings_persist_only_whitelisted_nonsecret_keys():
    from utils.ngrok_setup import save_remote_settings
    from utils.connections import load_connection_config
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        path=Path(folder)/'connection.json'
        save_remote_settings(path,'https://assigned.ngrok-free.dev','owner@gmail.com')
        config=load_connection_config(path,{'SZU_REMOTE_MODE':'off'})
        assert config.remote_mode=='ngrok' and not config.lan
        assert config.remote_url=='https://assigned.ngrok-free.dev'
        assert 'token' not in path.read_text()


@pytest.mark.parametrize('version,state', [('3.14.0','outdated'),('3.29.0','outdated'),('3.30.0','configured')])
def test_version_floor_covers_endpoints_health_api(monkeypatch,version,state):
    import utils.ngrok_setup as module
    service=SimpleNamespace(config=SimpleNamespace(remote_url='',users=()),port=8102,proxy_secret='')
    ng=module.NgrokService(service)
    monkeypatch.setattr(ng,'executable',lambda:'offline-ngrok.exe')
    monkeypatch.setattr(module.subprocess,'run',lambda *a,**kw:SimpleNamespace(stdout=f'ngrok version {version}'.encode()))
    monkeypatch.setattr(module,'get_authtoken',lambda:'synthetic-only')
    assert asyncio.run(ng.detect())['state']==state
