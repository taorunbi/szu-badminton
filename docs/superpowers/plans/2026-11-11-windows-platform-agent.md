# Windows optional platform agent implementation plan

**Goal:** 在已部署的 Supabase 上增量接入本人 Windows 执行器，不改变独立抢场算法。
**Spec:** docs/v120-revised-scope.md。数据库不重建、不重放迁移；Oracle暂停。

## 已验证前提

官方 Python 构建的目录式 EXE 已实际启动、刷新恢复配置及退出；388项离线测试通过（缓存写入警告不影响测试结果）。传输库已实现，尚无真实平台账号端到端验证。

## Task 1: 可选出站执行器

- [ ] tests/test_platform_agent.py：未绑定不查询；自己设备任务才领取；本地已有任务不启动；领取结果未知不盲启动；租约/截止过期停止远控任务；独立本地任务不断线停止；公开快照不含学校信息。
- [ ] utils/platform_agent.py：基于既有 PlatformClient，串行 tick、10秒心跳、30秒租约，后台执行/页面连接分离；只发公开白名单快照。
- [ ] utils/native_api.py 增加受控的 start_platform 适配，复用同一 TaskService/BookingEngine，原始截止时间注入适配层，不能重置。
- [ ] 对该阶段进行全量离线回归，真实学校不提交。

## Task 2: 绑定入口

- [ ] 本机管理员才能登录/解绑平台，普通本地模式无网络依赖；只存公共项目地址/发布密钥，不存明文密码或学校Session。
- [ ] 配置版本冲突显示真实错误；启动仅在服务确认后展示；退出不误停止独立任务。
- [ ] 真实 Auth/RLS 多账号验证需合法测试账号；未完成不得宣称统一远控可用。

## Task 3: 后续

- [ ] APK共用同一平台；必要数据库更改仅增量迁移。
- [ ] Android原生登录/本机前台服务/同策略合同测试与实机验收。
- [ ] 重新打包EXE及APK、清洁交付和明确未验收事项。
