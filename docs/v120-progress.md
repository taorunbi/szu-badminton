# 当前进度（2026-11-12；本轮交付范围）

本轮以用户最新缩小范围为准：Windows EXE、统一APK远控、Android本机登录/识别/模拟；前台服务/系统强杀恢复暂缓。最新证据在 `v120-test-report.md`，使用说明在 `v120-delivery.md`。下文早期记录按时间保留，不代表最新未完成清单。

本文件承接进行中的任务，不表示全版完成。最终架构按 v120-revised-scope.md，Oracle/云Playwright暂停，不能继续要求用户注册Oracle。

## 已有且保留

- 预约人/同行人额度修复及真实JQX字段/分页核验，独立复核通过。不得重复开发或回滚。
- Supabase Free原项目 vbogvsztwtiddewsfplo，已授权应用202611110001迁移，4表RLS/匿名拒绝/直接写限制、13函数权限目录核验通过。不重新创建或重放迁移。
- 原Windows NiceGUI/Playwright和v1.19 Android远控源码、配对6位/可选3天、排除、排序、双时段、支付逻辑均保留。

## 本轮新增

- Windows app.py冻结入口、独立用户数据目录、子命令分流、主机管理员退出确认、目录式windows.spec与requirements-build；源码路径兼容。EXE用户数据默认LOCALAPPDATA/SZU-Badminton。打包白名单不含个人data/.env。
- 本轮独立代码复核已处理：离线诊断原先会访问学校入口，改为无storage_state的空白上下文；退出按钮改用access_context管理员权限，不能只凭loopback peer授权代理用户。
- Windows路径5个测试通过。Python全量独立复验331 passed in3.33s（含新增云通信66个MockTransport用例）。数据库本地PGlite集成通过；没有再次更改云端。
- utils/platform_client.py传输与正常邮箱注册已实现，已接可选Windows绑定服务/本机管理员入口，APK尚未接入。httpx直接依赖已声明。未真实登录平台普通账号，未宣称端到端远控可用。

## Windows EXE阶段性验证结果

