# Windows独立EXE（阶段性构建）

使用原有NiceGUI和Playwright引擎，不连接Supabase也可在电脑正常登录学校并执行预约。此阶段不表示统一平台/APK手机本机模式完成。

构建：安装 `szu_badminton/requirements-build.txt` 后，在该目录运行：

```powershell
python -m PyInstaller windows.spec --distpath ../outputs/v120_windows_official --workpath ../work/windows-official-build
```

目录式发行包需整体解压，双击 `SZU-Badminton.exe`，不要单独移动EXE或删除 `_internal`。自动打开本机浏览器控制台；关闭网页不会停止任务，页面底部“退出Windows主机”才会停止程序。首次学校登录在主机正常浏览器完成验证码，不自动下单或支付。

EXE个人数据默认保存在 `%LOCALAPPDATA%/SZU-Badminton/data`，日志在相邻logs目录；配置、Cookie不放入发行包。源码运行继续使用原项目data/logs，保留旧设置；EXE不会擅自复制源码的学校Cookie。迁移偏好可复制自己的user_preferences.json，Session需正常登录。

优先使用已安装Edge/Chrome，不要求另装Chrome。只包含Playwright驱动，不捆绑整套浏览器缓存。Supabase连接和公网隧道尚未配置时，本机页面照常启动。已有ngrok/LAN兼容功能保留，不作为独立运行前置。

目录包比单文件包省去逐次解压。未购买代码签名证书，不能承诺Windows不会提示未知发布者；不要关闭Defender。若有拦截，保留具体提示，由实际错误定位；不能通过改名或关闭保护宣称已解决。

当前验证：官方Python3.14.10环境构建成功；EXE资源/SSL/离线Edge诊断通过，真实页面约3.71秒启动，实际修改偏好/禁止场地并刷新恢复、确认退出通过。388项Python测试独立通过（一次pytest缓存目录警告）。此阶段EXE不包含后续仍在开发的统一平台绑定；完整v1.20尚未交付。旧outputs/v120_windows_stage1包存在冻结SSL错误，不能使用。

2026-11-12追加：`outputs/v120_windows_candidate/SZU-Badminton` 已包含可选平台绑定入口和公共发布配置。构建152.7秒；完全隔离的 --diagnose 退出0，资源/SSL/Edge通过，浏览器5744.7ms。`work/check_candidate_exe_ui.py` 对实际EXE进行姓名与禁止场地刷新恢复、平台入口、Toast 5秒关闭和确认退出检查，全部通过。两种桌面截图位于 `outputs/v120_windows_checks`，已补充等待动画最终绘制的检查。本机平台注册/邮件确认/绑定在隔离源码实例18811人工完成，不将此与EXE的实际学校登录或APK远控验收混为一谈。

尚未验收另一台无Python电脑、学校正常登录、长时间运行和手机跨网络控制；未签名，不保证SmartScreen无提示。没有使用真实下单验证。
