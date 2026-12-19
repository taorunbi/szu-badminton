# 深羽有约 v1.22.0 开发进度与变更说明

**当前状态**：源码已升级至 `v1.22.0`（Android `versionCode 12200` / Windows `1.22.0.0`），尚未构建正式签名安装包与部署 `004` 线上迁移。历史正式发布基线仍为 `v1.21.1`（对应 Git 标签 `v1.21.1`）。

**代码仓库**：`https://github.com/taorunbi/szu-badminton`（`main` 分支）

---

## 本轮完成内容（Phase 0 + Phase 1 + Phase 2）

### 1. 工程基线与自动化（Phase 0）
- **统一版本同步工具**：新增 `scripts/sync_version.py`，统一检查与更新 `android/app/build.gradle.kts`、`branding/windows_version_info.txt` 与 `szu_badminton/ui/main.py` 中的版本号。
- **三端自动化 CI**：新增 `.github/workflows/ci.yml`，在 `push` / `PR` 自动运行版本号一致性校验、Windows Python `pytest`、Cloud PGlite 迁移回归、Android JVM 单元测试。
- **Supabase 免费版防休眠保活**：新增 `.github/workflows/supabase-keepalive.yml`，每 3 天自动使用公共 `platform_public.json` 执行只读健康探活（`GET /auth/v1/health` 与 `GET /rest/v1/`），降低 7 天无活动被暂停的风险，不访问任何用户隐私数据。
- **旧版直连代码策略**：旧版 HTTPS 直连 / `ngrok` 兼容代码暂保持不变，避免无谓回归风险。

### 2. 核心修复与双端一致性（前置审查 + Phase 1）
- **Windows 同步实校核验修复**：
  - `szu_badminton/booking/verifier.py` 支持 `预约状态="已预约"` 结合 `是否支付="0"/"1"` 识别未支付/已支付，空值或未知值保留待核验。
  - `_read_order_snapshot` / `_advance_order_page` 改为按 `getComputedStyle` 过滤可见 `.bh-pager-num` / `.bh-pager` 并校验唯一匹配范围后再翻页，避免误点实校隐藏分页克隆。
  - 修复 `SubmissionUncertainError` 恢复核验传参（改传全量 `TIME_SLOTS`）、终态 `result["ok"]` 排除错误标记、冷却默认值改为 `-inf`、集中模式等待窗口前 2 分钟自动登录态预检。
- **历史订单翻页提速与放宽上限（双端）**：
  - 双端全量订单核验页数上限由 **60 页放宽至 200 页**（`config/selectors.json`、`verifier.py`、`NativeSchoolGateway.kt`）。
  - Android 新增 `NativeGateway.findOrders()` 与 `LocalBookingEngine.refreshKnownOrders()`：当不存在未知在途提交时，支付状态轮询与手动核验在找到全部已知单号后立即停止翻页，避免每 5 秒重翻全部历史页。
- **12:30 集中放场节奏对齐与防限流（双端）**：
  - 双端统一黄金 10 秒窗口（`12:29:55–12:30:05`）为 **250–300 ms 随机抖动**，防止 50 人整点同步请求触发学校限流。
  - 双端支持 **双时段只读查场并行**（Windows 通过单次 `page.evaluate` 内 `Promise.all`，Android 通过 OkHttp 协程并发），下单提交仍严格串行防重。
- **Android 本机引擎逻辑修复与后台健康度可视化**：
  - 修复首时段成功、次时段竞争失败后，已抢到时段误触发同轮换场候选冷却跳过的问题。
  - 修复剩余额度不足且关闭「单时段保底」时未预检拦停的问题。
  - 登录页与订单页 `WebView` 改为触发 `onRenderProcessGone` 后可自动重建；`ExecutionInterlock` 持久化记录 `local_unresolved` 标志。
  - 新增本机运行期「查询健康」展示（累计查询次数、最近响应耗时与距今秒数；监测期超过 15 秒无新响应提示疑似被系统冻结），前台通知同步节流展示累计查询次数。
  - 扩展多品牌电池设置引导，覆盖 vivo/iQOO、小米/红米、华为/荣耀、OPPO/一加/真我、三星。

### 3. 开箱体验与云端运维闭环（Phase 2）
- **新装 APK 默认模式调整**：未保存过偏好的新装用户默认进入「手机本机抢场」，已配置过偏好的老用户保持不变。
- **动态版本号展示**：Android 关于页与旧直连页改为从 `PackageManager` 动态读取版本号。
- **新增增量迁移 `004`（待管理员上线）**：`cloud/supabase/migrations/202611110004_release_deadline_and_review.sql`
  - 修复远控集中抢场（`release`）提前启动时 `deadline` 未锚定预计放场时间 `12:30` 导致提前终止的问题。
  - 新增 `platform_acknowledge_review(p_task uuid)` RPC，在人工核对学校订单后解除 `needs_review` 同日互斥锁；Android 远控页与 Windows `/platform` 页均已接入带二次确认的解除按钮。

---

## 当前验证状态与待办

- **已通过**：
  - 本地 Python 3.13 离线回归 19 个核心模块 **217 项全部通过**，`scripts/sync_version.py --check` 通过。
  - 推送至 GitHub 后将由 `.github/workflows/ci.yml` 自动运行全量 Python `pytest`、Cloud PGlite（含 004 迁移）与 Android JVM 单元测试。
- **待上线与实机验证**：
  1. 管理员确认备份后，在 Supabase 项目 `vbogvsztwtiddewsfplo` 执行增量迁移 `202611110004_release_deadline_and_review.sql`（不重放 001–003）。
  2. 在 GitHub Actions 手动触发一次 `Supabase Keepalive` 验证探活返回 200。
  3. 实机验证 Android 多品牌锁屏查询健康计数、真实 12:30 放场延迟，并按原签名构建发布 `v1.22.0` APK 与 Windows EXE。
