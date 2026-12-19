"""配对门禁作用于 HTTP/Socket，代理流量不能继承回环免认证权限。"""
import asyncio
from urllib.parse import urlencode
from utils.access import LanAccess, access_context
from utils.connections import ConnectionConfig, ConnectionService


async def request(gate,path='/',peer='192.168.1.5',headers=(),method='GET',body=b'',kind='http',host='192.168.1.2:8102'):
    output = []
    scope = {'type':kind,'path':path,'method':method,'scheme':'http','client':(peer,1111),
             'headers':[(b'host',host.encode()),*headers]}
    async def receive(): return {'type':'http.request','body':body,'more_body':False}
    async def send(message): output.append(message)
    await gate(scope,receive,send)
    return output


async def downstream(scope,receive,send):
    await send({'type':'websocket.accept'} if scope['type']=='websocket' else
               {'type':'http.response.start','status':200,'headers':[]})


def gate_for(env=None):
    service = ConnectionService(ConnectionConfig.from_env(env or {'SZU_LAN_ACCESS':'true'}),8102,addresses=['192.168.1.2'])
    return LanAccess(downstream,service=service),service


def test_lan_pairing_socket_http_admin_and_dns_rebinding():
    gate,service = gate_for()
    async def run():
        assert (await request(gate))[0]['status']==303
        assert (await request(gate,kind='websocket'))[0]['code']==4401
        code = service.pairing.issue_code()['code']
        origin = [(b'origin',b'http://192.168.1.2:8102')]
        assert (await request(gate,'/connect',method='POST',body=b'code=wrong',headers=origin))[0]['status']==403
        response = await request(gate,'/connect',method='POST',headers=origin,body=urlencode({'code':code}).encode())
        assert response[0]['status']==200
        cookie = next(v for k,v in response[0]['headers'] if k==b'set-cookie')
        assert b'HttpOnly' in cookie and b'SameSite=Strict' in cookie
        h = [(b'cookie',cookie.split(b';')[0])]
        assert (await request(gate,headers=h))[0]['status']==200
        assert (await request(gate,kind='websocket',headers=h))[0]['type']=='websocket.accept'
        assert (await request(gate,headers=h+[(b'origin',b'https://evil.example')]))[0]['status']==403
        assert (await request(gate,peer='8.8.8.8',headers=h))[0]['status']==403
        assert (await request(gate,'/connection/status',headers=h))[0]['status']==403
        assert (await request(gate,host='szu-badminton.local:8102',headers=h))[0]['status']==200
        assert (await request(gate,host='evil.local:8102',headers=h))[0]['status']==403
    asyncio.run(run())


def test_remote_proxy_identity_and_secure_cookie_fail_closed():
    gate,_ = gate_for({'SZU_LAN_ACCESS':'false'})
    assert asyncio.run(request(gate))[0]['status']==403
    assert asyncio.run(request(gate,peer='127.0.0.1',host='127.0.0.1:8102'))[0]['status']==200
    remote,service = gate_for({'SZU_REMOTE_MODE':'tailscale','SZU_REMOTE_URL':'https://pc.tail.ts.net',
                              'SZU_TAILSCALE_USERS':'owner@example.com'})
    forwarding = [(b'x-forwarded-host',b'pc.tail.ts.net'),(b'x-forwarded-proto',b'https'),
                  (b'tailscale-user-login',b'owner@example.com')]
    async def run():
        assert (await request(remote,headers=forwarding))[0]['status']==403
        assert (await request(remote,peer='127.0.0.1',host='127.0.0.1:8102',headers=forwarding))[0]['status']==303
        assert (await request(remote,peer='127.0.0.1',headers=forwarding+[(b'tailscale-funnel-request',b'?1')]))[0]['status']==403
        assert (await request(remote,peer='127.0.0.1',headers=forwarding[:-1]))[0]['status']==403
        assert (await request(remote,peer='127.0.0.1',headers=forwarding+[(b'tailscale-user-login',b'other@example.com')]))[0]['status']==403
        code = service.pairing.issue_code()['code']
        response = await request(remote,'/connect',peer='127.0.0.1',host='127.0.0.1:8102',method='POST',
            headers=forwarding+[(b'origin',b'https://pc.tail.ts.net')],body=urlencode({'code':code}).encode())
        assert response[0]['status']==200
        cookie = next(v for k,v in response[0]['headers'] if k==b'set-cookie')
        assert b'Secure' in cookie
        h = forwarding+[(b'cookie',cookie.split(b';')[0])]
        assert (await request(remote,peer='127.0.0.1',headers=h))[0]['status']==200
        assert (await request(remote,'/connection/status',peer='127.0.0.1',headers=h))[0]['status']==403
    asyncio.run(run())


