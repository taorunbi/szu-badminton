# v1.21 Android Native Booking Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans inline; one fresh whole-change review at end.

**Goal:** Android使用原生学校Session独立提交、核验和前台监测，不依赖Windows/Supabase。
**Architecture:** 复用排序/界面，新增纯Kotlin执行器与严格学校协议解析，Android网关连接CookieManager/OkHttp及订单WebView；前台服务持有Runtime，UI只观察。
**Tech Stack:** Kotlin/Compose/Coroutines/OkHttp/WebView/Android dataSync Service，原SDK36。
**Spec:** docs/v121-design.md；本轮用户完整v1.21需求。

## Global Constraints
- 不真实提交、支付、取消；不重部署001/002/003；不改Windows预约算法或原签名。
- 使用已观察协议及真实DOM；未知身份/分页/提交结果不猜测、不自动重放。
- Activity断开不停止；强杀不宣称运行；正常用户启动FGS并有停止/超时清理。

## Review Focus
- 已接受提交在断网/停止/进程死后响应丢失：持久意图先行，暂停所有新提交直到正向核验。
- JQX页码先变行未变/记录数变化：完整性失败暂停额度判断。
- 第一时段成功第二失败：保留第一个，仅补第二，不被fallback开关误终止。
- 学校登录账号切换、同行记录、取消规则未知：不得当作本人有效预约或可用额度。
- 前台服务启动失败/超时、手机网络切换、Activity重建：真实状态和有界资源清理。

### Task 1: 已核验协议与订单解析
Files: NativeSchoolProtocol.kt/LocalSchoolProtocol.kt, NativeProtocolTest.kt
- [x] RED：提交code/DHID/HTML/认证/未知、JQX全分页/角色/去重/日期测试。
- [x] 实现固定提交payload与保守回执分类，页面行解析及身份/分页完整性。
- [x] 定向JVM GREEN，记录证据。

### Task 2: 纯执行器与日志/持久意图
Files: LocalBookingEngine.kt, LocalEngineTest.kt
Interfaces: NativeGateway.identity/availability/orders/submit；NativeTask/NativeOrder/PendingSubmission；clock和持久写回可注入。
- [x] RED：单/双/部分/失败换候选/排除/额度/未知/断网/停止/登录恢复/截止。
- [x] 复用BookingRanking，单请求、有限提交、10秒候选冷却，未完成时段补齐。
- [x] GREEN，未知结果与订单核验不得显示虚假成功。

### Task 3: Android网关与前台服务
Files: NativeSchoolGateway.kt, LocalBookingService.kt, LocalModel.kt, LocalRuntime.kt, AndroidManifest.xml
- [x] WebView同App会话固定学校HTTPS请求；独立订单页串行完整分页与正常登录恢复。
- [x] dataSync通知/权限/有界唤醒锁/onTimeout/START_NOT_STICKY；停止与支付独立。
- [x] 加密状态存取，冷启动中断提示；ART注入网关测后台/Activity重建/锁屏/停止。

### Task 4: UI/模式互斥
Files: UnifiedApp.kt, MainActivity.kt, CloudModel.kt, ExecutionInterlock.kt, UnifiedConsoleTest.kt
- [x] 正式本机标签、方案预览/支付/日志；不再“仅模拟”，未知/待核验准确。
- [x] 同设备远控/本机启动互斥；保留远控所有功能，通知5秒且重要状态持久。
- [x] 验证本机断开Supabase仍可执行，真实学校提交路径不进入测试。

### Task 5: 回归/评审/交付
- [x] 一次必要回归，独立整体验证，修正重要问题后只重跑受影响模块。
- [x] 签署1.21.0 APK并验证与1.20.1同证书，保留旧EXE；干净源码/说明/报告/截图。
- [x] 报告模拟与实机边界，清理测试服务；不扩展强杀保活。

Ruling: 用户已明确指定技术/范围和实施顺序，直接按规格增量执行，不再额外要求设计确认。现无Git仓库，以已交付ZIP和SHA保留基线；不创建假提交。


Verified: final JVM80; ART18 plus final service6 (mock network), Python435, DB17. APK same signer12100; Windows/migrations/ranking unchanged. No real school writes, no vivo/long-duration test. See docs/v121-test-report.md.
