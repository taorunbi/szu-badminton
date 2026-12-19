# Task: Supabase authenticated transport (independent implementation)

Workspace current root; existing backend szu_badminton. Implement only `utils/platform_client.py`, `tests/test_platform_client.py`, and report `docs/v120-platform-client-report.md`. Do not change SQL, engine, TaskService, app/UI, Android or real config; no subagents. No Git repository. Use project .venv. No real external requests; no secret files/data/logs. TDD (show expected red then green), full pytest at finish.

This is only the authenticated transport for v1.20, not an executor; no booking actions. Actual immutable RPC schema is cloud/supabase/migrations/202611110001_control_plane.sql, deployed after explicit approval to Supabase Free. Primary will integrate windows agent and UI. Keep no passwords in ordinary config/logs/errors; school sessions never go to Supabase. Existing httpx is available transitively; primary will add direct requirements declaration if used.

Public API for primary:

```
class PlatformError(RuntimeError): status:int; code:str
class PlatformIndeterminate(PlatformError): # network unknown for mutation, caller must reconcile
class PlatformClient:
  def __init__(self,url,publishable_key,*,transport=None,timeout=15.0)
  owner_id: str     # from legitimate Auth response user.id
  access_token: str # memory only; never repr/log
  refresh_token: str
  session_id: str   # JWT session_id (informational; server verifies all authorization)
  expires_at: float # absolute epoch
  async def sign_in(self,email,password)->dict # Auth password endpoint only; no school credential
  async def refresh_session(self)->None
  async def sign_out(self)->None
  async def rpc(self,name,payload)->dict|list|None
  async def get_rows(self,table,params=None)->list
  async def aclose(self)->None
```

Validate base HTTPS hosted Supabase project root (`https://<ref>.supabase.co`), no username/password/path/query/fragment or arbitrary destinations. Publishable sb_publishable_ key or legacy anon JWT only, reject sb_secret_ / service_role JWT. Do not decode or accept a client-supplied user_id as auth; server handles signatures. Parse token session_id for binding diagnostics without claiming local signature verification. Sign in normal `/auth/v1/token?grant_type=password`, refresh same refresh_token grant, signout `/auth/v1/logout?scope=local`. Standard JSON Auth user.id/tokens/expires_in used. Token requests serialized where needed; avoid concurrent stale refresh and token overwrite. Class uses httpx.AsyncClient with injectable MockTransport for tests and no redirect following, bounded timeout. Do not turn httpx diagnostics on.

RPC whitelist: platform_join, platform_save_config, platform_register_device, platform_create_task, platform_claim_windows, platform_request_stop, platform_revoke_device, platform_reconcile, platform_update_task. Read tables: platform_profiles/configs/devices/tasks only. Server enforces RLS; always own access token and public apikey header. Parameters passed as JSON safely. No SQL endpoint, no service_role secret.

401 from authenticated resource may do at most one serialized normal refresh and retry (auth failure occurs before RPC). Network error/timeout/5xx on mutation is indeterminate: never auto-replay writes, never pretend task started. Caller must reconcile using task ID/request_id. Reads may raise accurate error without claiming empty results. Auth failures do not include raw credentials or response body; business RPC P0001 can show our bounded static message, other DB errors sanitized. Auth success must not be assumed if malformed response, wrong/missing identity/token; no credentials printed in exceptions.

Test expected behavior: HTTPS/root/secret-key rejection; normal login and headers; owner_id/session_id; wrong password safe errors; one refresh on 401, refresh failure clears auth; concurrent refresh avoids stale token races; timeout mutation single request/indeterminate; reads failure not empty; forbidden table/RPC rejected without network. No tests mirroring implementation strings only.

Report: status DONE/DONE_WITH_CONCERNS/NEEDS_CONTEXT/BLOCKED, files touched, tests commands and actual results, limitations; don't claim executor, cloud task or phone tested. Return only concise status and report path.
