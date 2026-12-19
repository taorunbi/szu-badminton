"""Transport contract tests. All traffic stays inside httpx.MockTransport."""
import asyncio
import base64
import json
import time

import httpx
import pytest


URL = "https://testproject.supabase.co"
KEY = "sb_publishable_offline_example"
OWNER = "11111111-1111-4111-8111-111111111111"
SESSION = "22222222-2222-4222-8222-222222222222"


def jwt(**claims):
    def part(value):
        return base64.urlsafe_b64encode(json.dumps(value).encode()).decode().rstrip("=")
    return part({"alg": "HS256", "typ": "JWT"}) + "." + part(claims) + ".offline-signature"


def session(version=1):
    return {
        "access_token": jwt(sub=OWNER, role="authenticated", session_id=SESSION, version=version),
        "refresh_token": f"offline-refresh-{version}",
        "token_type": "bearer", "expires_in": 3600,
        "user": {"id": OWNER, "email": "offline@example.test"},
    }


def make_client(handler, **kwargs):
    from utils.platform_client import PlatformClient
    return PlatformClient(URL, KEY, transport=httpx.MockTransport(handler), **kwargs)


def run(coro):
    return asyncio.run(coro)


def test_terminal_order_snapshot_rpc_is_allowed_without_task_restart_parameters():
    async def scenario():
        requests=[]
        def handler(request):
            if request.url.path=='/auth/v1/token':return httpx.Response(200,json=session())
            requests.append(request)
            return httpx.Response(200,json={'state':'stopped'})
        client=make_client(handler)
        try:
            await client.sign_in('offline@example.test','offline-only')
            result=await client.rpc('platform_update_order_snapshot',{'p_task':OWNER,'p_lease':SESSION,'p_snapshot':{'result':{'monitoring':False}}})
            assert result['state']=='stopped' and len(requests)==1
            from utils.platform_client import PlatformError
            with pytest.raises(PlatformError):
                await client.rpc('platform_update_order_snapshot',{'p_task':OWNER,'p_lease':SESSION,'p_state':'running','p_snapshot':{}})
            assert len(requests)==1
        finally:await client.aclose()
    run(scenario())


def test_signup_requests_email_confirmation_without_creating_authenticated_executor():
    async def scenario():
        requests=[]
        def handler(request):
            requests.append(request)
            assert request.url.path=='/auth/v1/signup'
            assert json.loads(request.content)=={'email':'offline@example.test','password':'offline-password'}
            assert 'authorization' not in request.headers
            return httpx.Response(200,json={'id':OWNER,'email':'offline@example.test','identities':[]})
        client=make_client(handler)
        try:
            result=await client.sign_up('offline@example.test','offline-password')
            assert '验证' in result['message']
            assert not client.access_token and not client.owner_id
            assert len(requests)==1
        finally:await client.aclose()
    run(scenario())


def test_signup_timeout_is_indeterminate_and_never_automatically_replayed():
    async def scenario():
        requests=[]
        def handler(request):
            requests.append(request);raise httpx.ReadTimeout('offline timeout',request=request)
        client=make_client(handler)
        try:
            from utils.platform_client import PlatformIndeterminate
            with pytest.raises(PlatformIndeterminate):await client.sign_up('offline@example.test','offline-password')
            assert len(requests)==1 and not client.access_token
        finally:await client.aclose()
    run(scenario())


@pytest.mark.parametrize('code,notice',[
    ('email_not_confirmed','邮箱验证'),
    ('email_address_not_authorized','邮件通道'),
    ('over_email_send_rate_limit','发送频率'),
])
def test_authentication_errors_explain_known_causes_without_echoing_private_body(code,notice):
    async def scenario():
        def handler(request):return httpx.Response(400,json={'error_code':code,'msg':'do not echo private body'})
        client=make_client(handler)
        try:
            from utils.platform_client import PlatformError
            with pytest.raises(PlatformError) as found:await client.sign_in('offline@example.test','offline-password')
            assert notice in str(found.value) and 'private' not in str(found.value)
        finally:await client.aclose()
    run(scenario())