- PyInstaller6.22.3首个目录包位于 outputs/v120_windows_stage1/SZU-Badminton。构建成功，完全离线浏览器资源诊断通过（7.72s含Edge5.47s），但主控制台启动失败，**不能交付或标为可用**。
- 真实错误在SSLContext初始化：FileNotFoundError。构建源Python3.12.14来自Codex runtime，原解释器SSL正常，冻结EXE失败。未关闭SSL验证或Defender。
- 已用PSF签名的官方Python3.14.10重建，未改PATH/关联，未替换用户Python。新包在 outputs/v120_windows_official/SZU-Badminton；旧失败包仅保留诊断证据，不交付。
- 新EXE --diagnose 实际退出0：资源、SSL、离线Edge均通过；冷启动浏览器约20.66秒。实际HTTP页面约3.71秒就绪。两项耗时口径不同，不混称抢场速度。
- 实际CUA页面交互：填写测试姓名，B6移入禁止区，刷新后姓名及禁止1/最高7保留；点击确认退出后页面明确显示连接中断，测试PID28944已退出。使用独立work/official-exe-ui-profile，不含学校Session，不点击开始抢场。
- 传输库隐私复核已通过，主代理独立跑全量388 passed in3.71s，有pytest缓存写入警告；改为工作区basetemp和禁缓存继续后续测试，不把警告描述成无warning。
- 出站agent复用原TaskService/BookingEngine，独立租约watchdog、过期reconcile、未知claim读回/有限重试、明确拒绝不接管、撤销识别、启动失败状态及无页面排除同步已实现。支付/取消订单在任务停止后独立上传。接入app/UI后仍默认未绑定，不影响独立本机任务。
- 新增202611110002_order_snapshot.sql已在用户明确批准后，经官方SQL编辑器实际应用成功。文件SHA256=8B1EB9FD4F109CC4F150B64F601BDD09A7BF1F7915C888F0DB633DB627258464；读取时规范化长度1483/FNV1e7c201f一致，只填入独立空白查询。001没有重放，SHA256仍为BE46319836FF9BE2248C7097B8C897BD24C47DC29DA55FB8E02A3D1701CDC90D。
- 002部署后实际只读目录核验：新函数anon执行false/authenticated执行true/search_path空；四表RLS=true，anon读取false，authenticated直接增改删false。离线PGlite验证身份/会话/跨用户/停止后同步且不续期。实际目录审计不等于真实第二账号隔离或订单更新验收。
- 2026-11-12全量Python **420 passed in5.00s**（-p no:cacheprovider，工作区basetemp）；cloud npm test一项真实Postgres WASM集成通过，含新增终态订单同步场景。不是多连接/真实Supabase Auth验收。
- 用户在本机工具保存现有项目公共publishable key（不输出值、不含私密密钥）。真实只读验证：Auth settings200，email enabled/signup allowed、邮箱需验证；匿名platform_tasks请求401。没有新建/重部署项目，没有写云数据库。
- 2026-11-12：按用户授权配置现有项目 QQ SMTP。浏览器慢调用曾只填部分字段，未将超时当成功；逐项填写并保存后刷新验证 SMTP=true、smtp.qq.com、465、发件人/用户名已配置、保存按钮禁用。未关闭邮箱验证，未修改其他限流；SMTP凭据不保存到项目/普通日志或交付包。
- 用户实际完成平台注册、收到验证邮件、人工邮箱确认并登录绑定。CUA核验本机页面显示“已连接，等待远程任务”、绑定账号、登录/注册按钮已禁用。支持真实Auth/加入平台/注册设备/出站心跳的本人链路；不代表APK、多用户真实隔离或5G远控已验收。没有创建学校预约。
- 当前开发控制台：work/platform-ui-profile-20261112，18811。为加载新注册代码，已核对旧实例未启动/无订单，按确切PID与路径重启；启动PID18272（实际监听可能是其子进程，后续操作必须重新核对）。平台登录仅存在此进程内存，不将登录令牌持久化到测试文件。
- 最新候选EXE outputs/v120_windows_candidate 构建成功152.7s。--diagnose实际退出0，资源/SSL/离线Edge=true，浏览器5744.7ms。其实际控制台、不同分辨率截图及正常退出检查正在进行；不把资源诊断冒充完整使用验收。
- `work/check_candidate_exe_ui.py` 已对该实际EXE通过：姓名/禁止场地刷新恢复、启动按钮首屏、可选平台入口、Toast自动关闭、正常退出后端口关闭、无未捕获页面JS错误。截图覆盖1440×900和1920×1080。最初截图捕获了淡入中间帧，已增加等待opacity=1及两次绘制再截图；未因此改动UI或引擎。测试实例18820已正常退出；本人绑定的开发实例18811继续保留。

## 2026-11-12 后续落地

- 003配对增量已批准、应用并审计，001/002哈希保持原样；共享项目未重建。私有配对表、12h/3d授权、撤销后设备范围权限通过16项离线DB测试。
- Kotlin平台传输、共享界面适配、设备配对/远程启停/配置和订单状态投影接入，保留原HTTPS直连兼容入口。3天信任经过vivo实机杀后台重开验证；本人5G配对成功、电脑自动返回已核验。用户确认5G远程启动/重开恢复/停止均正常；主代理核验电脑实际停止。执行器纯模拟且不访问学校。
- 本机受限学校WebView、正常原生登录、共享Session、只读场地查询与模拟方案实现；排序266场景/1054候选对齐Python。没有真实提交入口；本人完整订单分页未实机核验时不推断额度。前台服务等按本轮要求暂缓。
- 432项Python最终全量回归后，仅针对新增门控补8项定向测试；Android全模块JVM34项、后续受影响协议/状态定向测试及7项模拟器UI测试通过。实际错误及必要重建均记录，不虚称一次构建全部通过。
- 最终EXE/APK位于outputs/v120_release。本人vivo的正常学校原生登录及只读方案检查经用户实机反馈完成；18825纯模拟主机已解除绑定并关闭。不将其他无Python电脑、50人容量、真实学校下单或支付变化标为完成。按最新要求本轮到此收尾，不扩展前台服务或后台强杀恢复。
