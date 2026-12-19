# 深羽有约 v1.21.1

Android 本机独立预约 + Windows 独立预约/手机远控。远控沿用原 Supabase，**普通用户无需部署服务器、配置 ngrok、Oracle、IP 或端口。**

- **深大羽毛球智能预约助手 · 好场不再错过**
- [安装、本机抢场、后台与支付说明](docs/v1211-delivery.md)
- [本次USB实机验收与未验证范围](docs/v1211-usb-acceptance.md)
- Windows 源码与运行：[szu_badminton](szu_badminton/README.md)
- Android Studio 项目：[android](android/README.md)
- 平台权限及离线数据库测试：[cloud](cloud/README.md)

Android 本机使用用户主动启动的前台服务，不依赖 Windows/Supabase。本轮在 vivo Y200GT 真实创建了用户授权的 B6 订单，并在用户自行支付后核验为已支付；修复隐藏分页控件和真实支付字段解析。系统强停后任务不能继续，重开需手动恢复与核验。

Windows EXE更新品牌图标、标题与说明，预约算法保持不变。APK沿用原包名和签名，可覆盖升级；六位配对、3天信任、Supabase原项目及001/002/003保持不变，没有重新部署。

**后台边界：** 此vivo默认电池策略曾冻结锁屏查询，用户允许后台高耗电后短时锁屏查询通过；划掉最近任务触发系统强停时仍会终止。其他机型及数小时后台未验证，不承诺全机型无条件保活。