@pytest.mark.parametrize('mode,choice,allowed',[
    ('scavenge','今天',True),('scavenge','明天',True),('release','明天',True),
    ('release','今天',False),('scavenge','后天',False),('scavenge',None,False),
])
def test_optional_shared_date_choice_is_validated_before_upload(mode,choice,allowed):
    async def scenario():
        sent=[]
        def handler(request):
            if request.url.path=='/auth/v1/token':return httpx.Response(200,json=session())
            sent.append(request);return httpx.Response(200,json={'revision':2})
        client=make_client(handler)
        try:
            await client.sign_in('offline@example.test','offline-only')
            settings={**public_settings(),'operation_mode':mode,'date_choice':choice}
            if allowed:
                await client.rpc('platform_save_config',{'p_settings':settings,'p_revision':1})
                assert len(sent)==1 and json.loads(sent[0].content)['p_settings']['date_choice']==choice
            else:
                from utils.platform_client import PlatformError
                with pytest.raises(PlatformError):await client.rpc('platform_save_config',{'p_settings':settings,'p_revision':1})
                assert not sent
        finally:await client.aclose()
    run(scenario())


def test_login_routes_password_to_auth_and_uses_own_bearer_for_rpc_and_reads():
    async def scenario():
        requests = []
        def handler(request):
            requests.append(request)
            if request.url.path == "/auth/v1/token":
                assert request.method == "POST"
                assert dict(request.url.params) == {"grant_type": "password"}
                assert json.loads(request.content) == {"email": "offline@example.test", "password": "offline-password"}
                assert "authorization" not in request.headers
                return httpx.Response(200, json=session())
            assert request.headers["apikey"] == KEY
            assert request.headers["authorization"] == "Bearer " + session()["access_token"]
            if request.method == "POST":
                assert request.url.path == "/rest/v1/rpc/platform_create_task"
                assert json.loads(request.content) == {"p_request": OWNER, "p_settings": public_settings()}
                return httpx.Response(200, json={"id": "task-1", "state": "queued"})
            assert request.url.path == "/rest/v1/platform_tasks"
            assert request.url.params["id"] == "eq.task-1"
            return httpx.Response(200, json=[{"id": "task-1"}])
        client = make_client(handler)
        try:
            before = time.time()
            result = await client.sign_in("offline@example.test", "offline-password")
            assert result["user"]["id"] == client.owner_id == OWNER
            assert client.session_id == SESSION
            assert client.refresh_token == "offline-refresh-1"
            assert before + 3599 <= client.expires_at <= time.time() + 3601
            assert "offline-refresh" not in repr(client)
            assert session()["access_token"] not in repr(client)
            assert await client.rpc("platform_create_task", {"p_request": OWNER, "p_settings": public_settings()}) == {"id": "task-1", "state": "queued"}
            assert await client.get_rows("platform_tasks", {"id": "eq.task-1"}) == [{"id": "task-1"}]
            assert len(requests) == 3
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("url", [
    "http://testproject.supabase.co", "https://evil.example", "https://testproject.supabase.co.evil.example",
    "https://user:password@testproject.supabase.co", "https://testproject.supabase.co/path",
    "https://testproject.supabase.co?secret=x", "https://testproject.supabase.co#fragment",
    "https://testproject.supabase.co:444", "https://testproject.supabase.co/../",
])
def test_invalid_destination_rejected_before_network(url):
    from utils.platform_client import PlatformClient, PlatformError
    with pytest.raises(PlatformError):
        PlatformClient(url, KEY, transport=httpx.MockTransport(lambda _: pytest.fail("network forbidden")))


@pytest.mark.parametrize("key", ["sb_secret_do_not_use", "", "random", jwt(role="service_role"), jwt(role="authenticated"), jwt()])
def test_non_public_key_rejected(key):
    from utils.platform_client import PlatformClient, PlatformError
    with pytest.raises(PlatformError) as error:
        PlatformClient(URL, key)
    assert key not in str(error.value) if key else True


