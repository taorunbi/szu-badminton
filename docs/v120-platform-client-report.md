# v1.20 独立 Supabase 认证传输层报告

状态：**DONE**（仅本次独立传输层范围）

日期：2026-11-11。依据 `v120-platform-client-brief.md`、`v120-revised-scope.md` 以及已应用的 `202611110001_control_plane.sql` 实现；未修改或重放迁移。

## 文件范围

- 新增 `szu_badminton/utils/platform_client.py`。
- 新增 `szu_badminton/tests/test_platform_client.py`。
- 新增本报告 `docs/v120-platform-client-report.md`。

未修改 app/UI、学校登录、预约引擎、TaskService、Android、EXE 打包路径、SQL 或真实配置。未读取真实凭据文件；未调用真实 Supabase、学校或预约接口。无 Git 仓库，未创建提交。

## 已实现

提供 brief 指定的 `PlatformError`、`PlatformIndeterminate` 和 `PlatformClient` 公共接口。只允许托管 Supabase HTTPS 项目根地址、publishable key 或 legacy anon JWT；拒绝自定义域名、路径、查询参数、片段、用户信息、端口和高权限 key。禁用重定向、环境代理，未开启 httpx 调试配置，超时必须大于零且不超过 120 秒。

平台密码只提交至 Auth password grant；刷新使用 refresh_token grant；退出使用 `scope=local`。用户身份来自成功 Auth 响应的 `user.id`，同时检查 JWT 的 sub 一致性和 authenticated role。JWT session_id 只作本地一致性和绑定诊断，**未进行本地签名验证，也不替代服务端验证和 RLS**。会话仅驻留内存，退出/关闭/刷新失败会清空。默认对象 repr 不包含 token。

登录、刷新、退出串行化。并发 401 只合并一次正常刷新，各原请求最多重试一次；并发手动刷新避免重复消费旋转 refresh token。账号在请求过程中切换时禁止以新账号重放旧写入；旧 401 不会清空新会话。

只允许 brief 指定的 9 个 RPC 和 4 张读取表；所有资源请求使用当前用户 bearer token 与公开 apikey。RPC 参数以 JSON 提交；每个函数仅接受已部署 SQL 的形参名称和对应值类型，明确校验 UUID、日期、版本、标签、模式和状态。`p_settings` 在本地检查完整公开字段、类型、合法时段、32 个不重复场地和 8192 UTF-8 字节上限；`p_snapshot` 按 `platform_validate_snapshot` 的字段、类型、层级、公开订单必需字段、字符串/数组限制和 65536 UTF-8 字节上限校验。未知字段、credentials/raw 对象、name/value Cookie 数组不能产生资源请求。原有递归敏感键拦截仍作为额外防线；不能把服务端拒收当成阻止上传。服务端仍负责归属、RLS、业务状态及缺失 RPC 形参校验；本地允许形参子集，但已提供参数必须符合白名单。

写入遇到网络异常、超时、5xx 或成功响应无法解释时抛出 `PlatformIndeterminate`，不自动重放；调用方须凭 task ID / request_id 核验。读取失败抛出明确错误，不伪装为空列表。错误信息不回显 Auth 响应正文、SQL details/hint 或原始网络异常；只允许展示迁移中已知且有界的静态 P0001 业务消息。

## 实际验证

执行目录均为 `szu_badminton`，使用项目 `.venv`，新增测试全部采用 `httpx.MockTransport` 和虚构身份/凭据，无真实外部请求。

1. 首次 RED：`.\.venv\Scripts\python.exe -m pytest tests/test_platform_client.py -q` → **52 failed, 2 warnings in 1.48s**，均因尚无 `utils.platform_client`。两条 warning 是已有 `.pytest_cache` 写入权限问题。
2. 初次实现验证：加上 `-p no:cacheprovider --tb=short` → **49 passed, 3 failed in 0.70s**。3 项失败均为测试把 httpx QueryParams 直接与 dict 比较，修正为显式 dict 转换。
3. 追加安全边界 RED：相同命令 → **58 passed, 8 failed in 0.71s**。发现未拦截敏感 JSON 字段、畸形 DB message 类型异常、账号切换后旧 401 会重放；均补充测试后修复。
4. 定向 GREEN：`.\.venv\Scripts\python.exe -m pytest tests/test_platform_client.py -q -p no:cacheprovider --tb=short` → **66 passed in 0.34s**，退出码 0，无 warning。
5. 全量回归：`.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=short` → **331 passed in 3.60s**，退出码 0，无 warning。

