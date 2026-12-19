# 独立实现合同：Supabase增量003（只离线，不部署）

保留已部署001/002，不能修改它们，不能访问真实云端或任何凭据。仅改新003 SQL、cloud/tests/pairing.test.mjs、既有database.test.mjs加载003以回归、cloud/package.json test脚本、docs/v120-platform-pairing-report.md。不spawn。主代理负责Python/APK/UI。按TDD取得RED/GREEN，使用现有PGlite，不把单连接当真实并发。

## 业务及最小表结构

- 同一平台账号下，Windows executor由platform_devices.auth_session_id识别。手机由Supabase Auth正常登录，再配对指定本人设备。身份都取platform_identity()/auth.jwt session_id，不接受user_id。
- 新增私有表platform_pair_codes、platform_pair_limits、platform_control_sessions。RLS开启；PUBLIC/anon/authenticated不得直接SELECT/写，仅受限RPC；不能发布到Realtime。
- codes每设备一行：owner/device FK、generation uuid、随机salt(uuid)、code_hash（sha256可用内置sha256(convert_to(...))；不可明文存码）、expires_at（5分钟）、total_attempts（最多10）、consumed_at。只由真实Windows会话生成/撤销。
- limits按device+owner+当前Auth session区分：错误累计5次冷却30秒，错误计数不能通过RAISE回滚；新生成配对码不能清掉手机原有冷却。code total10耗尽需重新生成。
- control_sessions：id UUID、owner/device FK、auth_session_id、label<=60、trusted bool、created_at、expires_at、revoked_at。非信任12小时，信任3天，轮询/重复配对不能延长；独立到期/撤销。有效授权不因新生成配对码丢失。
- platform_devices增量添加可空字段pair_generation uuid、pair_expires timestamptz、pair_completed_generation uuid（没有hash或验证码）。生成时更新generation/expires并清completed；真正成功配对时设置completed=当次generation。不能把码过期或消失当配对成功。旧设备行保留兼容。

## RPC接口（JSON可公开，所有execute先revoke PUBLIC/anon，再grant authenticated）

1. platform_can_control(p_device uuid) -> boolean：只有当前Auth session是该Windows设备会话，或该session有该目标设备未撤销且未过期control grant；设备必须owner相同、未撤销。helper也要保护，不返回私有内容。
2. platform_issue_pairing(p_device uuid,p_code text,p_generation uuid) -> jsonb：仅该Windows会话；p_code必须ASCII6位；盐随机，不能保存/回显码；deadline服务器clock_timestamp()+300秒，不启用4位。相同generation的明确重放不延长期限（参数如变码须拒绝），请求未知由上层读取generation核验。返回status形状如下。
3. platform_pairing_state(p_device uuid) -> jsonb：仅本人设备。字段 available(bool)、paired(bool，仅当前手机grant)、trusted(bool)、expires(epoch秒，code到期)、session_expires(epoch秒或null)、retry_after(秒)、server_time(epoch秒)、generation、completed_generation、reason/message。设备last_seen超过45秒则available=false/原因offline；paired授权可仍保留，不能把离线误当需要重配。码未生成、过期、耗尽、已用完要准确区分。不得返回code/hash/salt或别人的Auth session。此RPC只读。
4. platform_pair_device(p_device uuid,p_code text,p_trust bool,p_label text) -> jsonb：仅本人目标；设备在线/码有效。所有业务失败应结构化返回 {ok:false,reason,message,retry_after}，尤其错误码计数和冷却必须COMMIT。显式错误码 reason=invalid_code；达到5次同样标invalid_code并附retry_after30，下一次冷却reason=cooldown。码错不清掉既有grant。正确后一次性消耗码、设置真实completed_generation，返回{ok:true,expires:grant epoch,trusted,control_id}。已有同session有效grant的重放返回同expires，不能借p_trust升级或续期。过期/撤销后必须新码。
5. platform_revoke_pairing_code(p_device uuid,p_generation uuid) -> jsonb：仅真实Windows会话，只撤销匹配generation，旧操作不能撤销新码。返回state。
6. platform_list_controls(p_device uuid) -> jsonb array：仅该Windows会话；最多最近32项id/label/trusted/expires/created/revoked等公开字段，不返回session_id。
7. platform_revoke_control(p_control uuid) -> void：本人Windows可撤销该设备的手机grant；手机可撤销自己的grant。别的session/owner拒绝。仅阻止后续控制，不取消已接收的自主预约任务或学校订单（手机退出不能停止主机任务）。

## 最小权限接线

- CREATE OR REPLACE现有platform_create_task：原参数/幂等/时间/设备在线/互斥/原截止逻辑保持，只在Windows模式加目标设备can_control检查（在返回旧task前检查，避免撤销后重放读回）。云模式仍明确未部署。Windows自己session可用，不需要为自己配对。
- CREATE OR REPLACE platform_request_stop：先锁目标行并校验owner/当前can_control再改状态；不能用旧grant停止，原queued->stopped、active->stop_requested含义保持。
- 调整own_task SELECT RLS：owner_id=platform_identity且针对该device有can_control。原Windows会话读取不回归，手机配对前/撤销后不能继续读此电脑的任务/订单。profiles/devices/configs原隔离保留。
- 不改预约引擎、001/002租约或状态接口，不新增取消学校预约功能。主机已接收任务即独立执行，phone grant退出/到期不强制停止它。
- 若存在supabase_realtime publication，仅对尚未纳入的platform_devices、platform_tasks添加publication；私有表绝不添加。PGlite可无该publication而跳过，此项需真实部署后另审计，不能宣称已验证WSS。

## 测试与报告

实际测试：两账号、同账号不同session、手机配对前create/stop/read拒绝、正常Windows原调用兼容；无可用码、5min过期、错误计数真的持久、5次30s冷却（用DB改clock字段边界，不sleep30s）、换码不重置冷却、10次耗尽；正确消耗仅一次、completed仅真实成功；12h/3d、重放不续期不升级、过期重配；另一owner不能查看/配对/撤销；撤销后read/create/stop拒绝且主机task仍保留；anon/private表访问拒绝；原database.test全量不回归。

禁止真实部署（用户只批准到002）、禁止注册测试账号/发邮件或学校下单。报告确切命令、RED/GREEN、限制与兼容性。不要读取platform_public.json的值、.env、data或签名目录。