def test_legacy_anon_key_is_accepted_but_never_used_as_user_bearer():
    async def scenario():
        from utils.platform_client import PlatformClient
        key = jwt(role="anon")
        def handler(request):
            assert request.headers["apikey"] == key
            assert request.headers.get("authorization") != "Bearer " + key
            return httpx.Response(200, json=session())
        client = PlatformClient(URL + "/", key, transport=httpx.MockTransport(handler))
        try:
            await client.sign_in("offline@example.test", "offline-password")
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("method,name", [("rpc", "platform_identity"), ("rpc", "sql"), ("rpc", "../platform_join"),
                                           ("get_rows", "auth.users"), ("get_rows", "platform_tasks/../users")])
def test_forbidden_rpc_or_table_has_no_network_effect(method, name):
    async def scenario():
        from utils.platform_client import PlatformError
        client = make_client(lambda _: pytest.fail("network forbidden"))
        try:
            with pytest.raises(PlatformError):
                await getattr(client, method)(name, {})
        finally:
            await client.aclose()
    run(scenario())


def test_wrong_password_error_is_sanitized_and_never_sets_auth():
    async def scenario():
        from utils.platform_client import PlatformError
        client = make_client(lambda _: httpx.Response(400, json={"code": "invalid_credentials", "message": "offline-password SECRET-BODY"}))
        try:
            with pytest.raises(PlatformError) as error:
                await client.sign_in("offline@example.test", "offline-password")
            assert error.value.status == 400
            assert error.value.code
            assert "offline-password" not in str(error.value)
            assert "SECRET-BODY" not in str(error.value)
            assert not client.owner_id and not client.access_token and not client.refresh_token
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("change", [
    {"user": {}}, {"user": {"id": "not-a-uuid"}}, {"access_token": "invalid"}, {"refresh_token": ""},
    {"expires_in": -1}, {"expires_in": float("inf")}, {"token_type": "other"},
    {"access_token": jwt(sub="33333333-3333-4333-8333-333333333333", role="authenticated", session_id=SESSION)},
    {"access_token": jwt(sub=OWNER, role="service_role", session_id=SESSION)},
    {"access_token": jwt(sub=OWNER, role="authenticated")},
])
def test_malformed_auth_success_cannot_establish_session(change):
    async def scenario():
        from utils.platform_client import PlatformError
        body = session() | change
        client = make_client(lambda _: httpx.Response(200, json=body) if change.get("expires_in") != float("inf")
                             else httpx.Response(200, content=json.dumps(body), headers={"content-type": "application/json"}))
        try:
            with pytest.raises(PlatformError):
                await client.sign_in("offline@example.test", "offline-password")
            assert (client.owner_id, client.access_token, client.refresh_token, client.session_id, client.expires_at) == ("", "", "", "", 0.0)
        finally:
            await client.aclose()
    run(scenario())


def test_401_refreshes_once_and_retries_with_new_token():
    async def scenario():
        counts = {"refresh": 0, "rpc": 0}
        def handler(request):
            if request.url.path == "/auth/v1/token":
                if request.url.params["grant_type"] == "password":
                    return httpx.Response(200, json=session())
                counts["refresh"] += 1
                assert json.loads(request.content) == {"refresh_token": "offline-refresh-1"}
                return httpx.Response(200, json=session(2))
            counts["rpc"] += 1
            if request.headers["authorization"] == "Bearer " + session()["access_token"]:
                return httpx.Response(401)
            assert request.headers["authorization"] == "Bearer " + session(2)["access_token"]
            return httpx.Response(200, json={"state": "queued"})
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            assert await client.rpc("platform_join", {}) == {"state": "queued"}
            assert counts == {"refresh": 1, "rpc": 2}
            assert client.refresh_token == "offline-refresh-2"
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("refresh_fails", [False, True])
def test_refresh_failure_or_second_401_clears_session_and_never_loops(refresh_fails):
    async def scenario():
        from utils.platform_client import PlatformError
        calls = []
        def handler(request):
            calls.append(str(request.url))
            if request.url.path == "/auth/v1/token":
                if request.url.params["grant_type"] == "password":
                    return httpx.Response(200, json=session())
                return httpx.Response(400, json={"message": "SECRET"}) if refresh_fails else httpx.Response(200, json=session(2))
            return httpx.Response(401)
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            with pytest.raises(PlatformError):
                await client.get_rows("platform_tasks")
            assert len(calls) == (3 if refresh_fails else 4)
            assert not client.access_token and not client.refresh_token and not client.owner_id
        finally:
            await client.aclose()
    run(scenario())


