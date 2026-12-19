"""Optional Supabase transport; contains no school login or booking executor.

Use one client on one asyncio event loop. Tokens live only in this instance.
JWT claims below are parsed for consistency/diagnostics, NEVER verified locally;
Supabase Auth and Postgres enforce signatures, identity and authorization.
"""
import asyncio
import base64
import json
import math
import re
import time
from datetime import date
from uuid import UUID

import httpx


class PlatformError(RuntimeError):
    """Safe, bounded error suitable for the caller's UI."""

    def __init__(self, message: str, *, status: int = 0, code: str = "platform_error"):
        super().__init__(message)
        self.status = status
        self.code = code


class PlatformIndeterminate(PlatformError):
    """A write may have committed. Reconcile by task/request ID; do not replay."""


_RPC_PARAMETERS = {
    "platform_join": frozenset(),
    "platform_save_config": frozenset({"p_settings", "p_revision"}),
    "platform_register_device": frozenset({"p_device", "p_label"}),
    "platform_create_task": frozenset({"p_request", "p_mode", "p_device", "p_date", "p_settings"}),
    "platform_claim_windows": frozenset({"p_task", "p_device"}),
    "platform_request_stop": frozenset({"p_task"}),
    "platform_acknowledge_review": frozenset({"p_task"}),
    "platform_revoke_device": frozenset({"p_device"}),
    "platform_reconcile": frozenset(),
    "platform_update_task": frozenset({"p_task", "p_lease", "p_state", "p_snapshot"}),
    "platform_update_order_snapshot": frozenset({"p_task", "p_lease", "p_snapshot"}),
    "platform_issue_pairing": frozenset({"p_device", "p_code", "p_generation"}),
    "platform_pairing_state": frozenset({"p_device"}),
    "platform_revoke_pairing_code": frozenset({"p_device", "p_generation"}),
    "platform_list_controls": frozenset({"p_device"}),
    "platform_revoke_control": frozenset({"p_control"}),
}
_RPCS = frozenset(_RPC_PARAMETERS)
_TABLES = frozenset({"platform_profiles", "platform_configs", "platform_devices", "platform_tasks"})
_SENSITIVE_FIELD = re.compile(
    r"password|passwd|cookie|session|token|storage_state|authtoken|secret|username|school_id|owner_id|user_id|authorization|authentication",
    re.IGNORECASE,
)
_SETTINGS_FIELDS = frozenset({"operation_mode", "time_slots", "monitor_duration_seconds", "allow_different_courts",
                              "allow_single_fallback", "display_name", "court_groups"})
_SETTINGS_OPTIONAL = frozenset({'date_choice'})
_SNAPSHOT_FIELDS = frozenset({"status", "login_status", "logs", "result"})
_RESULT_FLAGS = frozenset({"ok", "partial", "monitoring", "payment_monitoring", "waiting_login", "quota_unverified",
                           "quota_reached", "submission_uncertain", "submission_rejected", "error"})
_RESULT_TEXT = frozenset({"date", "message", "monitor_started_at", "monitor_deadline_at"})
_RESULT_FIELDS = _RESULT_FLAGS | _RESULT_TEXT | {"records", "participation_records", "missing", "missing_reasons"}
_ORDER_FIELDS = frozenset({"time_slot", "court_name", "order_id", "status", "submitted_at", "confirmed_at",
                          "payment_deadline", "origin", "status_checked_at", "server_time_at_submit",
                          "reservation_date", "payment_deadline_source", "role", "role_evidence"})
