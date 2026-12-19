import asyncio
import pytest
from utils.access import LanAccess
from utils.connections import ConnectionConfig,ConnectionService
from tests.test_lan_access import request,downstream


def test_lan_plaintext_cannot_open_remote_school_credentials_even_if_paired():
    service=ConnectionService(ConnectionConfig(lan=True),8102,addresses=['192.168.1.2'])
    token,_=service.pairing.pair(service.pairing.issue_code()['code'],'lan:192.168.1.5','phone')
    response=asyncio.run(request(LanAccess(downstream,service=service),'/school/login',
        headers=[(b'cookie',f'szu_control={token}'.encode())]))
    assert response[0]['status']==403


def test_login_navigation_is_restricted_to_school_authentication_not_arbitrary_control():
    from utils.school_login import allowed_auth_url
    for url in ('https://authserver.szu.edu.cn/authserver/login?service=abc',
                'https://authserver.szu.edu.cn/authserver/verify',
                'https://webvpn.szu.edu.cn/login',
                'https://ehall.szu.edu.cn/qljfwapp/sys/lwSzuCgyy/index.do#/sportVenue'):
        assert allowed_auth_url(url)
    for url in ('file:///C:/Users/private.txt','http://authserver.szu.edu.cn/authserver/login',
                'https://authserver.szu.edu.cn.evil.test/authserver/login',
                'https://authserver.szu.edu.cn/retrieve-password/retrievePassword/index.html',
                'https://authserver.szu.edu.cn/authserver/accountActivation','https://evil.test/',
                'https://ehall.szu.edu.cn/other-app'):
        assert not allowed_auth_url(url)


def test_other_devices_cannot_take_over_active_login_lease():
    from utils.school_login import SchoolLoginService
    from booking.task_service import TaskService
    service=SchoolLoginService(TaskService())
    service.claim('device-one')
    with pytest.raises(PermissionError):service.claim('device-two')
    service.release('device-one')
    service.claim('device-two')


def test_invalid_remote_coordinates_and_keys_are_rejected_without_page_access():
    from utils.school_login import validate_action
    for action in ({'kind':'goto','url':'https://evil.test'},{'kind':'evaluate','code':'x'},
        {'kind':'click','x':-1,'y':0},{'kind':'key','key':'Control+L'},
        {'kind':'drag','points':[[1,2]]*100},{'kind':'fill','field':'x','value':'x'*4096}):
        with pytest.raises(ValueError):validate_action(action,1440,920)


def test_device_logout_revokes_current_session_without_touching_booking_task():
    service=ConnectionService(ConnectionConfig(lan=True),8102,addresses=['192.168.1.2'])
    token,_=service.pairing.pair(service.pairing.issue_code()['code'],'lan:192.168.1.5','phone')
    response=asyncio.run(request(LanAccess(downstream,service=service),'/connect/logout',method='POST',
        headers=[(b'cookie',f'szu_control={token}'.encode()),(b'origin',b'http://192.168.1.2:8102')]))
    assert response[0]['status']==200 and not service.pairing.valid_session(token)


def test_no_task_closed_browser_can_be_replaced_without_restarting_active_engine():
    from types import SimpleNamespace
    from utils.school_login import SchoolLoginService
    from booking.task_service import TaskService
    tasks=TaskService();tasks.engine=SimpleNamespace(browser=SimpleNamespace(page=SimpleNamespace(is_closed=lambda:True)))
    helper=SchoolLoginService(tasks)
    assert helper._browser() is None


def test_initial_navigation_pending_browser_cannot_be_adopted():
    from types import SimpleNamespace
    from utils.school_login import SchoolLoginService
    from booking.task_service import TaskService
    helper=SchoolLoginService(TaskService())
    helper._owned=SimpleNamespace(page=SimpleNamespace(is_closed=lambda:False))
    assert helper.take_browser(None,None) is None


def test_release_retains_redaction_context_for_retained_auth_page():
    from utils.school_login import SchoolLoginService
    from booking.task_service import TaskService
    helper=SchoolLoginService(TaskService());helper.claim('phone')
    helper._sensitive.append('synthetic-student');helper.release('phone')
    assert 'synthetic-student' in helper._sensitive


def test_auth_guard_blocks_forbidden_redirect_before_browser_follows():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from utils.school_login import SchoolLoginService
    from booking.task_service import TaskService
    helper=SchoolLoginService(TaskService());helper.claim('phone')
    session=SimpleNamespace(send=AsyncMock())
    asyncio.run(helper._cdp_guard({'requestId':'redirect-second-hop','resourceType':'Document',
        'request':{'url':'https://evil.test/'}},session))
    session.send.assert_awaited_once_with('Fetch.failRequest',{'requestId':'redirect-second-hop','errorReason':'BlockedByClient'})


def test_guard_is_installed_on_context_to_cover_popup_first_request():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock,Mock
    from utils.school_login import SchoolLoginService
    from booking.task_service import TaskService
    session=SimpleNamespace(send=AsyncMock(),on=Mock())
    context=SimpleNamespace(route=AsyncMock(),pages=[],new_cdp_session=AsyncMock(return_value=session))
    page=SimpleNamespace(is_closed=lambda:False,context=context,on=Mock(),route=AsyncMock())
    helper=SchoolLoginService(TaskService());helper._owned=SimpleNamespace(page=page)
    asyncio.run(helper._install_guard())
    context.route.assert_awaited_once();page.route.assert_not_awaited()


def test_pending_browser_start_handoff_waits_for_initial_navigation(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    import utils.school_login as module
    from booking.task_service import TaskService
    async def run():
        started=asyncio.Event();complete=asyncio.Event()
        browser=SimpleNamespace(page=SimpleNamespace(is_closed=lambda:False,url='https://authserver.szu.edu.cn/authserver/login'))
        async def start():started.set();await complete.wait()
        browser.start=start;browser.close=AsyncMock()
        monkeypatch.setattr(module,'BrowserManager',lambda *args:browser)
        helper=module.SchoolLoginService(TaskService())
        helper._install_guard=AsyncMock();helper._snapshot=AsyncMock(return_value={})
        pending=asyncio.create_task(helper.begin('phone'));await started.wait()
        assert helper.is_initializing and helper.take_browser(None,None) is None
        complete.set();await pending
        assert not helper.is_initializing and helper.take_browser(None,None) is browser
    asyncio.run(run())