def test_concurrent_401s_share_one_refresh_and_do_not_restore_old_tokens():
    async def scenario():
        refreshes = []
        old_requests = 0
        both_old = asyncio.Event()
        async def handler(request):
            nonlocal old_requests
            if request.url.path == "/auth/v1/token":
                if request.url.params["grant_type"] == "password":
                    return httpx.Response(200, json=session())
                refreshes.append(json.loads(request.content))
                await asyncio.sleep(0)
                return httpx.Response(200, json=session(2))
            if request.headers["authorization"] == "Bearer " + session()["access_token"]:
                old_requests += 1
                if old_requests == 2:
                    both_old.set()
                await both_old.wait()
                return httpx.Response(401)
            assert request.headers["authorization"] == "Bearer " + session(2)["access_token"]
            return httpx.Response(200, json=[{"owner_id": OWNER}])
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            results = await asyncio.gather(client.get_rows("platform_profiles"), client.get_rows("platform_profiles"))
            assert results == [[{"owner_id": OWNER}], [{"owner_id": OWNER}]]
            assert refreshes == [{"refresh_token": "offline-refresh-1"}]
            assert client.access_token == session(2)["access_token"]
        finally:
            await client.aclose()
    run(scenario())


def test_concurrent_manual_refresh_uses_rotating_refresh_token_once():
    async def scenario():
        calls = []
        async def handler(request):
            if request.url.params["grant_type"] == "password":
                return httpx.Response(200, json=session())
            calls.append(json.loads(request.content))
            await asyncio.sleep(0.01)
            return httpx.Response(200, json=session(2))
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            assert await asyncio.gather(client.refresh_session(), client.refresh_session()) == [None, None]
            assert calls == [{"refresh_token": "offline-refresh-1"}]
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("failure", ["timeout", "network", "server", "bad_json", "redirect"])
def test_mutation_uncertainty_never_replays_and_never_claims_started(failure):
    async def scenario():
        from utils.platform_client import PlatformError, PlatformIndeterminate
        writes = []
        def handler(request):
            if request.url.path == "/auth/v1/token":
                return httpx.Response(200, json=session())
            writes.append(request)
            if failure == "timeout":
                raise httpx.ReadTimeout("SECRET transport detail", request=request)
            if failure == "network":
                raise httpx.ConnectError("SECRET transport detail", request=request)
            if failure == "server":
                return httpx.Response(503, text="SECRET server detail")
            if failure == "bad_json":
                return httpx.Response(200, text="SECRET invalid result")
            return httpx.Response(307, headers={"location": "https://evil.example"})
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            with pytest.raises(PlatformError if failure == "redirect" else PlatformIndeterminate) as error:
                await client.rpc("platform_create_task", {"p_request": OWNER})
            assert len(writes) == 1
            assert "SECRET" not in str(error.value)
            if failure == "server":
                assert error.value.status == 503
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("status,body", [(500, {"message": "SECRET"}), (403, {"code": "42501", "message": "SECRET"}),
                                          (200, {"unexpected": "object"})])