_SLOT = re.compile(r"[0-9]{2}:[0-9]{2}-[0-9]{2}:[0-9]{2}")
# Exact static messages from the immutable control-plane migration. Never echo
# arbitrary PostgreSQL message/details/hint fields, which can contain input.
_BUSINESS_MESSAGES = frozenset({
    "任务结束后只能同步订单，不能重新启动监测", "订单同步授权不属于当前账号",
    "任务尚未结束，请使用任务状态同步",
    "登录会话已撤销或失效，请重新登录", "平台当前最多接纳50名用户", "预约设置格式错误",
    "不允许同步此设置字段", "预约模式或时间段错误", "请选择一或两个时段", "时间段不合法",
    "两个时段不能重复", "监测时长不合法", "预约策略格式错误", "请填写预约人姓名",
    "场地分组格式错误", "场地分组不合法", "场地分组缺失", "场地重复或不合法",
    "场地分组必须完整包含32个场地", "禁止同步学校凭据或敏感字段", "请先加入平台",
    "配置版本不合法，请刷新", "配置版本冲突，请刷新后重试", "设备归属不符或已撤销",
    "请求编号已使用，不能更换任务参数", "云端执行尚未部署或资源未验证，当前不可启动",
    "执行模式不合法", "目标日期不合法；集中抢场只能预约明天", "绑定电脑不在线或未授权，任务未启动",
    "已有同日期的任务或在途订单待核验", "任务不属于此账号或设备", "任务不可重复领取",
    "设备会话不符或授权已撤销", "设备不属于当前账号", "没有需要停止的任务，或任务状态需先核验",
    "没有待核验的任务，或任务不属于当前账号", "仅待核验状态的任务可手动确认解除", "当前会话未获此设备控制授权，请重新配对",
    "任务状态不合法", "任务租约不属于当前账号", "任务已终止或等待核验",
    "任务快照格式错误或过大", "任务快照过大或格式错误", "任务快照状态格式错误",
    "任务快照日志格式错误", "任务快照仅同步最近30条关键日志", "任务快照结果必须为公开状态对象",
    "任务快照订单格式错误", "任务快照订单数量超过上限", "任务快照包含不允许的订单字段",
    "任务快照订单值格式错误", "任务快照缺少订单核验字段", "任务快照时段格式错误",
    "任务快照目标时段数量错误", "任务快照原因格式错误", "任务快照标志格式错误",
    "任务快照文本格式错误", "任务快照包含不允许的结果字段", "任务快照包含不允许的字段",
})


def _claims(token):
    """Decode untrusted JWT metadata, not its signature or authorization."""
    if not isinstance(token, str) or len(token) > 32768:
        raise ValueError
    parts = token.split(".")
    if len(parts) != 3 or not all(parts) or re.search(r"\s", token):
        raise ValueError
    value = json.loads(base64.b64decode(parts[1] + "=" * (-len(parts[1]) % 4), altchars=b"-_", validate=True))
    if not isinstance(value, dict):
        raise ValueError
    return value


def _object(value, fields, *, limit=None):
    if not isinstance(value, dict) or not value.keys() <= fields:
        raise ValueError
    if limit is not None and len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > limit:
        raise ValueError


def _text(value, limit, *, nullable=False):
    if nullable and value is None:
        return
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError


def _array(value, limit):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError


def _settings(value):
    """Local privacy boundary matching deployed platform_validate_settings."""
    _object(value, _SETTINGS_FIELDS | _SETTINGS_OPTIONAL, limit=8192)
    if not value.keys() >= _SETTINGS_FIELDS:
        raise ValueError
    if value["operation_mode"] not in ("release", "scavenge"):
        raise ValueError
    if 'date_choice' in value and (value['date_choice'] not in ('今天','明天') or
            (value['operation_mode']=='release' and value['date_choice']!='明天')):
        raise ValueError
    slots = value["time_slots"]
    _array(slots, 2)
    if not slots:
        raise ValueError
    for slot in slots:
        if not isinstance(slot, str) or not re.fullmatch(r"(?:0[89]|1[0-9]|2[01]):00-(?:09|1[0-9]|2[0-2]):00", slot):
            raise ValueError
        if int(slot[:2]) + 1 != int(slot[6:8]):
            raise ValueError
    if len(set(slots)) != len(slots):
        raise ValueError
    if type(value["monitor_duration_seconds"]) is not int or value["monitor_duration_seconds"] not in (900, 1800, 2700, 3600, 5400, 7200, 10800, 14400):
        raise ValueError
    if type(value["allow_different_courts"]) is not bool or type(value["allow_single_fallback"]) is not bool:
        raise ValueError
    _text(value["display_name"], 8192)
    if not 1 <= len(value["display_name"].strip(" ")) <= 50:
        raise ValueError
    groups = value["court_groups"]
    _object(groups, {"high", "normal", "low", "excluded"})
    if groups.keys() != {"high", "normal", "low", "excluded"}:
        raise ValueError
    seen = set()
    for courts in groups.values():
        _array(courts, 32)
        for court in courts:
            if not isinstance(court, str) or not re.fullmatch(r"[ABCD][1-8]", court) or court in seen:
                raise ValueError
            seen.add(court)
    if len(seen) != 32:
        raise ValueError


