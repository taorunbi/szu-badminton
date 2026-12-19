# 深羽有约 Windows v1.21.1

Windows 独立执行既有 Playwright 预约引擎，NiceGUI 保留桌面/移动控制台。可选绑定统一 Supabase 平台，由 APK 跨网络控制本人电脑。**普通用户无需配置 ngrok、Oracle、域名、IP 或另建 Supabase。**

本轮Windows更新品牌、Logo、标题和SVG资源类型，预约算法不变。Android已实机完成授权预约与支付核验。统一文档：[安装和使用](../docs/v1211-delivery.md)、[本次验收报告](../docs/v1211-usb-acceptance.md)。

## Windows EXE

完整解压 Windows ZIP，双击 `SZU-Badminton.exe`，保留整个 `_internal`。平台绑定为可选操作；不依赖 Supabase 在线也可电脑独立预约。已有个人配置在 `%LOCALAPPDATA%/SZU-Badminton`，不包含在交付包中。保持电脑运行且不休眠；不要仅复制单个 EXE。

## Python / PyCharm

源码版需 Python 3.11 以上及 requirements 依赖。优先复用已有 Edge/Chrome，不要求另装 Chrome。

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe app.py
```

没有可用系统浏览器时才执行 `.\.venv\Scripts\python.exe -m playwright install chromium`。也可使用“首次安装（双击）.bat”和“启动预约系统（双击）.bat”；这些属于源码依赖安装，EXE 用户不必执行。PyCharm 选择 `.venv\Scripts\python.exe` 后运行 `app.py` 即可。

学校学号/密码可通过 `SZU_USERNAME`、`SZU_PASSWORD` 环境变量提供，也可正常人工登录；不要提交 `.env`、`data/storage_state.json`。出现验证码、滑块、短信或二次验证必须人工完成，不绕过。

## 功能与状态

- 集中抢场选明天；持续捡漏可选今天/明天与15～240分钟；支持一个或两个时段。
- 双时段始终优先，单时段保底默认开启，已保存关闭状态保留；先成功的订单保留并继续找剩余时段。
- 最高/普通/最低/禁止四组可拖拽，禁止场地不会进入回退或新提交；运行中变更以尚未提交路径的最新配置为准。
- 预约人/同行人按既有规则区分，只有本人作为预约人的有效唯一订单计入两场额度；本次未重做额度逻辑。
- 提交不等于成功，需核验学校订单；支付倒计时归零不判定释放。已创建订单不因停止空场监测而取消。
- 刷新/关闭控制台不停止后台任务；主动“停止监测”才停止后续场地查询和提交，支付核验按原逻辑独立运行。

## 开发验证

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m pytest -q
```

所有 Selector 在 `config/selectors.json`，角色/额度在既有 `booking/models.py`、`verifier.py`、`engine.py`。修改页面识别时先离线验证，不用真实下单作为测试。本次Windows仅品牌与资源类型修复，学校亚秒级轮询、排名和支付算法不变。

原 HTTPS/LAN 直连功能仍保留，但不是统一平台的安装前置。历史参数与连接说明移至 [旧版参考](../docs/legacy/v119-connection-reference.md)，不要按其旧版本“ngrok优先”流程配置当前默认平台。