def test_reads_fail_accurately_instead_of_returning_empty(status, body):
    async def scenario():
        from utils.platform_client import PlatformError
        client = make_client(lambda request: httpx.Response(200, json=session()) if request.url.path == "/auth/v1/token"
                             else httpx.Response(status, json=body))
        try:
            await client.sign_in("a", "b")
            with pytest.raises(PlatformError) as error:
                await client.get_rows("platform_tasks")
            assert "SECRET" not in str(error.value)
            assert error.value.status == status
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("code,message,exposed", [
    ("P0001", "配置版本冲突，请刷新后重试", True),
    ("P0001", "SECRET untrusted database text", False),
    ("23505", "SECRET SQL internals", False),
])
def test_rpc_business_errors_only_expose_known_static_messages(code, message, exposed):
    async def scenario():
        from utils.platform_client import PlatformError
        client = make_client(lambda request: httpx.Response(200, json=session()) if request.url.path == "/auth/v1/token"
                             else httpx.Response(400, json={"code": code, "message": message, "details": "SECRET"}))
        try:
            await client.sign_in("a", "b")
            with pytest.raises(PlatformError) as error:
                await client.rpc("platform_save_config", {})
            assert (message in str(error.value)) is exposed
            assert "SECRET" not in str(error.value)
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("logout_status", [204, 500])
def test_sign_out_is_local_and_clears_memory_even_if_server_fails(logout_status):
    async def scenario():
        from utils.platform_client import PlatformError
        requests = []
        def handler(request):
            requests.append(request)
            if request.url.path == "/auth/v1/token":
                return httpx.Response(200, json=session())
            assert request.url.path == "/auth/v1/logout"
            assert dict(request.url.params) == {"scope": "local"}
            assert request.headers["authorization"] == "Bearer " + session()["access_token"]
            return httpx.Response(logout_status)
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            if logout_status == 204:
                assert await client.sign_out() is None
            else:
                with pytest.raises(PlatformError):
                    await client.sign_out()
            assert not client.access_token and not client.refresh_token and not client.owner_id
            with pytest.raises(PlatformError):
                await client.rpc("platform_join", {})
            assert len(requests) == 2
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("payload", [
    {"p_snapshot": {"result": {"cookie": "offline-secret"}}},
    {"p_settings": {"nested": [{"school_id": "offline-secret"}]}},
    {"owner_id": OWNER}, {"user_id": OWNER}, {"p_settings": {"password": "offline-secret"}},
])
def test_sensitive_payloads_are_blocked_before_outbound_request(payload):
    async def scenario():
        from utils.platform_client import PlatformError
        requests = []
        client = make_client(lambda request: (requests.append(request) or httpx.Response(200, json=session())))
        try:
            await client.sign_in("a", "b")
            with pytest.raises(PlatformError) as error:
                await client.rpc("platform_save_config", payload)
            assert "offline-secret" not in str(error.value)
            assert len(requests) == 1
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("body", [{"code": "P0001", "message": []}, {"code": "P0001", "message": {"SECRET": "x"}}])
def test_malformed_database_error_is_still_safely_reported(body):
    async def scenario():
        from utils.platform_client import PlatformError
        client = make_client(lambda request: httpx.Response(200, json=session()) if request.url.path == "/auth/v1/token"
                             else httpx.Response(400, json=body))
        try:
            await client.sign_in("a", "b")
            with pytest.raises(PlatformError) as error:
                await client.rpc("platform_join", {})
            assert "SECRET" not in str(error.value)
        finally:
            await client.aclose()
    run(scenario())


def test_stale_401_after_different_login_cannot_replay_write_as_new_account():
    async def scenario():
        from utils.platform_client import PlatformError
        started, release = asyncio.Event(), asyncio.Event()
        writes = []
        auth_calls = 0
        async def handler(request):
            nonlocal auth_calls
            if request.url.path == "/auth/v1/token":
                auth_calls += 1
                body = session(auth_calls)
                if auth_calls == 2:
                    body["user"]["id"] = "33333333-3333-4333-8333-333333333333"
                    body["access_token"] = jwt(sub=body["user"]["id"], role="authenticated", session_id=SESSION)
                return httpx.Response(200, json=body)
            writes.append(request)
            started.set()
            await release.wait()
            return httpx.Response(401)
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            task = asyncio.create_task(client.rpc("platform_create_task", {"p_request": OWNER}))
            await started.wait()
            await client.sign_in("other", "password")
            release.set()
            with pytest.raises(PlatformError):
                await task
            assert len(writes) == 1
            assert client.owner_id == "33333333-3333-4333-8333-333333333333"
            assert client.access_token
        finally:
            release.set()
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("timeout", [0, -1, float("inf"), float("nan"), 121, True])
def test_timeout_is_bounded(timeout):
    from utils.platform_client import PlatformClient, PlatformError
    with pytest.raises(PlatformError):
        PlatformClient(URL, KEY, timeout=timeout)


def test_aclose_drops_session_and_closes_transport():
    async def scenario():
        from utils.platform_client import PlatformError
        requests = []
        client = make_client(lambda request: (requests.append(request) or httpx.Response(200, json=session())))
        await client.sign_in("a", "b")
        await client.aclose()
        assert not client.access_token and not client.refresh_token and not client.owner_id
        with pytest.raises(PlatformError):
            await client.sign_in("a", "b")
        assert len(requests) == 1
    run(scenario())


