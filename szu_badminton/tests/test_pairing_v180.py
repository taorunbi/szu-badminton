import hashlib
import json
import inspect
import tempfile
from pathlib import Path
import pytest
from utils.pairing import PairingManager, PairingError


@pytest.fixture
def tmp_path():
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        yield Path(folder)


def test_upgrade_revokes_old_authorization_and_removes_only_legacy_files(tmp_path):
    token = 'old-secret-'+'a'*40
    path = tmp_path/'control_devices.json'
    path.write_text(json.dumps({'version':1,'devices':{hashlib.sha256(token.encode()).hexdigest():
        {'id':'old','name':'phone','created':1000,'expires':999999,'remember':True}}}))
    path.with_suffix('.tmp').write_text('old temporary record')
    unrelated = tmp_path/'storage_state.json'; unrelated.write_text('untouched')
    manager = PairingManager(path,clock=lambda:1001)
    assert not manager.valid_session(token)
    assert not path.exists() and not path.with_suffix('.tmp').exists()
    assert unrelated.read_text()=='untouched'


def test_only_ephemeral_principal_bound_session_is_issued(tmp_path):
    now=[1000]
    path=tmp_path/'control_devices.json'
    manager=PairingManager(path,clock=lambda:now[0])
    assert 'remember' not in inspect.signature(manager.pair).parameters
    token,device=manager.pair(manager.issue_code()['code'],'tailscale:owner','我的手机')
    assert device['expires']==44200
    assert manager.valid_session(token,'tailscale:owner')
    assert not manager.valid_session(token,'tailscale:other')
    assert not path.exists()
    assert not PairingManager(path,clock=lambda:now[0]).valid_session(token)
    now[0]=44200
    assert not manager.valid_session(token,'tailscale:owner')


def test_pair_success_event_is_for_exact_generated_code_only():
    manager=PairingManager()
    first=manager.issue_code()
    second=manager.issue_code()
    assert second['generation']>first['generation']
    with pytest.raises(PairingError): manager.pair('bad','peer','phone')
    assert manager.code_status()['completed_generation']==0
    token,device=manager.pair(second['code'],'peer','phone')
    assert manager.code_status()['completed_generation']==second['generation']
    third=manager.issue_code()
    assert manager.code_status()['completed_generation']!=third['generation']
    manager.revoke(device['id'])
    assert not manager.valid_session(token)


def test_invalid_code_has_explicit_reason_not_network_failure():
    manager=PairingManager();manager.issue_code()
    with pytest.raises(PairingError) as exc: manager.pair('wrong','peer','phone')
    assert exc.value.reason=='invalid_code'


def test_fifth_error_blocks_for_30_seconds_and_regeneration_does_not_bypass():
    now=[1000];manager=PairingManager(clock=lambda:now[0]);manager.issue_code()
    for _ in range(5):
        with pytest.raises(PairingError):manager.pair('bad','peer','phone')
    code=manager.issue_code()['code'];now[0]=1029
    with pytest.raises(PairingError):manager.pair(code,'peer','phone')
    now[0]=1030
    token,_=manager.pair(code,'peer','phone')
    assert manager.valid_session(token)
