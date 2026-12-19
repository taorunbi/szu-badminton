import hashlib
import base64
import pytest


def test_pkce_grant_requires_correct_verifier_and_is_single_use():
    from utils.native_auth import NativeAuth
    auth=NativeAuth(lambda:'https://assigned.ngrok-free.app',lambda:('owner@example.com',))
    verifier='a'*48;challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
    code=auth.grant(challenge,'s'*32,'ngrok:owner@example.com')
    with pytest.raises(ValueError):auth.exchange(code,'b'*48)
    token=auth.exchange(code,verifier)
    assert auth.verify(token)['email']=='owner@example.com'
    with pytest.raises(ValueError):auth.exchange(code,verifier)


def test_identity_expiry_wrong_account_and_signature_are_rejected():
    from utils.native_auth import NativeAuth
    now=[1000000];auth=NativeAuth(lambda:'https://assigned.ngrok-free.app',lambda:('owner@example.com',),clock=lambda:now[0])
    with pytest.raises(ValueError):auth.grant('x'*43,'s'*32,'ngrok:other@example.com')
    token=auth.issue('owner@example.com')
    with pytest.raises(ValueError):auth.verify(token[:-15]+'a'*15)
    now[0]+=259200
    with pytest.raises(ValueError):auth.verify(token)
    assert auth.jwks()['keys'][0]['alg']=='RS256'


def test_native_policy_keeps_web_oauth_without_self_hosted_key_dependency():
    from utils.ngrok_setup import traffic_policy
    policy=traffic_policy('https://assigned.ngrok-free.app',('owner@example.com',),'secret',native=True)
    rules=policy['on_http_request']
    assert len(rules)<=5
    assert any(a['type']=='oauth' for r in rules for a in r['actions'])
    # 原生请求必须在Windows验签；部署策略不可再引用尚未启动的本域公钥。
    assert not any(a['type']=='jwt-validation' for r in rules for a in r['actions'])
    assert rules[0]['expressions']==["!req.url.path.startsWith('/native/')"]
    assert 'owner@example.com' in rules[1]['expressions'][0]
    headers=rules[-1]['actions'][-1]['config']['headers']
    assert headers['x-szu-auth-email']=='owner@example.com'
    assert headers['x-szu-proxy-secret']=='secret'