def _snapshot(value):
    """Only the public state/order schema may cross the network boundary."""
    _object(value, _SNAPSHOT_FIELDS, limit=65536)
    for key, item in value.items():
        if key in ("status", "login_status"):
            _text(item, 600)
        elif key == "logs":
            _array(item, 30)
            for line in item:
                _text(line, 1000)
        elif key == "result":
            _object(item, _RESULT_FIELDS)
            for field, result in item.items():
                if field in ("records", "participation_records"):
                    _array(result, 32)
                    for order in result:
                        _object(order, _ORDER_FIELDS)
                        for attr in order.values():
                            _text(attr, 600, nullable=True)
                        for required in ("order_id", "time_slot", "status"):
                            _text(order.get(required), 600)
                        if not order["order_id"]:
                            raise ValueError
                elif field == "missing":
                    _array(result, 2)
                    for slot in result:
                        if not isinstance(slot, str) or not _SLOT.fullmatch(slot):
                            raise ValueError
                elif field == "missing_reasons":
                    if not isinstance(result, dict):
                        raise ValueError
                    for slot, reason in result.items():
                        if not _SLOT.fullmatch(slot):
                            raise ValueError
                        _text(reason, 600)
                elif field in _RESULT_FLAGS:
                    if type(result) is not bool:
                        raise ValueError
                elif field in _RESULT_TEXT:
                    _text(result, 600, nullable=True)


def _rpc_payload(name, payload):
    _object(payload, _RPC_PARAMETERS[name])
    for key, value in payload.items():
        if key == "p_settings":
            _settings(value)
        elif key == "p_snapshot":
            _snapshot(value)
        elif key in ("p_device", "p_request", "p_task", "p_lease", "p_generation", "p_control"):
            if key == "p_device" and name == "platform_create_task" and value is None:
                continue
            if not isinstance(value, str):
                raise ValueError
            UUID(value)
        elif key == 'p_code':
            if not isinstance(value, str) or not re.fullmatch(r'[0-9]{6}', value):
                raise ValueError
        elif key == "p_label":
            _text(value, 60)
            if not value:
                raise ValueError
        elif key == "p_revision":
            if type(value) is not int or not 0 <= value < 2 ** 63:
                raise ValueError
        elif key == "p_date":
            if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
                raise ValueError
            date.fromisoformat(value)
        elif key == "p_mode":
            if value not in ("windows", "cloud"):
                raise ValueError
        elif key == "p_state":
            if value not in ("running", "waiting_login", "stopped", "completed", "failed"):
                raise ValueError


