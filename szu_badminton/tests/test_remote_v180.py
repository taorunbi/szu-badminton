import asyncio
import json
import pytest
from utils.connections import ConnectionConfig,ConnectionService
from tests.test_lan_access import request,downstream
from utils.access import LanAccess


def ngrok_config():
    return ConnectionConfig.from_env({'SZU_REMOTE_MODE':'ngrok','SZU_REMOTE_URL':'https://assigned.ngrok-free.app',
        'SZU_NGROK_USERS':'owner@gmail.com'})


def test_ngrok_requires_fixed_free_domain_exact_identity_and_loopback_backend():
    config=ngrok_config()
    assert config.users==('owner@gmail.com',) and not config.lan
    for extra in ({'SZU_REMOTE_URL':'https://evil.example'},{'SZU_REMOTE_URL':'https://assigned.ngrok-free.app/path'},
                  {'SZU_NGROK_USERS':''},{'SZU_LAN_ACCESS':'true'},{'SZU_TLS_CERT':'cert','SZU_TLS_KEY':'key'}):
        with pytest.raises(ValueError):
            ConnectionConfig.from_env({**{'SZU_REMOTE_MODE':'ngrok','SZU_REMOTE_URL':'https://assigned.ngrok-free.app',
                'SZU_NGROK_USERS':'owner@gmail.com'},**extra})


def test_ngrok_without_policy_secret_cannot_access_http_or_socket():
    service=ConnectionService(ngrok_config(),8102)
    service.proxy_secret='a'*43
    gate=LanAccess(downstream,service=service)
    verified=[(b'x-szu-proxy-secret',b'a'*43),(b'x-szu-auth-email',b'owner@gmail.com'),
        (b'x-szu-proxy-host',b'assigned.ngrok-free.app'),(b'x-szu-proxy-proto',b'https')]
    async def run():
        kwargs={'peer':'127.0.0.1','host':'assigned.ngrok-free.app'}
        assert (await request(gate,headers=verified,**kwargs))[0]['status']==303
        for headers in (verified[1:],verified+[(b'x-szu-auth-email',b'other@gmail.com')],
                        verified+[(b'x-szu-proxy-secret',b'wrong')],verified+[(b'origin',b'https://evil.example')]):
            assert (await request(gate,headers=headers,**kwargs))[0]['status']==403
            assert (await request(gate,kind='websocket',headers=headers,**kwargs))[0]['code']==4401
        assert (await request(gate,peer='192.168.1.5',host=kwargs['host'],headers=verified))[0]['status']==403
        token,_=service.pairing.pair(service.pairing.issue_code()['code'],'ngrok:owner@gmail.com','phone')
        h=verified+[(b'cookie',f'szu_control={token}'.encode()),(b'origin',b'https://assigned.ngrok-free.app')]
        assert (await request(gate,headers=h,**kwargs))[0]['status']==200
        assert (await request(gate,kind='websocket',headers=h,**kwargs))[0]['type']=='websocket.accept'
    asyncio.run(run())


def test_non_ascii_private_proxy_header_is_rejected_without_server_error():
    service=ConnectionService(ngrok_config(),8102);service.proxy_secret='a'*43
    result=asyncio.run(request(LanAccess(downstream,service=service),peer='127.0.0.1',host='assigned.ngrok-free.app',
        headers=[(b'x-szu-proxy-secret',b'\xff')]))
    assert result[0]['status']==403


def test_name_publish_and_local_addresses_are_not_marked_phone_verified():
    service=ConnectionService(ConnectionConfig(lan=True),8102,addresses=['192.168.1.2'])
    service.mdns_ready=True
    assert not any(a['verified'] for a in service.addresses()['lan'])
    service.note_transport('http://192.168.1.2:8102','websocket',True)
    assert service.addresses()['lan'][1]['verified']
    service.note_transport('http://192.168.1.2:8102','websocket',False)
    assert not service.addresses()['lan'][1]['connected']


def test_ngrok_policy_replaces_client_identity_and_contains_no_auth_token():
    from utils.ngrok_setup import traffic_policy
    policy=traffic_policy('https://assigned.ngrok-free.app',('owner@gmail.com',),'upstream-random-secret')
    rules=policy['on_http_request']
    assert len(rules)<=5 and rules[0]['actions'][0]['type']=='oauth'
    assert rules[0]['actions'][0]['config']['provider']=='google'
    assert 'owner@gmail.com' in rules[1]['expressions'][0]
    assert rules[1]['actions'][0]['type']=='deny'
    actions=rules[2]['actions']
    assert [a['type'] for a in actions]==['remove-headers','add-headers']
    assert 'x-szu-proxy-secret' in actions[0]['config']['headers']
    assert actions[1]['config']['headers']['x-szu-proxy-secret']=='upstream-random-secret'
    assert actions[1]['config']['headers']['x-szu-auth-email']=='${actions.ngrok.oauth.identity.email}'
    assert 'authtoken' not in json.dumps(policy)
