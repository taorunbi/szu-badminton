<div align="center">

<img src="branding/mark-1024.png" alt="深羽有约 Logo" width="88" height="88" />

# 深羽有约 · SZU Badminton

**深圳大学羽毛球智能预约助手 · 好场不再错过**

[![Offline Regression CI](https://github.com/taorunbi/szu-badminton/actions/workflows/ci.yml/badge.svg)](https://github.com/taorunbi/szu-badminton/actions/workflows/ci.yml)
![Release Baseline](https://img.shields.io/badge/release-v1.21.1-0ea5e9)
![Dev Branch](https://img.shields.io/badge/main-v1.22.0--dev-6366f1)
![Python](https://img.shields.io/badge/Python-3.11%2B-3776ab)
![Android](https://img.shields.io/badge/Android-API%2026%2B%20%7C%20Kotlin%202.2-3ddc84)
![Supabase](https://img.shields.io/badge/Control%20Plane-Supabase%20RLS-3ecf8e)

*Windows 独立执行 · Android 本机独立预约 · 跨网络远控与状态同步*

</div>

---

## 项目概览

**深羽有约**是面向深圳大学体育场馆羽毛球预约场景的跨端预约助手，涵盖 **Windows 桌面端（Python + Playwright + NiceGUI）**、**Android 移动端（Kotlin + Jetpack Compose）** 及 **共享控制面（Supabase PostgreSQL RLS / RPC）**。

普通用户**无需自建服务器、配置 ngrok、开放公网端口或另建数据库**；Windows 与 Android 本机均可脱离云端独立运行，仅在手机跨网络远控电脑时复用共享控制面。

### 三种运行模式

| 运行模式 | 实际执行端 | 核心技术栈 | 必须在线的服务 | 手机离线 / 退出后 |
| :--- | :--- | :--- | :--- | :--- |
| **Android 本机** | 手机本机 | WebView + OkHttp + Foreground Service | 手机可访问学校系统 | 切后台可继续（受厂商电池策略约束）；划掉强停后中断 |
| **Windows 独立** | 个人电脑 | Python + Playwright + NiceGUI | 电脑可访问学校系统 | 与手机无关，保持电脑联网不休眠即可 |
| **APK 远控 Windows** | 已绑定的个人电脑 | Android REST 同步 + Supabase + Windows Agent | Supabase 控制面 + 电脑访问学校 | 手机离线不发停止指令，电脑继续执行 |

---

## 核心特性

- **双模式高精度引擎**
  - 支持 **12:30 集中放场**（明日场地）与 **持续捡漏**（今日/明日，15–240 分钟），支持单时段或双不重复时段。
  - 12:30 黄金 10 秒窗口（`12:29:55–12:30:05`）双端统一采用 **250–300 ms 随机抖动**，兼顾响应速度与防并发限流；双时段只读查场并行，下单提交严格串行防重。
  - 32 块场地支持 **最高 / 普通 / 最低 / 禁止** 四级拖拽排序；优先双时段同场，可按需开关换场与单时段保底，禁止名单在候选生成、回退与最终提交前全链路生效。
- **严谨的订单核验与故障安全**
  - 精确区分**预约人**与**同行人**字段，仅本人作为预约人的有效唯一订单计入每日两场额度。
  - 双端支持最高 **200 页**历史订单全量核验，识别 `已预约 + 是否支付=0/1` 终态与预计 45 分钟支付倒计时；Android 已知单号支付核验命中即停翻，大幅降低刷新耗时。
  - Android 提交前落盘加密意图；网络超时、响应不明或缺回执时自动暂停新提交并转入待核验（`needs_review`），绝不盲目重发、自动支付或误取消已有订单。
- **最小权限与隐私隔离**
  - 学校账号密码与 Cookie **仅保留在执行端本地**，两端互不传递，绝不上传 Supabase。
  - 远控依赖 PostgreSQL **行级安全（RLS）** 与受限 RPC，采用 **六位配对码**（5 分钟有效、5 次错误冷却 30 秒）与临时（12h）/ 信任（72h，Android Keystore 加密）会话授权，跨账号完全隔离。
- **工程化与可观测性**
  - Android 提供运行期 **查询健康度** 监控（累计查询次数、最近耗时、超过 15 秒无响应触发疑似冻结告警）、WebView 渲染崩溃自愈及主流国产机型电池设置引导。
  - 配套三端离线回归 CI、版本号一致性校验脚本及 Supabase 定时只读保活工作流。

---

## 系统架构

```mermaid
flowchart LR
    subgraph Mobile["Android 客户端 (Kotlin / Compose)"]
        A_LOCAL["本机预约引擎\nWebView + OkHttp + 前台服务"]
        A_REMOTE["远控控制台\n自适应 REST 同步 + Keystore"]
    end

    subgraph Cloud["Supabase 共享控制面 (RLS / RPC)"]
        SB["Auth · 设备绑定 · 六位配对\n命令队列 · 受限状态快照"]
    end

    subgraph Desktop["Windows 执行端 (Python / Playwright / NiceGUI)"]
        W_AGENT["Platform Agent\n心跳 · 领单 · 脱敏快照"]
        W_ENGINE["预约与核验引擎\n并发查场 · 串行下单 · 独立支付核验"]
    end

    SCHOOL[("深圳大学体育场馆预约系统\nehall.szu.edu.cn")]

    A_LOCAL -- "直连（本机 Cookie，不经云端）" --> SCHOOL
    W_ENGINE -- "直连（本机 Cookie，不经云端）" --> SCHOOL
    A_REMOTE <-- "HTTPS / JWT + 设备授权" --> SB
    SB <-- "出站轮询 / 脱敏快照" --> W_AGENT
    W_AGENT <--> W_ENGINE
```

> **安全边界**：控制面仅负责账号认证、设备授权、控制指令与受限订单摘要；学校凭据、完整页面与高权限密钥（`service_role`）严禁进入客户端或快照。

---

## 仓库结构

```text
.
├── szu_badminton/          # Windows 桌面端与预约核心（Python / Playwright / NiceGUI / PyInstaller）
├── android/                # Android 应用源码（Kotlin / Jetpack Compose / Gradle Wrapper）
├── cloud/                  # Supabase SQL 迁移（001–004）与 PGlite 离线 RLS/RPC 回归测试
├── branding/               # 品牌矢量图标、PNG/ICO 生成脚本与 Windows 版本元数据
├── scripts/                # 工程维护脚本（sync_version.py 三端版本号一致性同步/校验）
├── docs/                   # 交接手册、v1.22.0 开发进度、v1.21.1 实机验收报告与维护工具参考
└── .github/workflows/      # 三端离线回归 CI（ci.yml）与 Supabase 3 天保活（supabase-keepalive.yml）
```

---

## 快速开始与本地验证

以下均在 PowerShell 下从仓库根目录执行。首次还原依赖需联网；所有离线测试均不向学校系统或线上 Supabase 发起真实请求。

### 1. Windows / Python

环境要求：Python 3.11+（CI 使用 Python 3.13），优先复用系统已安装的 Edge / Chrome。

```powershell
Set-Location szu_badminton
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt -r requirements-test.txt
.\.venv\Scripts\python.exe -m pytest -q      # 运行离线单元测试
.\.venv\Scripts\python.exe app.py            # 启动本地控制台
```

<details>
<summary>打包 Windows 独立目录版 EXE（PyInstaller）与隔离启动检查</summary>

```powershell
# 从仓库根目录构建（构建前请关闭正在运行的测试 EXE）
.\szu_badminton\.venv\Scripts\python.exe -m PyInstaller --distpath dist --workpath build szu_badminton\windows.spec

# 使用临时隔离目录启动空白首页验证（不污染个人数据）
$env:SZU_STATE_ROOT = Join-Path $env:TEMP ([guid]::NewGuid().ToString())
$env:SZU_UI_PORT = '19121'
$env:SZU_NO_BROWSER = '1'
.\dist\SZU-Badminton\SZU-Badminton.exe
```

分发时须保留整个 `dist/SZU-Badminton/` 目录（含 `_internal`），勿仅复制单个 `.exe`。

</details>

### 2. Android / Kotlin

环境要求：JDK 17、Android SDK 36（Build Tools 36.0.0）、Gradle 8.14.3 / AGP 8.13.0 / Kotlin 2.2.20。

> **路径提示**：Windows 下若因中文路径导致 Gradle Worker 类加载异常，请将仓库克隆或复制至英文短路径（如 `C:\dev\szu-badminton`）再构建。

```powershell
Set-Location android
.\gradlew.bat testDebugUnitTest              # 运行 JVM 单元测试
.\gradlew.bat assembleDebug                  # 构建 Debug APK
.\gradlew.bat assembleRelease                # 构建未签名 Release APK
```

> **仪器测试注意**：`connectedDebugAndroidTest` 仅可在**无个人数据的专用模拟器**上运行；切勿在日常实机上整套运行（`NativeWebViewTest` 会清理 WebView Cookie）。正式发布包须使用原发布私钥签名以保持覆盖升级兼容性。

### 3. Cloud / Supabase 离线数据库测试

环境要求：Node.js 22+（支持 `node --test`），使用 `@electric-sql/pglite` 在本地 PostgreSQL WASM 中验证全部迁移、RLS 与 RPC。

```powershell
Set-Location cloud
npm ci --ignore-scripts
npm test
```

> **运维红线**：切勿对已部署的线上 Supabase 项目重放 `001–003` 迁移或清空数据；仅在管理员确认备份后按需应用增量迁移（如 `004`）。

### 4. 三端版本号一致性校验

```powershell
python scripts/sync_version.py --check
```

---

## 版本状态与自动化

| 分支 / 标签 | 版本号 | 状态说明 |
| :--- | :--- | :--- |
| Tag `v1.21.1` | `1.21.1`（Android `12101`） | **已验收正式发布基线**。完成实机（vivo Y200GT）真实下单与支付核验、Windows EXE 视觉验收及三端全量回归。 |
| Branch `main` | `1.22.0`（Android `12200`） | **当前开发主线**。合入 200 页上限与已知单号快检、双时段并行查场、黄金窗口随机抖动、Android 查询健康监控与多机型电池引导、新装默认本机模式、三端 CI / 保活工作流及云端迁移 `004`（待管理员上线）。详见 [v1.22.0 开发进度](docs/v1220-progress.md)。 |

**GitHub Actions 工作流**：
- [`ci.yml`](.github/workflows/ci.yml)：在 `push` / `pull_request` 自动并行执行版本号校验、Windows Python `pytest`、Cloud PGlite 迁移回归与 Android JVM 单测。
- [`supabase-keepalive.yml`](.github/workflows/supabase-keepalive.yml)：每 3 天自动使用公共配置对 Supabase 执行只读健康探活（`/auth/v1/health` 与 `/rest/v1/`），防止免费版因 7 天无活动被暂停，不接触任何用户数据。

---

## 使用边界与安全声明

- **人工确认与合规**：学校登录验证码、滑块与二次认证均由本人手动完成，不绕过安全机制；抢场成功后请前往 **企业微信 / 深大内部网办事大厅 → 体育场馆预约 → 我的预约** 自行完成支付，程序不会自动付款或取消订单。
- **Android 后台边界**：锁屏持续查询受手机厂商电池策略与 Android 15 `dataSync` 前台服务时限约束，请按应用内「设置 → 后台运行帮助」放行后台高耗电并留意「查询健康」计数；划掉最近任务触发系统强停后需重开手动恢复。需要完全脱离手机进程限制时，请使用 **Windows 远控模式**。
- **敏感资产管理**：`*.p12` / `*.jks` / `*.keystore` 签名私钥、`.env`、`data/storage_state.json`、`local.properties` 及运行日志已纳入 `.gitignore`，严禁提交至版本库或随安装包分发。

---

## 文档导航

| 文档 | 说明 |
| :--- | :--- |
| [v1.22.0 开发进度与变更说明](docs/v1220-progress.md) | 当前主线增量特性、修复清单与上线待办 |
| [项目交接手册](docs/项目交接手册.md) | 架构地图、业务规则、签名移交、Supabase 运维与故障速查 |
| [v1.21.1 使用与安装说明](docs/v1211-delivery.md) | 终端用户安装升级、本机抢场、支付核验与远控指南 |
| [v1.21.1 USB 实机验收报告](docs/v1211-usb-acceptance.md) | 实机测试证据、异常场景覆盖与未验证边界 |
| [Windows 端说明](szu_badminton/README.md) · [Android 端说明](android/README.md) · [控制面说明](cloud/README.md) | 各子模块独立说明与测试细节 |
| [维护参考工具说明](docs/maintenance-tools/说明.txt) | 历史打包/签名参考脚本与原构建环境依赖快照（只读参考） |
