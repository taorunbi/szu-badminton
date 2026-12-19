from pathlib import Path
from tempfile import TemporaryDirectory
import pytest


def test_phone_launcher_honors_saved_ngrok_instead_of_forcing_lan():
    from utils.launch_mode import phone_environment
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        path=Path(folder)/'connection.json'
        path.write_text('{"SZU_REMOTE_MODE":"ngrok","SZU_REMOTE_URL":"https://assigned.ngrok-free.app","SZU_NGROK_USERS":"owner@example.com","SZU_LAN_ACCESS":"false"}')
        values=phone_environment(path,{})
        assert values['SZU_LAN_ACCESS']=='false' and values['SZU_REMOTE_MODE']=='ngrok'
        assert phone_environment(Path(folder)/'missing.json',{})['SZU_LAN_ACCESS']=='true'


def test_autostart_uses_exact_current_user_python_and_no_secret_arguments():
    from utils.startup import startup_command
    command=startup_command(Path('C:/booking path'))
    assert 'pythonw.exe' in command and 'windows_start.py' in command
    assert 'token' not in command.casefold() and 'powershell' not in command.casefold()


def test_official_managed_ngrok_is_detected_without_global_path(monkeypatch):
    import utils.ngrok_setup as setup
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        exe=Path(folder)/'ngrok.exe';exe.write_bytes(b'offline placeholder, never executed')
        monkeypatch.setattr(setup.shutil,'which',lambda _:None)
        monkeypatch.setattr(setup,'MANAGED_NGROK',exe,raising=False)
        assert setup.NgrokService.executable()==str(exe)


def test_free_ngrok_does_not_inherit_paid_http_proxy_feature():
    from utils.ngrok_setup import agent_environment
    original={'HTTP_PROXY':'http://127.0.0.1:7890','https_proxy':'http://127.0.0.1:7890','PATH':'unchanged'}
    result=agent_environment(original,'synthetic-local-token')
    assert result=={'PATH':'unchanged','NGROK_AUTHTOKEN':'synthetic-local-token'}
    assert 'HTTP_PROXY' in original


def test_first_setup_reuses_installed_browser_instead_of_downloading_chromium(monkeypatch):
    from utils.setup_browser import has_system_browser
    from booking.browser import BrowserManager
    with TemporaryDirectory(dir=Path(__file__).parent) as folder:
        exe=Path(folder)/'edge.exe';exe.write_bytes(b'not executed')
        monkeypatch.setattr(BrowserManager,'_system_browser_candidates',lambda:[('Edge',{'executable_path':str(exe)}),('Chromium',{})])
        assert has_system_browser()
        exe.unlink()
        assert not has_system_browser()
