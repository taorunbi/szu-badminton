"""连接凭证不进入预约配置，测试使用离线临时存储。"""
import tempfile
from pathlib import Path
import pytest
from utils import pairing


def test_numeric_code_is_short_lived_one_use_and_not_persisted():
    clock = [1000.0]
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as folder:
        path = Path(folder)/'devices.json'
        manager = pairing.PairingManager(path, clock=lambda:clock[0])
        code = manager.issue_code()['code']
        assert len(code)==6 and code.isascii() and code.isdigit()
        token, device = manager.pair(code, 'lan:one', '我的手机')
        assert manager.valid_session(token)
        assert not path.exists()
        with pytest.raises(pairing.PairingError): manager.pair(code,'lan:two','另一台')
        restored = pairing.PairingManager(path,clock=lambda:clock[0])
        assert not restored.valid_session(token)
        manager.revoke(device['id'])
        assert not restored.valid_session(token)
        code = manager.issue_code()['code']
        clock[0] += 301
        with pytest.raises(pairing.PairingError,match='过期'): manager.pair(code,'lan:one','手机')


def test_attempt_budget_cooldown_and_regeneration():
    clock = [1000.0]
    manager = pairing.PairingManager(clock=lambda:clock[0])
    code = manager.issue_code()['code']
    for _ in range(5):
        with pytest.raises(pairing.PairingError): manager.pair('wrong','peer','设备')
    with pytest.raises(pairing.PairingError,match='稍后'): manager.pair(code,'peer','设备')
    new = manager.issue_code()['code']
    with pytest.raises(pairing.PairingError,match='稍后'): manager.pair(new,'peer','设备')
    clock[0] += 121
    token,_ = manager.pair(new,'peer','设备')
    assert manager.valid_session(token)
    clock[0] += 12*3600
    assert not manager.valid_session(token)


def test_global_attempt_budget_and_bounded_bookkeeping():
    manager = pairing.PairingManager()
    code = manager.issue_code()['code']
    for i in range(10):
        with pytest.raises(pairing.PairingError): manager.pair('no',f'peer{i}','设备')
    with pytest.raises(pairing.PairingError,match='重新生成'): manager.pair(code,'newpeer','设备')
    assert len(manager.devices())==0
