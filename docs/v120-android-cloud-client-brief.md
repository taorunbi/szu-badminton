# Android Supabase传输库（独立子任务）

当前统一项目已由用户正常平台注册、验证邮件、Windows绑定成功。001/002已真实部署；003配对功能另由实现者离线开发，未获部署批准。不要访问真实服务或读取任何实际public配置值/凭据，不spawn。此子任务不是APK或Android本机执行完成。

## 文件边界

仅新增 android/app/src/main/java/cn/szu/badminton/remote/cloud/SupabaseClient.kt、对应test文件SupabaseClientTest.kt、docs/v120-android-cloud-client-report.md。允许android/app/build.gradle.kts只新增一个testImplementation org.json的官方稳定版本，用于JVM JSON实际解析，不改其他构建参数。不要改MainActivity/RemoteModel/Python/SQL/真实配置。

## 接口

package cn.szu.badminton.remote.cloud

- class PlatformFailure(val status:Int,val reason:String,message:String):Exception(message)
- class PlatformUnknown(...):PlatformFailure：变更请求在网络/5xx/畸形响应时结果未知，不自动重试。
- 可注入 suspend transport：仅收固定Supabase URL下path/method/headers/JSONbody，供离线测试记录；生产用已有OkHttp4.12，不跟随重定向，不关闭TLS验证，取消协程中止Call。请求/响应对象toString不要输出body/bearer。
- class SupabaseClient(baseUrl:String,publishableKey:String,transport:...可选)
- ownerId/accessToken/sessionId/expiresAt（毫秒epoch）/serverOffset（毫秒）只读内存；refresh token仅通过 exportRefreshForSecureStorage():String 给后续Keystore调用方，不日志/普通prefs保存。
- suspend signIn(email,password):Unit；suspend signUp(email,password):String（注册提示，不自动认定已验证/登录）；suspend restore(refreshToken,expectedOwner:String?=null):Unit；suspend refreshSession():Unit；suspend signOut():Unit；close()取消资源并清空凭据。
- suspend rpc(name:String,payload:JSONObject):JSONObject（void返回空JSONObject；list_controls返回JSONArray可用另一rpcArray或generic方法，向报告说明）；suspend rows(table:String,params:Map<String,String>=emptyMap()):JSONArray。

JSON类型可按清晰实现调整，只要报告准确接口供主代理接线。主代理不会直接读SDK内部私有字段。不要给原生手机SDK开放Windows-only注册/claim/update执行器RPC。

## 合同

- HTTPS https://<ref>.supabase.co 根路径，无userinfo/path/query/fragment/非443端口。只接受sb_publishable_公共key；不接受sb_secret或service_role/JWT。
- Auth标准 /auth/v1/token?grant_type=password 或refresh_token；注册/auth/v1/signup；退出/auth/v1/logout?scope=local。凭据只发Auth，不进入RPC/URL/日志。当前本人项目email需验证，不能因为signup200就登录。
- 登录响应Auth.user.id和JWT sub一致、role authenticated、session_id UUID等结构校验；只解析一致性，不宣称本地验证签名。token刷新保留用户与session，防止账号切换后旧401重放/旧token覆盖新账号。并发401最多合并一次正常refresh，然后只重试原401一次。变更超时/5xx不自动重发，调用方用request_id/任务id读回核验。
- rows只允许platform_profiles/configs/devices/tasks。RPC只允许phone所需platform_join/platform_save_config/platform_create_task/platform_request_stop/platform_revoke_device，以及003 platform_pairing_state/platform_pair_device/platform_revoke_control（Windows-only issue/list/revokeCode不能由SDK公开调用）。表/函数校验在出站前。
- 顶层参数白名单与Python保持。p_settings必须完整公开字段operation_mode/time_slots/monitor_duration_seconds/allow_different_courts/allow_single_fallback/display_name/court_groups；组high/normal/low/excluded完整32场地唯一；900/1800/2700/3600/5400/7200/10800/14400时长、一或二不同小时段、布尔严格；禁止未知/敏感字段（特别credentials/pwd对象、Cookie数组不能出站）。phone无p_snapshot API。
- 003 pair_device payload p_device UUID,p_code ASCII6位,p_trust bool,p_label<=60；返回ok=false是明确业务结果而不是网络失败，不能误丢弃reason/retry_after。state payload仅p_device。revoke_control仅p_control UUID。
- 不把401/403/网络失败当空场；不回显原始Auth/DB错误body。可映射已知静态错误（邮箱未验证/发送限流/未配对/失效等），未知显示HTTP与安全通用文案。SDK不提供任何真实学校API。

## 测试

TDD记录缺实现/失败再实现的RED/GREEN。JVM离线注入transport测试登录headers/JSON、注册不登录、token恢复/并发401/账号切换、未知变更不重放、白名单/跨域/secret key拒绝/凭据结构零出站、明确pair失败不混同网络、取消/关闭。不要复用真实网络或真实密码。

现有SDK在work/android-tools/sdk，GRADLE_USER_HOME可设work/android-tools/gradle-cache；当前JDK在PATH。已有Gradle与依赖缓存。可使用工作区构建；如果Windows Unicode路径工具失败如实记录，勿擅自改系统安全/删除用户安装或其它项目文件。主代理负责后续APK整合/签名/实机，所以本任务不要产出APK或触碰签名目录。