def public_settings():
    return {
        "operation_mode": "scavenge", "time_slots": ["18:00-19:00", "19:00-20:00"],
        "monitor_duration_seconds": 900, "allow_different_courts": True,
        "allow_single_fallback": False, "display_name": "中文\"值",
        "court_groups": {"high": ["A1"], "normal": [f"{group}{number}" for group in "ABCD" for number in range(1, 9) if f"{group}{number}" != "A1"],
                         "low": [], "excluded": []},
    }


_PUBLIC_ORDER = {"order_id": "public-order-1", "time_slot": "18:00-19:00", "status": "confirmed"}


@pytest.mark.parametrize("snapshot", [
    {"credentials": {"pwd": "offline-school-password"}},
    {"result": [{"name": "JSESSIONID", "value": "offline-school-session", "domain": "school.example"}]},
    {"status": {"pwd": "offline-school-password"}}, {"login_status": ["unexpected"]},
    {"logs": [{"pwd": "offline-school-password"}]}, {"result": {"raw": "offline-school-session"}},
    {"result": {"records": [_PUBLIC_ORDER | {"credentials": {"pwd": "offline-school-password"}}]}},
    {"result": {"records": [_PUBLIC_ORDER | {"role_evidence": {"pwd": "offline-school-password"}}]}},
    {"result": {"ok": "true"}}, {"result": {"error": 1}}, {"result": {"message": {"pwd": "offline-school-password"}}},
    {"result": {"missing": [{"pwd": "offline-school-password"}]}},
    {"result": {"missing_reasons": {"raw": "offline-school-session"}}},
    {"result": {"missing_reasons": {"18:00-19:00": {"pwd": "offline-school-password"}}}},
    {"result": {"records": [{"order_id": "public-order-1"}]}},
    {"result": {"participation_records": [None]}}, {"result": {"records": None}},
    {"result": {"records": [_PUBLIC_ORDER | {"order_id": ""}]}},
    {"logs": ["x"] * 31}, {"logs": ["x" * 1001]}, {"status": "x" * 601},
    {"logs": ["中" * 1000] * 30}, {"result": {"records": [_PUBLIC_ORDER] * 33}},
    {"result": {"missing": ["18:00-19:00"] * 3}}, {"result": {"missing": ["any-text"]}},
    {"result": {"date": "x" * 601}}, {"result": {"records": [_PUBLIC_ORDER | {"role": "x" * 601}]}},
    None, [],
], ids=[f"snapshot-{index}" for index in range(29)])
def test_snapshot_sql_shape_is_enforced_before_any_resource_request(snapshot):
    async def scenario():
        from utils.platform_client import PlatformError
        resource_requests = []
        def handler(request):
            if request.url.path == "/auth/v1/token":
                return httpx.Response(200, json=session())
            resource_requests.append(request)
            return httpx.Response(400, json={"code": "P0001", "message": "任务快照格式错误或过大"})
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            with pytest.raises(PlatformError) as error:
                await client.rpc("platform_update_task", {"p_task": OWNER, "p_lease": SESSION, "p_state": "running", "p_snapshot": snapshot})
            assert resource_requests == []
            assert error.value.status == 0
            assert "offline-school" not in str(error.value)
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("name,payload", [
    ("platform_join", {"credentials": {"pwd": "offline-school-password"}}),
    ("platform_register_device", {"p_device": OWNER, "p_label": {"pwd": "offline-school-password"}}),
    ("platform_create_task", {"p_request": OWNER, "raw": [{"name": "JSESSIONID", "value": "offline-school-session"}]}),
    ("platform_request_stop", {"p_task": {"pwd": "offline-school-password"}}),
    ("platform_save_config", {"p_settings": public_settings() | {"credentials": {"pwd": "offline-school-password"}}}),
    ("platform_save_config", {"p_settings": public_settings() | {"display_name": {"pwd": "offline-school-password"}}}),
    ("platform_save_config", {"p_settings": public_settings() | {"time_slots": [{"pwd": "offline-school-password"}]}}),
    ("platform_save_config", {"p_settings": public_settings() | {"court_groups": {"raw": {"pwd": "offline-school-password"}}}}),
    ("platform_save_config", {"p_settings": public_settings() | {"allow_different_courts": 1}}),
    ("platform_save_config", {"p_settings": public_settings() | {"monitor_duration_seconds": True}}),
    ("platform_save_config", {"p_settings": public_settings() | {"time_slots": ["18:00-20:00"]}}),
    ("platform_save_config", {"p_settings": public_settings() | {"time_slots": ["18:00-19:00"] * 2}}),
    ("platform_save_config", {"p_settings": public_settings() | {"court_groups": {"high": [], "normal": [], "low": [], "excluded": []}}}),
    ("platform_save_config", {"p_settings": public_settings() | {"display_name": " "}}),
    ("platform_save_config", {"p_settings": public_settings() | {"operation_mode": "raw"}}),
    ("platform_save_config", {"p_settings": {"display_name": "only-name"}}),
], ids=[f"rpc-settings-{index}" for index in range(16)])
def test_rpc_parameter_and_settings_whitelists_block_untyped_uploads(name, payload):
    async def scenario():
        from utils.platform_client import PlatformError
        resources = []
        def handler(request):
            if request.url.path == "/auth/v1/token":
                return httpx.Response(200, json=session())
            resources.append(request)
            return httpx.Response(400, json={"code": "P0001"})
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            with pytest.raises(PlatformError):
                await client.rpc(name, payload)
            assert resources == []
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("snapshot", [
    {}, {"result": {}}, {"result": {"records": [_PUBLIC_ORDER]}},
    {"status": "ready", "login_status": "signed_in", "logs": ["public status"], "result": {
        "records": [_PUBLIC_ORDER | {"role": "organizer", "role_evidence": "order detail", "court_name": None}],
        "participation_records": [_PUBLIC_ORDER | {"role": "participant"}],
        "missing": ["19:00-20:00"], "missing_reasons": {"19:00-20:00": "unavailable"},
        "ok": True, "partial": False, "monitoring": True, "payment_monitoring": False,
        "waiting_login": False, "quota_unverified": True, "quota_reached": False,
        "submission_uncertain": False, "submission_rejected": False, "error": False,
        "date": "2026-11-11", "message": "public message", "monitor_started_at": None, "monitor_deadline_at": None,
    }},
])
def test_public_snapshot_minimum_and_full_order_shapes_remain_usable(snapshot):
    async def scenario():
        posted = []
        payload = {"p_task": OWNER, "p_lease": SESSION, "p_state": "running", "p_snapshot": snapshot}
        def handler(request):
            if request.url.path == "/auth/v1/token":
                return httpx.Response(200, json=session())
            posted.append(json.loads(request.content))
            return httpx.Response(200, json={"id": OWNER, "state": "running"})
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            assert await client.rpc("platform_update_task", payload) == {"id": OWNER, "state": "running"}
            assert posted == [payload]
        finally:
            await client.aclose()
    run(scenario())


@pytest.mark.parametrize("name,payload", [
    ("platform_join", {}), ("platform_reconcile", {}),
    ("platform_save_config", {"p_settings": public_settings(), "p_revision": 0}),
    ("platform_register_device", {"p_device": OWNER, "p_label": "offline Windows"}),
    ("platform_create_task", {"p_request": OWNER, "p_mode": "windows", "p_device": SESSION, "p_date": "2026-11-11", "p_settings": public_settings()}),
    ("platform_claim_windows", {"p_task": OWNER, "p_device": SESSION}),
    ("platform_request_stop", {"p_task": OWNER}), ("platform_revoke_device", {"p_device": OWNER}),
])
def test_each_rpc_accepts_its_deployed_parameter_names(name, payload):
    async def scenario():
        posted = []
        def handler(request):
            if request.url.path == "/auth/v1/token":
                return httpx.Response(200, json=session())
            assert request.url.path == "/rest/v1/rpc/" + name
            posted.append(json.loads(request.content))
            return httpx.Response(200, json=None)
        client = make_client(handler)
        try:
            await client.sign_in("a", "b")
            assert await client.rpc(name, payload) is None
            assert posted == [payload]
        finally:
            await client.aclose()
    run(scenario())