def test_admin_csrf_and_body_limits():
    gate,_ = gate_for()
    async def run():
        assert (await request(gate,'/connection/code',peer='127.0.0.1',host='localhost:8102',method='POST'))[0]['status']==403
        assert (await request(gate,'/connection/code',peer='127.0.0.1',host='localhost:8102',method='POST',
            headers=[(b'origin',b'http://localhost:8102')]))[0]['status']==200
        assert (await request(gate,'/connect',method='POST',body=b'a'*4097,
            headers=[(b'origin',b'http://192.168.1.2:8102')]))[0]['status']==413
    asyncio.run(run())


def test_revocation_disconnects_existing_socket():
    async def run():
        service = ConnectionService(ConnectionConfig.from_env({'SZU_LAN_ACCESS':'true'}),8102,addresses=['192.168.1.2'])
        token,device = service.pairing.pair(service.pairing.issue_code()['code'],'lan:192.168.1.5','手机')
        messages,started = [],asyncio.Event()
        async def socket_app(scope,receive,send):
            await send({'type':'websocket.accept'});started.set()
            await asyncio.Event().wait()
        gate = LanAccess(socket_app,service=service)
        scope = {'type':'websocket','path':'/socket.io/','client':('192.168.1.5',123),
            'headers':[(b'host',b'192.168.1.2:8102'),(b'cookie',f'szu_control={token}'.encode())]}
        async def receive(): await asyncio.Event().wait()
        async def send(value): messages.append(value)
        task = asyncio.create_task(gate(scope,receive,send))
        await started.wait();service.pairing.revoke(device['id'])
        await asyncio.wait_for(task,2)
        assert any(m.get('code')==4401 for m in messages)
    asyncio.run(run())


def test_real_websocket_scheme_matches_browser_http_origin():
    _,service = gate_for()
    scope = {'type':'websocket','scheme':'ws','client':('127.0.0.1',123),
        'headers':[(b'host',b'localhost:8102'),(b'origin',b'http://localhost:8102')]}
    assert access_context(scope,service)['admin']


def test_revoked_http_polling_cannot_deliver_late_control_body():
    async def run():
        _,service = gate_for()
        token,device = service.pairing.pair(service.pairing.issue_code()['code'],'lan:192.168.1.5','手机')
        entered,release = asyncio.Event(),asyncio.Event()
        effects,output = [],[]
        async def app(scope,receive,send):
            entered.set()
            message = await receive()
            effects.append(message.get('body'))
            await send({'type':'http.response.start','status':200,'headers':[]})
        async def receive():
            await release.wait()
            return {'type':'http.request','body':b'control-after-revoke','more_body':False}
        async def send(message): output.append(message)
        scope = {'type':'http','method':'POST','path':'/socket.io/','scheme':'http','client':('192.168.1.5',123),
            'headers':[(b'host',b'192.168.1.2:8102'),(b'cookie',f'szu_control={token}'.encode())]}
        task = asyncio.create_task(LanAccess(app,service=service)(scope,receive,send))
        await entered.wait();service.pairing.revoke(device['id']);release.set()
        await asyncio.wait_for(task,2)
        assert not effects,'撤销之后的在途HTTP控制消息不应传给下游'
        assert output[0]['status']==401
    asyncio.run(run())


def test_revoked_socket_cannot_send_late_private_update():
    async def run():
        _,service = gate_for()
        token,device = service.pairing.pair(service.pairing.issue_code()['code'],'lan:192.168.1.5','手机')
        entered,release = asyncio.Event(),asyncio.Event()
        output=[]
        async def app(scope,receive,send):
            await send({'type':'websocket.accept'});entered.set()
            await release.wait()
            await send({'type':'websocket.send','text':'private-after-revoke'})
        async def receive(): await asyncio.Event().wait()
        async def send(message): output.append(message)
        scope = {'type':'websocket','path':'/socket.io/','scheme':'ws','client':('192.168.1.5',123),
            'headers':[(b'host',b'192.168.1.2:8102'),(b'cookie',f'szu_control={token}'.encode())]}
        task=asyncio.create_task(LanAccess(app,service=service)(scope,receive,send))
        await entered.wait();service.pairing.revoke(device['id']);release.set()
        await asyncio.wait_for(task,2)
        assert not any(m.get('text')=='private-after-revoke' for m in output)
        assert any(m.get('code')==4401 for m in output)
    asyncio.run(run())


def test_revoked_waiting_http_get_is_terminated_without_private_output():
    async def run():
        _,service = gate_for()
        token,device = service.pairing.pair(service.pairing.issue_code()['code'],'lan:192.168.1.5','手机')
        entered,output = asyncio.Event(),[]
        async def app(scope,receive,send):
            entered.set()
            await asyncio.Event().wait()
        async def receive(): await asyncio.Event().wait()
        async def send(message): output.append(message)
        scope = {'type':'http','method':'GET','path':'/socket.io/','scheme':'http','client':('192.168.1.5',123),
            'headers':[(b'host',b'192.168.1.2:8102'),(b'cookie',f'szu_control={token}'.encode())]}
        task=asyncio.create_task(LanAccess(app,service=service)(scope,receive,send))
        await entered.wait();service.pairing.revoke(device['id'])
        await asyncio.wait_for(task,2)
        assert output[0]['status']==401
    asyncio.run(run())
