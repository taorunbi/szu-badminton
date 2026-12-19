# 深羽有约 v1.22.0（开发进度） / v1.21.1（正式发布基线）

Android 本机独立预约 + Windows 独立预约/手机远控。远控沿用原 Supabase，**普通用户无需部署服务器、配置 ngrok、Oracle、IP 或端口。**

- **深大羽毛球智能预约助手 · 好场不再错过**
- **代码仓库**：`https://github.com/taorunbi/szu-badminton`
- **最新进度与变更**：[v1.22.0 开发进度与变更说明](docs/v1220-progress.md)
- **项目交接手册（最新）**：[项目交接手册](docs/项目交接手册.md)
- **历史正式发布说明（v1.21.1）**：[安装、本机抢场、后台与支付说明](docs/v1211-delivery.md) ｜ [USB实机验收与未验证范围](docs/v1211-usb-acceptance.md)
- **各端入口**：[Windows 源码](szu_badminton/README.md) ｜ [Android Studio 项目](android/README.md) ｜ [平台迁移与离线数据库测试](cloud/README.md)

## v1.22.0 核心增量
- 双端历史订单全量核验上限放宽至 200 页；Android 已知订单支付核验支持找到目标单号即停翻；Windows 同步实校 `已预约 + 是否支付=0/1` 与可见分页栏修复。
- 12:30 集中放场黄金 10 秒双端统一为 250–300ms 随机抖动 + 双时段只读查场并行（下单严格串行）。
- Android 新增运行期「查询健康」监控与疑似冻结告警、主流国产机型电池设置分类引导，新装默认进入「手机本机抢场」，支持 WebView 崩溃自愈。
- 新增云端增量迁移 `004`（修复远控集中模式 `deadline` 计算并新增 `platform_acknowledge_review` 解除 `needs_review` 锁定，**待管理员上线**），并配套 GitHub Actions 三端 CI 与 Supabase 3 天定时保活工作流。

**后台边界：** 锁屏查询仍受厂商电池策略与系统强杀限制，建议新同学按设置内对应机型引导开启后台权限并观察「查询健康」计数。需要不受手机清理影响时，可使用 Windows 远控模式。
