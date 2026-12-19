import asyncio
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
import pytest
from utils.ngrok_setup import NgrokService,private_directory
from utils.ngrok_credential import credential_api


@pytest.mark.skipif(os.name!='nt',reason='Windows凭据管理器测试')
def test_windows_credential_roundtrip_isolated_target(monkeypatch):
    from utils.ngrok_credential import save_authtoken,get_authtoken
    import utils.ngrok_credential as creds
    import ctypes
    from ctypes import wintypes
    import secrets
    target='SZU-Badminton/test-'+secrets.token_hex(8)
    monkeypatch.setattr(creds,'TARGET',target)
    value='offline-fixture-no-real-ngrok-token'
    api=credential_api();api.CredDeleteW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD];api.CredDeleteW.restype=wintypes.BOOL
    try:
        save_authtoken(value)
        assert get_authtoken()==value
    finally:api.CredDeleteW(target,1,0)


def test_ngrok_private_policy_directory_permissions_and_launch_args(monkeypatch):
    # 真实创建本机ACL保护目录，只替换外部ngrok进程，不开启真实公网。
    from utils import ngrok_setup as mod
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        protected=private_directory(folder)
        assert protected.is_dir()
        protected.rmdir()
        service=SimpleNamespace(config=SimpleNamespace(remote_url='https://assigned.ngrok-free.app',users=('owner@gmail.com',)),port=8102,proxy_secret='')
        ng=NgrokService(service,folder)
        monkeypatch.setattr(ng,'executable',lambda:'official-ngrok-fixture.exe')
        monkeypatch.setattr(mod,'get_authtoken',lambda:'offline-fixture-token')
        captured={}
        class Process:
            returncode=0
            stdout=None
        async def create(*args,**kwargs):captured.update(args=args,env=kwargs['env']);return Process()
        monkeypatch.setattr(mod.asyncio,'create_subprocess_exec',create)
        async def run():
            await ng._launch()
            args=captured['args']
            assert '--inspect=false' in args and '--traffic-policy-file' in args
            assert 'http://127.0.0.1:8102' in args
            assert not any('offline-fixture-token' in str(arg) for arg in args)
            assert captured['env']['NGROK_AUTHTOKEN']=='offline-fixture-token'
            assert 'authtoken' not in (ng._runtime/'agent.json').read_text()
            assert (ng._runtime/'policy.json').exists()
            await ng._discard()
            assert not service.proxy_secret and not list(Path(folder).iterdir())
        asyncio.run(run())


@pytest.mark.parametrize('actual',[None,{'on_http_request':[]},'matching'])
def test_online_requires_the_exact_protected_runtime_policy(monkeypatch,actual):
    """URL存活但策略缺失或变化，不能将公网状态标成安全在线。"""
    import httpx
    service=SimpleNamespace(config=SimpleNamespace(remote_url='https://assigned.ngrok-free.app',users=('owner@gmail.com',)),port=8102,proxy_secret='')
    desired={'on_http_request':[{'actions':[{'type':'deny','config':{'status_code':403}}]}]}
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        ng=NgrokService(service,folder);ng._runtime=Path(folder);ng._api_port=4040
        (ng._runtime/'policy.json').write_text(json.dumps(desired),encoding='utf-8')
        entry={'url':'https://assigned.ngrok-free.app','inspect':False,'upstream':{'url':'http://127.0.0.1:8102'},
               'traffic_policy':json.dumps(desired if actual=='matching' else actual)}
        original=httpx.AsyncClient
        transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'endpoints':[entry]}))
        monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs:original(transport=transport,**kwargs))
        assert asyncio.run(ng._is_online()) is (actual=='matching')
