import asyncio,json
from pathlib import Path
from tempfile import TemporaryDirectory
from utils.connections import ConnectionConfig,ConnectionService
from utils.access import LanAccess
from utils.native_auth import NativeAuth
from utils.native_api import NativeController
from ui.shared_preferences import SharedPreferences
from booking.task_service import TaskService
from tests.test_lan_access import request,downstream


def test_native_requests_need_identity_and_pairing_and_revocation_is_immediate():
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        config=ConnectionConfig.from_env({'SZU_REMOTE_MODE':'ngrok','SZU_REMOTE_URL':'https://assigned.ngrok-free.app','SZU_NGROK_USERS':'owner@example.com'})
        service=ConnectionService(config,8102);service.proxy_secret='s'*43
        service.native_auth=NativeAuth(lambda:config.remote_url,lambda:config.users)
        service.native=NativeController(TaskService(),SharedPreferences(Path(folder)/'prefs.json'),None)
        gate=LanAccess(downstream,service=service)
        proxy=[(b'x-szu-proxy-secret',b's'*43),(b'x-szu-auth-email',b'owner@example.com'),(b'x-szu-proxy-host',b'assigned.ngrok-free.app'),(b'x-szu-proxy-proto',b'https')]
        identity=(b'authorization',('Bearer '+service.native_auth.issue('owner@example.com')).encode())
        async def run():
            async def call(path,extra=(),**kwargs):return await request(gate,path,peer='127.0.0.1',host='assigned.ngrok-free.app',headers=proxy+list(extra),**kwargs)
            assert (await call('/native/state'))[0]['status']==401
            assert (await call('/native/state',[(b'authorization',b'Bearer forged')]))[0]['status']==401
            assert (await call('/native/state',[identity]))[0]['status']==401
            availability=await call('/native/pairing',[identity]);assert json.loads(availability[1]['body'])['available'] is False
            code=service.pairing.issue_code()['code']
            paired=await call('/native/pair',[identity],method='POST',body=json.dumps({'code':code}).encode())
            token=json.loads(paired[1]['body'])['device_token'];session=(b'x-device-session',token.encode())
            state=await call('/native/state',[identity,session]);assert state[0]['status']==200
            assert 'password' not in state[1]['body'].decode()
            # 请求体尚在传输时撤销，不能仍然执行配置写入。
            old_revision=service.native.preferences.revision
            async def revoked_receive():
                service.pairing.revoke(service.pairing.devices()[0]['id'])
                return {'type':'http.request','body':json.dumps({'revision':old_revision,'booking':{'display_name':'should-not-save'}}).encode()}
            events=[]
            async def collect(event):events.append(event)
            scope={'type':'http','path':'/native/config','method':'POST','scheme':'https','server':('assigned.ngrok-free.app',443),'client':('127.0.0.1',1234),'headers':[(b'host',b'assigned.ngrok-free.app'),*proxy,identity,session]}
            await gate(scope,revoked_receive,collect)
            assert events[0]['status']==401
            assert service.native.preferences.revision==old_revision
            code=service.pairing.issue_code()['code']
            paired=await call('/native/pair',[identity],method='POST',body=json.dumps({'code':code}).encode())
            token=json.loads(paired[1]['body'])['device_token'];session=(b'x-device-session',token.encode())
            device=service.pairing.devices()[0];service.pairing.revoke(device['id'])
            assert (await call('/native/state',[identity,session]))[0]['status']==401
            code=service.pairing.issue_code()['code']
            paired=await call('/native/pair',[identity],method='POST',body=json.dumps({'code':code}).encode())
            session=(b'x-device-session',json.loads(paired[1]['body'])['device_token'].encode())
            logged_out=await call('/native/logout',[identity,session],method='POST',body=b'{}')
            assert logged_out[0]['status']==200 and not service.pairing.devices()
        asyncio.run(run())


def test_native_websocket_sends_server_clock_not_only_comparison_fields():
    from types import SimpleNamespace
    from utils.pairing import PairingManager
    from utils.native_gateway import native_events
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        manager=PairingManager();token,_=manager.pair(manager.issue_code()['code'],'ngrok:owner@example.com','offline')
        controller=NativeController(TaskService(),SharedPreferences(Path(folder)/'prefs.json'),None)
        baseline_listeners=len(controller.preferences.listeners)
        service=SimpleNamespace(native=controller,pairing=manager,config=SimpleNamespace(remote_url='https://assigned.ngrok-free.app'),note_transport=lambda *_:None)
        async def run():
            arrived=asyncio.Event();events=[]
            async def send(event):
                events.append(event)
                if event['type']=='websocket.send':arrived.set()
            async def receive():
                await arrived.wait();return {'type':'websocket.disconnect'}
            await native_events(SimpleNamespace(service=service),{},receive,send,'ngrok:owner@example.com',token)
            wire=json.loads(next(e['text'] for e in events if e['type']=='websocket.send'))
            assert wire['snapshot']['server_time']
        asyncio.run(run())
        assert not controller.tasks._subscribers and len(controller.preferences.listeners)==baseline_listeners
        controller.close()
        assert not controller.preferences.listeners
