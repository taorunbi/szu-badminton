# 深羽有约 Android APK v1.21.1

Kotlin + Jetpack Compose，Android 8/API26 及以上。默认通过统一 Supabase 平台控制本人 Windows，不要求用户配置域名、ngrok、IP 或端口。所有用户共用原平台，各自账号、设备和任务由服务端权限隔离。

完整步骤统一见 [使用说明](../docs/v1211-delivery.md)，实际验证范围见 [本次报告](../docs/v1211-usb-acceptance.md)。

## 当前功能

- 远控 Windows：平台账号、六位配对、可选3天信任、场地偏好/排除、远程启动/停止、任务及订单同步。手机退出或断网不会发送停止指令。
- 未勾选信任：会话只在进程中保留；杀掉 App 后需要重新登录配对。勾选后使用 Android Keystore 加密保存，最长72小时，不因重连续期。临时网络故障保留加密授权，明确过期或撤销后清除。
- 退出先清本机凭据，再尝试服务端撤销；离线时明确显示“本机已退出，服务端撤销未确认”，可到电脑撤销原手机授权。
- 只有前台远控模式运行一个串行同步循环。空闲/网络故障退避，完整订单快照仅变化时读取；每秒倒计时在本地计算，不产生每秒 HTTP 请求。
- 手机本机抢场：正常WebView登录、同App Session、固定学校接口提交、完整分页/预约人角色核验、支付同步和dataSync前台服务。不依赖电脑或平台在线；本轮已在vivo经用户授权创建B6真实订单并核验用户自行支付结果；长时及其他机型后台仍未验收。
- 用户确认后才启动前台服务/常驻通知；后台/Activity重建不取消。系统强杀不自动复活，冷启动标明中断；未知提交保留加密意图，不自动重放。
- 原 HTTPS 直连在“兼容旧版”中保留，非普通用户前置步骤。学校密码/Cookie 不上传平台；学校验证码必须人工完成。

## 构建与测试

用 Android Studio 打开此目录，安装 Android SDK36，使用兼容 JDK。当前 Gradle8.14.3 / AGP8.13.0 / Kotlin2.2.20，目标API36。推荐放在英文路径，如 `C:\szu-android\android`，避免本机 JDK24 在中文路径下的测试 worker 类加载问题。

```powershell
.\gradlew.bat testDebugUnitTest
.\gradlew.bat assembleDebug assembleDebugAndroidTest
# 仅在隔离模拟器或本人授权测试设备上运行：
.\gradlew.bat connectedDebugAndroidTest
.\gradlew.bat assembleRelease
```

生产 Release 默认未签名，需要自行配置私钥签名；交付 APK 使用原私钥签署，可覆盖 v1.20.1/v1.21.0。不要先卸载。SDK、缓存、签名密钥、密码和 `local.properties` 不在源码包中。

`CloudRecoveryTest` 注入内存 HTTP 和存储，在真实 ART/Compose 上检查断网保留、重连、撤销及离线退出；不连接真实 Supabase 或学校。其他 UI 测试同样使用模拟订单，不代表真实预约。

`NativeServiceTest`在真实ART运行前台服务、锁屏、后台、停止、服务超时和加密冷恢复；`NativeWebViewTest`用真正WebView和CookieManager测试异步JQX翻页/固定HTTP协议，全部请求拦截为fixture。

普通页面通知5秒关闭；重要订单状态持久展示。本机前台服务有系统常驻通知与有界支付提醒，不能称为远程云推送。停止本机后台核验后不会继续获知学校状态，页面保留上次状态。Android15+ dataSync系统时限与OEM限制见使用说明。

实机后台边界：vivo默认电池策略会冻结锁屏查询，允许后台高耗电后短时通过；最近任务清理触发强停时不能续跑。请看当前使用说明，不把模拟器服务存活等同于OEM查询正常。

`UsbSchoolReadOnlyTest` 默认跳过，需显式授权参数，仅本轮固定日期只读诊断。**不要在真实手机运行 NativeWebViewTest**，该隔离fixture会清Cookie，必须在专用模拟器执行。
