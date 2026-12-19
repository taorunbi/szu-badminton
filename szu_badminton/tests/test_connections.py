import pytest
from utils import connections


def test_fixed_url_config_is_fail_closed():
    config = connections.ConnectionConfig.from_env({'SZU_LAN_ACCESS':'true'})
    assert config.hostname=='szu-badminton.local' and config.digits==6
    assert config.remote_url==''
    for url in ('http://pc.tail.ts.net','https://evil.example','https://pc.tail.ts.net/?key=secret',
                'https://pc.tail.ts.net/path','https://user:pass@pc.tail.ts.net','https://pc.tail.ts.net:444'):
        with pytest.raises(ValueError):
            connections.ConnectionConfig.from_env({'SZU_REMOTE_MODE':'tailscale','SZU_REMOTE_URL':url,
                                                   'SZU_TAILSCALE_USERS':'owner@example.com'})
    with pytest.raises(ValueError):
        connections.ConnectionConfig.from_env({'SZU_REMOTE_MODE':'cloudflare'})
    with pytest.raises(ValueError):
        connections.ConnectionConfig.from_env({'SZU_PAIRING_DIGITS':'4'})
    with pytest.raises(ValueError):
        connections.ConnectionConfig.from_env({'SZU_REMOTE_MODE':'tailscale',
            'SZU_REMOTE_URL':'https://pc.tail.ts.net','SZU_TAILSCALE_USERS':'owner@example.com',
            'SZU_PAIRING_DIGITS':'4','SZU_LAN_ACCESS':'true'})
    remote = connections.ConnectionConfig.from_env({'SZU_REMOTE_MODE':'tailscale',
        'SZU_REMOTE_URL':'https://pc.tail.ts.net','SZU_TAILSCALE_USERS':'owner@example.com',
        'SZU_PAIRING_DIGITS':'4'})
    assert remote.digits==4


def test_device_name_validation_and_no_secrets_in_addresses():
    for name in ('evil.example','a.b.local','../name','szu bad','-bad.local'):
        with pytest.raises(ValueError): connections.ConnectionConfig.from_env({'SZU_DEVICE_NAME':name})
    config = connections.ConnectionConfig.from_env({'SZU_LAN_ACCESS':'true','SZU_DEVICE_NAME':'court-pc'})
    service = connections.ConnectionService(config,port=8102,addresses=['192.168.1.2'])
    assert service.addresses()['lan'][0]['url']=='http://court-pc.local:8102/'
    assert service.addresses()['lan'][1]['url']=='http://192.168.1.2:8102/'
    assert service.addresses()['lan'][0]['verified'] is False
    assert 'token=' not in connections.qr_svg('https://pc.tail.ts.net/')
    assert '<svg' in connections.qr_svg('https://pc.tail.ts.net/')


def test_remote_port_must_not_silently_change():
    config = connections.ConnectionConfig.from_env({'SZU_REMOTE_MODE':'tailscale',
        'SZU_REMOTE_URL':'https://pc.tail.ts.net','SZU_TAILSCALE_USERS':'owner@example.com'})
    with pytest.raises(ValueError,match='固定后端端口'):
        connections.validate_backend_port(config,8102,8103)
    connections.validate_backend_port(config,8102,8102)
    connections.validate_backend_port(connections.ConnectionConfig(),8102,8103)


def test_remote_https_default_port_and_case_are_normalized():
    config = connections.ConnectionConfig.from_env({'SZU_REMOTE_MODE':'tailscale',
        'SZU_REMOTE_URL':'https://PC.TAIL.ts.net:443/','SZU_TAILSCALE_USERS':'owner@example.com'})
    assert config.remote_url=='https://pc.tail.ts.net'


def test_mdns_checks_hostname_even_if_other_service_has_different_instance(monkeypatch):
    import zeroconf
    registered=[]
    class FakeZeroconf:
        def __init__(self,**kwargs): pass
        def register_service(self,*args,**kwargs): registered.append(True)
        def unregister_service(self,*args): pass
        def close(self): pass
    class OtherHost:
        def __init__(self,*args): pass
        def request(self,*args,**kwargs): return True
        def parsed_addresses(self): return ['192.168.1.90']
    monkeypatch.setattr(zeroconf,'Zeroconf',FakeZeroconf)
    monkeypatch.setattr(zeroconf,'AddressResolver',OtherHost)
    service = connections.ConnectionService(connections.ConnectionConfig(lan=True),8102,addresses=['192.168.1.2'])
    service._publish()
    assert not service.mdns_ready
    assert '冲突' in service.mdns_status
    assert not registered