### 独立复核后的隐私修复（最终交付结果）

复核确认原来的敏感键 regex 不是足够的出站隐私边界。虚构的 `credentials/pwd` 对象，以及放在 result 中的 name/value/domain Cookie 数组，都能先发出 POST 再由 SQL 拒收。原来的 66 项绿色结果未覆盖这一问题，不能据此声称学校会话结构已全部阻止出站。

按 TDD 补充“本地失败且资源请求数为零”的负例，再实施上述 SQL 结构白名单。未修改 SQL、引擎、UI 或其他交付文件。原来用于测试传输行为的虚构 request ID 改为合法 UUID，设置 fixture 改为合法完整设置，保留其 HTTP/刷新/不重放断言。

1. 新增 RED：`.\.venv\Scripts\python.exe -m pytest tests/test_platform_client.py -q -p no:cacheprovider --tb=short` → **45 failed, 78 passed in 2.18s**，退出码 1。45 项失败都证实非法结构先产生了资源 POST；包括复核给出的两种虚构凭据/会话载荷、嵌套类型错误、未知形参/设置字段、公开订单缺必需字段、大小/长度/数量超限。
2. 修复后定向 GREEN：相同命令 → **123 passed in 0.60s**，退出码 0，无 warning。复核载荷及所有负例均在任何资源请求前拒绝；空 snapshot、空 result、最小公开订单、完整公开状态及订单、各 RPC 合法形参仍可传输。
3. 最终全量回归：`.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=short` → **388 passed in 3.51s**，退出码 0，无 warning。原 401 单次刷新、旋转 token 并发合并、账号切换不重放、mutation 不确定结果等测试保留并通过。

以上均为 `httpx.MockTransport` 或既有离线测试，没有真实 Supabase、学校登录或预约请求。

默认沙箱下启动 asyncio 测试曾无输出挂起；使用获准的非沙箱离线测试运行取得上述实际结果。没有将挂起进程视为通过，也未停止其他任务进程。最终验证关闭 pytest cache 插件以避免环境缓存权限告警。

测试覆盖受限目的地和公开 key、正常 Auth 路由/JSON/资源 headers、owner/session/过期时间、错误密码和畸形会话、并发自动与手动刷新、刷新失败和第二次 401 清空、写入超时/网络/5xx/畸形响应不重放、禁止重定向、读取失败、函数/表白名单、静态业务错误、敏感字段出站拦截、账号切换、退出及关闭。

## 限制和交接

- 这是可选的平台出站传输模块，**尚未接入 Windows app/UI/agent**；不改变独立 Windows 使用方式，不代表整个 v1.20 完成。
- 未测试真实平台 Auth、RLS、配对、设备、远程任务或真实网络；只验证客户端在模拟协议边界的行为。未测试手机、EXE、APK、Oracle 或云执行器；没有真实预约/下单测试。
- 使用同一 asyncio 事件循环管理一个客户端。调用方应显式关闭客户端；本模块不持久化 token，也不提供操作系统凭据存储。
- 本地结构白名单及敏感字段检查不能识别合法公开字符串字段内人为粘贴的任意密码/Cookie。调用方必须只构造公开偏好/状态快照并脱敏自由文本，不得把学校凭据或登录会话伪装为公开消息。
- `PlatformIndeterminate` 必须交由上层核验，不能直接重发 mutation 或宣称任务已启动。取消中的 mutation 也应由上层按在途请求核验。
- 当前通过现有环境中的 httpx 0.28.1 运行；直接依赖声明由主任务处理，本次按约定未修改 requirements。