class PlatformClient:
    def __init__(self, url, publishable_key, *, transport=None, timeout=15.0):
        if not isinstance(url, str) or not re.fullmatch(r"https://[a-z0-9]+\.supabase\.co/?", url):
            raise PlatformError("Require a hosted Supabase HTTPS project root.", code="invalid_url")
        try:
            public_key = isinstance(publishable_key, str) and (
                re.fullmatch(r"sb_publishable_[A-Za-z0-9_-]+", publishable_key) is not None
                or _claims(publishable_key).get("role") == "anon"
            )
        except (ValueError, TypeError, UnicodeError):
            public_key = False
        if not public_key:
            raise PlatformError("Require a publishable key or legacy anon key.", code="invalid_key")
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 120:
            raise PlatformError("Timeout must be between zero and 120 seconds.", code="invalid_timeout")
        self._client = httpx.AsyncClient(
            base_url=url.rstrip("/"), headers={"apikey": publishable_key},
            transport=transport, timeout=httpx.Timeout(timeout), follow_redirects=False, trust_env=False,
        )
        self._auth_lock = asyncio.Lock()
        self._generation = 0
        self._identity_generation = 0
        self._closed = False
        self._clear_auth()

    def _clear_auth(self):
        self.owner_id = self.access_token = self.refresh_token = self.session_id = ""
        self.expires_at = 0.0
        self._generation += 1
        self._identity_generation += 1

    def _require_open(self):
        if self._closed:
            raise PlatformError("Platform client is closed.", code="closed")

    def _require_auth(self):
        self._require_open()
        if not self.access_token:
            raise PlatformError("Please sign in to the platform.", status=401, code="not_authenticated")

    @staticmethod
    def _error(response, *, auth=False):
        status = response.status_code
        try:
            body = response.json()
        except (ValueError, UnicodeError):
            body = None
        if auth:
            # 只映射已知错误码，不回显可能含邮箱/凭据的第三方message。
            notices={'email_not_confirmed':'请先完成邮箱验证，再登录绑定电脑',
                'email_address_not_authorized':'当前邮件通道尚不支持此邮箱，请联系平台管理员配置 SMTP',
                'over_email_send_rate_limit':'邮件发送频率已受限，请稍后检查邮箱，不要连续重复注册'}
            error_code=(body.get('error_code') or body.get('code')) if isinstance(body,dict) else None
            if isinstance(error_code,str) and error_code in notices:
                return PlatformError(notices[error_code],status=status,code=error_code)
            return PlatformError("Platform authentication failed. Please sign in again.", status=status, code="auth_failed")
        if (isinstance(body, dict) and body.get("code") == "P0001"
                and isinstance(body.get("message"), str) and body["message"] in _BUSINESS_MESSAGES):
            return PlatformError(body["message"], status=status, code="P0001")
        return PlatformError("Platform request failed.", status=status, code="request_failed")

    async def _send(self, method, path, *, mutation=False, **kwargs):
        self._require_open()
        try:
            response = await self._client.request(method, path, **kwargs)
        except httpx.RequestError:
            error = PlatformIndeterminate if mutation else PlatformError
            raise error("Platform response unavailable; reconcile the request before retrying." if mutation else
                        "Platform connection failed.", code="indeterminate" if mutation else "network_error") from None
        if mutation and response.status_code >= 500:
            raise PlatformIndeterminate("Platform write result is unknown; reconcile before retrying.",
                                        status=response.status_code, code="indeterminate")
        return response

    async def _token_request(self, grant, payload, *, expected_owner=None):
        response = await self._send("POST", "/auth/v1/token", params={"grant_type": grant}, json=payload)
        if not response.is_success:
            raise self._error(response, auth=True)
        try:
            body = response.json()
            owner = body["user"]["id"]
            UUID(owner)
            access, refresh = body["access_token"], body["refresh_token"]
            claims = _claims(access)
            session_id = claims["session_id"]
            UUID(session_id)
            lifetime = body["expires_in"]
            if (claims.get("sub") != owner or claims.get("role") != "authenticated"
                    or (expected_owner is not None and owner != expected_owner)
                    or not isinstance(refresh, str) or not refresh or len(refresh) > 32768
                    or re.search(r"\s", refresh) or body.get("token_type", "").lower() != "bearer"
                    or isinstance(lifetime, bool) or not isinstance(lifetime, (int, float))
                    or not math.isfinite(lifetime) or lifetime <= 0):
                raise ValueError
        except (ValueError, TypeError, KeyError, AttributeError, UnicodeError):
            raise PlatformError("Platform authentication returned an invalid session.", status=response.status_code,
                                code="invalid_session") from None
        self.owner_id, self.access_token, self.refresh_token, self.session_id = owner, access, refresh, session_id
        self.expires_at = time.time() + lifetime
        self._generation += 1
        return body

    async def sign_in(self, email, password) -> dict:
        """Only platform Auth credentials belong here; never school credentials."""
        async with self._auth_lock:
            self._require_open()
            self._clear_auth()
            return await self._token_request("password", {"email": email, "password": password})

    async def sign_up(self, email, password) -> dict:
        """正常邮箱注册；注册回执/邮件发出不等于已验证或已登录。"""
        if (not isinstance(email,str) or len(email)>254 or not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email)
                or not isinstance(password,str) or not 8<=len(password)<=256):
            raise PlatformError('请填写有效邮箱和至少8位平台密码',code='invalid_signup')
        async with self._auth_lock:
            self._require_open()
            response=await self._send('POST','/auth/v1/signup',mutation=True,json={'email':email,'password':password})
            if not response.is_success:raise self._error(response,auth=True)
            try:
                value=response.json()
                if not isinstance(value,dict) or not isinstance(value.get('id') or (value.get('user') or {}).get('id'),str):
                    raise ValueError
            except (ValueError,TypeError,AttributeError):
                raise PlatformIndeterminate('注册回执未能确认，请先检查邮箱；不要连续重复提交',code='indeterminate') from None
            # 即使返回session也不自动绑定；用户验证后需主动登录，且不泄露是否已注册。
            return {'message':'注册申请已提交；如收到验证邮件，请先完成邮箱验证，再登录绑定。'}

    async def _refresh(self, generation):
        async with self._auth_lock:
            self._require_auth()
            if self._generation != generation:
                return
            try:
                await self._token_request("refresh_token", {"refresh_token": self.refresh_token}, expected_owner=self.owner_id)
            except BaseException:
                # A cancelled or failed rotating-token request cannot safely keep
                # using the old refresh token, nor overwrite a subsequent login.
                self._clear_auth()
                raise

    async def refresh_session(self) -> None:
        await self._refresh(self._generation)

    async def sign_out(self) -> None:
        async with self._auth_lock:
            self._require_open()
            try:
                if self.access_token:
                    response = await self._send("POST", "/auth/v1/logout", mutation=True,
                                                params={"scope": "local"}, headers={"Authorization": "Bearer " + self.access_token})
                    if not response.is_success:
                        raise self._error(response, auth=True)
            finally:
                self._clear_auth()

    async def _resource(self, method, path, *, mutation=False, **kwargs):
        self._require_auth()
        generation = self._generation
        identity_generation = self._identity_generation
        for attempt in range(2):
            if self._identity_generation != identity_generation:
                raise PlatformError("Platform session changed; sign in and review the request.", status=401, code="session_changed")
            sent_generation = self._generation
            response = await self._send(method, path, mutation=mutation,
                                        headers={"Authorization": "Bearer " + self.access_token}, **kwargs)
            if self._identity_generation != identity_generation:
                error = PlatformIndeterminate if mutation and response.status_code != 401 else PlatformError
                raise error("Platform session changed; review the original request before retrying.",
                            status=response.status_code, code="session_changed")
            if response.status_code != 401:
                break
            if attempt == 0:
                await self._refresh(generation)
            else:
                async with self._auth_lock:
                    if self._generation == sent_generation:
                        self._clear_auth()
                raise self._error(response, auth=True)
        if not response.is_success:
            raise self._error(response)
        if response.status_code == 204 or not response.content:
            if mutation:
                return None
            raise PlatformError("Platform read returned an invalid result.", status=response.status_code, code="invalid_response")
        try:
            value = response.json()
            if mutation and value is not None and not isinstance(value, (dict, list)):
                raise ValueError
            if not mutation and (not isinstance(value, list) or any(not isinstance(row, dict) for row in value)):
                raise ValueError
            return value
        except (ValueError, UnicodeError):
            error = PlatformIndeterminate if mutation else PlatformError
            raise error("Platform returned an invalid result; reconcile before retrying." if mutation else
                        "Platform read returned an invalid result.", status=response.status_code,
                        code="indeterminate" if mutation else "invalid_response") from None

    async def rpc(self, name, payload) -> dict | list | None:
        if not isinstance(name, str) or name not in _RPCS:
            raise PlatformError("Platform function is not allowed.", code="forbidden_rpc")
        if not isinstance(payload, dict):
            raise PlatformError("Platform parameters must be an object.", code="invalid_payload")
        try:
            # Snapshot parameters before any await and reject non-JSON values.
            # Validate the deployed schema before sending anything: the server's
            # rejection is too late to protect secrets from being uploaded.
            payload = json.loads(json.dumps(payload, allow_nan=False))
            _rpc_payload(name, payload)
            remaining = [payload]
            while remaining:
                value = remaining.pop()
                if isinstance(value, dict):
                    if any(_SENSITIVE_FIELD.search(key) for key in value):
                        raise ValueError
                    remaining.extend(value.values())
                elif isinstance(value, list):
                    remaining.extend(value)
        except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError):
            raise PlatformError("Platform parameters contain sensitive or invalid fields.", code="invalid_payload") from None
        return await self._resource("POST", "/rest/v1/rpc/" + name, mutation=True, json=payload)

    async def get_rows(self, table, params=None) -> list:
        if not isinstance(table, str) or table not in _TABLES:
            raise PlatformError("Platform table is not allowed.", code="forbidden_table")
        return await self._resource("GET", "/rest/v1/" + table, params=params)

    async def aclose(self) -> None:
        async with self._auth_lock:
            self._closed = True
            self._clear_auth()
            await self._client.aclose()
