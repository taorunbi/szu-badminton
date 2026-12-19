# 增量003离线实现记录

状态：IN_PROGRESS。仅本地实现，未部署、未访问真实账号、凭据、学校或Supabase。

## 合同与决策

- 合同：`docs/v120-platform-pairing-brief.md`；主代理补充可选 `date_choice`，旧配置保留兼容。
- 仅修改新003 SQL、pairing.test.mjs、database.test.mjs加载003、package.json测试脚本和本报告。
- 001原始SHA256：BE46319836FF9BE2248C7097B8C897BD24C47DC29DA55FB8E02A3D1701CDC90D；002原始哈希在完成时复验。
- Ruling：使用目标设备行锁串行化生成/兑换，错误尝试以结构化结果返回而不抛异常，确保计数提交。PGlite单连接只验证语义，不代表真实并发验收。
- Ruling：若现存supabase_realtime为FOR ALL TABLES或按整个public schema发布则拒绝整个迁移，不更改用户publication；普通逐表publication仅补devices/tasks。
- Ruling：同一当前generation的issue重放不续期、不换码；旧generation撤销不影响新码。调用方仍应按brief先读取generation核验未知请求，不盲重发旧issue。
- Ruling：控制授权按独立grant保留历史，失效后重新配对生成新control_id；有效grant重放不升级、不续期、不消耗新码。

## 测试计划

先验证配对前权限、计数冷却持久、耗尽、实际完成事件、固定grant、撤销及目标隔离、原RPC与旧配置兼容、publication保护，再实现SQL。完成后运行完整npm test并记录确切输出。

RED：`node --test tests/pairing.test.mjs` → 12项失败、0通过，6.03秒。明确出现未配对手机create本应拒绝却成功、date_choice被旧校验拒绝、新RPC/私有表尚不存在、publication尚未补表/拒绝all-tables等预期失败。

首轮实现：修复PL/pgSQL IF表达式内CASE需括号的语法错误后，全量出现10通过/3失败（含父用例）。两处为测试适配：PGlite date列返回Date；用DB模拟过期必须同时前移created_at以满足expires>created约束。修正后完整npm test → 13通过、0失败，6.59秒。

额外隐私边界RED→GREEN：`node --test --test-name-pattern='schema-wide' tests/pairing.test.mjs` 最初1失败（schema-wide publication未被拒绝）；加入pg_publication_namespace检查后1通过，1.90秒。
