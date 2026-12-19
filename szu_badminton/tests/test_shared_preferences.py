"""真实偏好存储与多控制台修订契约，不使用真实用户数据。"""
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ui.shared_preferences import SharedPreferences, PreferenceConflict
from config.preferences import load_booking_settings, load_court_groups
import pytest
from tempfile import TemporaryDirectory


@pytest.fixture
def tmp_path():
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        yield Path(folder)


def test_second_device_receives_saved_preferences_and_stale_write_cannot_overwrite(tmp_path):
    hub = SharedPreferences(tmp_path/'prefs.json')
    events = []
    token = hub.subscribe(events.append)
    old = hub.snapshot()['revision']
    hub.save_booking({'time_slots':['19:00-20:00','20:00-21:00']},old)
    assert events[-1]['booking']['time_slots'] == ['19:00-20:00','20:00-21:00']
    with pytest.raises(PreferenceConflict):
        hub.save_booking({'time_slots':['08:00-09:00']},old)
    assert load_booking_settings(hub.path)['time_slots'] == ['19:00-20:00','20:00-21:00']
    hub.unsubscribe(token)
    count = len(events)
    hub.save_booking({'allow_single_fallback':False},hub.snapshot()['revision'])
    assert len(events) == count


def test_court_move_keeps_32_unique_and_exclusion_can_restore(tmp_path):
    hub = SharedPreferences(tmp_path/'prefs.json')
    rev = hub.snapshot()['revision']
    hub.move_court('B6','excluded',0,rev)
    assert load_court_groups(hub.path)['excluded'] == ['B6']
    with pytest.raises(PreferenceConflict):
        hub.move_court('B7','excluded',0,rev)
    hub.move_court('B6','normal',1,hub.snapshot()['revision'])
    groups = load_court_groups(hub.path)
    assert groups['excluded'] == [] and groups['normal'][1] == 'B6'
    assert len(set(c for g in groups.values() for c in g)) == 32


def test_running_booking_settings_locked_but_court_exclusion_live(tmp_path):
    hub = SharedPreferences(tmp_path/'prefs.json',is_busy=lambda:True)
    with pytest.raises(PreferenceConflict):
        hub.save_booking({'display_name':'不得修改'},0)
    hub.move_court('C7','excluded',0,0)
    assert load_court_groups(hub.path)['excluded'] == ['C7']


def test_dead_client_cannot_interrupt_save_or_other_clients(tmp_path):
    hub = SharedPreferences(tmp_path/'prefs.json')
    def broken(snapshot):
        if snapshot['revision']: raise RuntimeError('客户端已经删除')
    hub.subscribe(broken)
    received = []
    hub.subscribe(received.append)
    hub.save_booking({'allow_single_fallback':False},0)
    assert received[-1]['booking']['allow_single_fallback'] is False
    assert len(hub.listeners) == 1
