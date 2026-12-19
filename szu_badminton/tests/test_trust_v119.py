import pytest
from tempfile import TemporaryDirectory
from pathlib import Path
from utils.pairing import PairingManager,PairingError


@pytest.fixture
def trusted_path():
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:yield Path(folder)/'control_devices.json'


def test_trusted_device_restores_for_three_days_then_expires(trusted_path):
    now=[1000000.0];path=trusted_path
    first=PairingManager(path,clock=lambda:now[0])
    token,device=first.pair(first.issue_code()['code'],'ngrok:owner@example.com','phone',trust=True)
    assert device['expires']==1259200.0
    assert PairingManager(path,clock=lambda:now[0]).valid_session(token,'ngrok:owner@example.com')
    now[0]=1259200.0
    assert not PairingManager(path,clock=lambda:now[0]).valid_session(token)


def test_revocation_is_persisted_and_temporary_session_is_not(trusted_path):
    path=trusted_path;first=PairingManager(path)
    normal,_=first.pair(first.issue_code()['code'],'ngrok:owner@example.com','temporary')
    trusted,device=first.pair(first.issue_code()['code'],'ngrok:owner@example.com','trusted',trust=True)
    assert not PairingManager(path).valid_session(normal)
    assert first.revoke(device['id'])
    assert not PairingManager(path).valid_session(trusted)


def test_pairing_availability_never_reveals_the_code():
    manager=PairingManager()
    assert manager.public_status()['available'] is False
    code=manager.issue_code()['code']
    assert manager.public_status()['available'] is True
    assert code not in str(manager.public_status())
    manager.revoke_code()
    assert manager.public_status()['available'] is False
    with pytest.raises(PairingError):manager.pair(code,'owner','phone')
