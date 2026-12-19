# v1.18.0 连接与认证测试报告

测试日期：2026-10-12，北京时间。Windows / Python 3.12 / NiceGUI / 系统Edge。没有真实下单。

## 已验证

- 全量pytest **199 passed**；v1.17原170项基线保留，新增临时配对、ngrok门禁/版本/运行时、认证隐私与初始化竞态测试。
- 六位自动验证、粘贴、错误清空/聚焦、30秒失败冷却、网络未知响应保留；5分钟码与最多12小时临时会话。旧30天授权删除且不再恢复。
- 电脑仅由对应真实配对成功事件触发1秒返回。模拟延迟/陈旧回包时配对倒计时不倒拨，秒级显示继续更新。
- 真实本机私网接口HTTP、临时Cookie、NiceGUI WebSocket、刷新/断网重连/撤销、原后台模拟任务持续；公网设置输入框尺寸回归。
- 真实Playwright模拟CAS：元数据不返回输入值、像素遮罩、DOM插入后仍绑定原控件、离页重连和主机预填值回显遮盖；同一浏览器上下文产生合成HttpOnly学校Session，截止时间和已有订单不变。
- **真实本机HTTPS认证边界**：测试DNS映射到127.0.0.1、禁用系统代理；阻止popup首次请求、多跳重定向后越界、307/XHR越界。认证正常成功仍保留同一上下文。
- **本地TLS/WSS代理模型**：外层身份模拟、内层真实配对、Secure会话、静态资源/实时通信、断网重连、撤销；后台任务保持。不是实际ngrok或Google OAuth。
- 学校登录面板375/390/430及1440/1920视口、字段清空、人工拖动轨迹，无横向溢出。
- 真实mDNS本机网卡发布、独立Zeroconf发现、Windows名称解析；结束后注销。**不代表手机名称解析通过**。
- 原桌面/手机真实网页回归：PWA入口、触屏/鼠标场地排序、跨组/排除/恢复、配置保存、两端状态、刷新/关页任务保持、单/双时段、付款局部刷新、Toast及取消15秒弹窗。
- 原生Windows凭据测试仅在独立随机TARGET读写合成Token并删除；ACL测试仅在测试临时目录，未读取或替换用户真实Token。
- 安全审查四项重要发现修复：保留遮罩上下文、禁止未初始化浏览器交接、context拦截popup并由Chromium请求层逐跳限制、ngrok至少3.30。非ASCII私有密钥头也正确拒绝。

## 业务和性能边界

与不可变v1.17发布目录逐文件SHA256比较：booking仅browser.py增加已准备完成实例复用入口，其余booking文件及config/settings.py一致。查询节拍、排序、排除、单时段保底、额度、提交和支付算法未改。

200轮、32场地×两时段排序：均值1.963ms、p95 2.646ms、最大4.086ms。使用离线数据，详细历史口径见PERFORMANCE.md。排序毫秒耗时**不是学校真实放场端到端延迟**，没有宣称实抢≤1秒或保证成功。

## 截图

screenshots/connections：实际浏览器渲染的连接管理、配对、错误/冷却/过期、学校面板和本地HTTPS模型。学校面板内的认证图像是**合成色块，仅作布局验收**。
screenshots/desktop、screenshots/mobile：真实NiceGUI控制台，订单为离线合成。测试配对码随测试进程结束失效，二维码指向已停止测试服务，不是正式访问地址。

## 未经过真实环境验收

- 本人ngrok账户/Authtoken/域名、真实Google OAuth、云端Full Capture设置、免费剩余额度和公网隧道稳定性。**本机尚未配置ngrok，未开通公网**。
- 电脑Wi-Fi + 实体手机5G的HTTPS/WSS、锁屏和切网、iOS/Android自动键盘和临时会话行为。
- 本人学校登录、真实验证码/短信/企业微信、真实Session到期恢复；学校认证只读分析不等于本人登录完成。
- 手机.local、多播/校园网隔离、Windows防火墙的真实允许关系。
- 手机PWA主屏幕安装、连续4小时真实学校监测、真实放场/下单/付款/取消/服务端截止字段。
- 没有实现关闭网页后的后台推送；主机关闭/休眠时任务也不能继续。

按README完成本人账号配置后，**关闭手机Wi-Fi使用5G**进行最终验收，不要用同网/localhost测试替代。

## 复现

先安装requirements-test.txt（cryptography仅用于离线TLS测试）；HTTPS模型需要本机443空闲。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider
.\.venv\Scripts\python.exe -B tests/offline_pairing_v180_checks.py
.\.venv\Scripts\python.exe -B tests/offline_connection_checks.py
.\.venv\Scripts\python.exe -B tests/offline_connection_race_checks.py
.\.venv\Scripts\python.exe -B tests/offline_mdns_checks.py
.\.venv\Scripts\python.exe -B tests/offline_school_v180_checks.py
.\.venv\Scripts\python.exe -B tests/offline_school_ui_checks.py
.\.venv\Scripts\python.exe -B tests/offline_auth_scope_checks.py
.\.venv\Scripts\python.exe -B tests/offline_https_proxy_checks.py
```

其余原UI回归脚本见README。浏览器测试使用隔离目录和合成数据；不要和真实预约任务共用测试服务。
