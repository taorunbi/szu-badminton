# Android 本机场地组合策略合同报告

状态：**DONE**（仅纯 Java 排序模块及跨语言行为合同）

日期：2026-11-12。唯一排序基准是当前 `szu_badminton/booking/ranking.py` 的 `build_candidates`。本次没有修改 Python 排序/引擎、现有 Android UI、RemoteModel、构建配置或真实账号配置。

## 本次文件

- 新增 `android/app/src/main/java/cn/szu/badminton/remote/local/BookingRanking.java`。
- 新增 `android/app/src/test/java/cn/szu/badminton/remote/local/BookingRankingTest.java`。
- 新增 `android/app/src/test/resources/ranking-golden.tsv`。
- 新增 `szu_badminton/tests/export_android_ranking.py`。
- 新增本报告 `docs/v120-android-ranking-report.md`。

编译产物仅位于约定的 `work/android-ranking-classes`；全量 Python 复验临时文件位于新建的 `work/android-ranking-pytest-20261112-final`。没有 Git 仓库，未创建提交。

## 行为与接口

纯 Java 类 `BookingRanking` 无 Android、网络或学校依赖。公开入口：

```java
List<BookingRanking.CandidatePlan> BookingRanking.buildCandidates(
    Map<String, List<BookingRanking.CourtSlot>> slotsByTime,
    List<String> timeSlots,
    List<String> courtOrder,
    boolean allowDifferentCourts,
    boolean allowSingleFallback,
    Map<String, Integer> courtTiers,
    Set<String> excludedCourts
)
```

`courtTiers`、`excludedCourts` 可为 null。`CourtSlot` 构造参数依次为 wid、timeSlot、startTime、endTime、courtName、venueName、venueCode；字段只读。`CandidatePlan` 提供只读 slots、category、四元 score 和 description，slots/score 为不可修改列表。调用方仍需将学校查询数据转换成这些公开模型。

保留 Python 的 0–5 类双时段组合、10 类单时段、按四元 score 的稳定字典序、同场名称大小写敏感比较、优先级表重复项取首次位置、分组覆盖尾号默认等级、未知优先位置回落为 `courtOrder.size()+100`。只在不存在任何双时段候选时添加单时段保底；单目标时段无论 allowSingleFallback 如何均正常排名。超过两个目标时段时沿用 Python 只取前两个的行为。

排除在单目标、双时段、单时段保底路径均生效；排除只转大写、不去空格，优先级/分组查找则转大写并移除 ASCII 空格，保持现有差异。连续性只影响中文描述，不过滤不连续同场组合。

## Golden 场景与核对范围

由当前 Python 真正的 `build_candidates` 生成，未在导出脚本重写排序逻辑。共 **266 个场景 = 26 个固定场景 + 240 个种子随机场景**，随机种子 **20261112**，共 **1054 个候选**。全部为脚本构造的虚构场地与 venue 数据。

固定场景覆盖六类双时段组合、普通同场优于两高换场、低优先级同场双时段优先于高优先级单时段保底、允许/禁止换场、禁止保底、单目标、任一目标缺场、全空、排除的单/双/保底三条路径与全排除、跨组移动的单/双路径、不连续高/普通同场描述、目标时段逆序、第三目标忽略、同分稳定次序与重复行、优先级首个重复项、大小写/ASCII 空格差异、尾部 Unicode 空白。

随机场景组合不同可用场地集合、缺失/空时段、一个/两个目标时段、连续/不连续/逆序时段、换场/保底开关、部分/空优先表与重复项、0/1/2 组别覆盖及排除集合。

JUnit 的一个合同测试循环遍历全部场景和候选，核对候选总数及每个候选的 category、四元 score、候选顺序、slots 内顺序、七个 CourtSlot 字段和完整中文 description。**JUnit 显示 1 个测试，不是 266 个独立 JUnit 测试。**

Golden SHA-256：`408460E28E6425B08F67919426A56DA4A740928D84CAF476C3C69ACF397C6884`。

## 实际命令与结果

工具链：PATH 中 JDK/javac **24.0.2**，编译显式使用 **`--release 17`**；缓存中的 JUnit **4.13.2** 和 hamcrest-core **1.3**。未下载工具或依赖。异步/子进程在默认沙箱下可能挂起，Java/pytest 实际验证使用获准的离线提升执行。

Python 命令在 `szu_badminton` 执行：

```powershell
.\.venv\Scripts\python.exe tests/export_android_ranking.py
.\.venv\Scripts\python.exe tests/export_android_ranking.py --check
```

生成与检查均退出码 0，分别输出 `EXPORTED` / `CHECKED 266 scenarios, 1054 candidates; seed=20261112`。`--check` 逐字节比对当前 Python 输出与已保存 TSV，不重写 fixture；以后策略变化不能只运行旧 fixture 就宣称合同仍一致。

以下 Java 命令在工作区根目录执行。Classpath 变量为已缓存的确切文件：

```powershell
$rankingJunit = 'work/android-tools/gradle-cache/caches/modules-2/files-2.1/junit/junit/4.13.2/8ac9e16d933b6fb43bc7f576336b8f4d7eb5ba12/junit-4.13.2.jar'
$rankingHamcrest = 'work/android-tools/gradle-cache/caches/modules-2/files-2.1/org.hamcrest/hamcrest-core/1.3/42a25dc3219429f0e5d060061f71acb49bf010a0/hamcrest-core-1.3.jar'
```

先新增 JUnit 和 golden，生产类尚不存在时运行 RED：

```powershell
javac -encoding UTF-8 --release 17 -cp "$rankingJunit;$rankingHamcrest" -d work/android-ranking-classes android/app/src/test/java/cn/szu/badminton/remote/local/BookingRankingTest.java
```

实际退出码 **1**：10 条编译诊断，根因是 `BookingRanking` / 嵌套模型缺失。此时尚不能运行 JUnit；没有将编译失败计为运行中的 10 个失败测试。

实现后运行 GREEN：

```powershell
javac -encoding UTF-8 --release 17 -cp "$rankingJunit;$rankingHamcrest" -d work/android-ranking-classes android/app/src/main/java/cn/szu/badminton/remote/local/BookingRanking.java android/app/src/test/java/cn/szu/badminton/remote/local/BookingRankingTest.java
java -cp "work/android-ranking-classes;android/app/src/test/resources;$rankingJunit;$rankingHamcrest" org.junit.runner.JUnitCore cn.szu.badminton.remote.local.BookingRankingTest
```

两步均退出码 **0**，JUnit 输出：

```text
JUnit version 4.13.2
.Compared 266 scenarios and 1054 ordered Python candidates.
Time: 0.106
OK (1 test)
```

全量 Python 首次命令：

```powershell
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=short
```

实际 **416 passed, 4 errors in 6.57s**，退出码 1。4 项都是 `tests/test_platform_execution.py` 的 tmp_path setup 遇到已有系统 Temp `pytest-of-…` 目录 WinError 5，没有进入断言：

- `test_platform_uses_existing_task_service_and_original_deadline`
- `test_invalid_or_expired_platform_command_does_not_change_preferences`
- `test_exclusions_update_engine_without_any_webpage_subscriber`
- `test_engine_factory_failure_returns_task_service_to_stopped`

未删除/更改原 Temp 目录。确认工作区内新的 basetemp 尚不存在后复验：

```powershell
$rankingTemp = [System.IO.Path]::GetFullPath((Join-Path (Get-Location).Path '../work/android-ranking-pytest-20261112-final'))
if (Test-Path -LiteralPath $rankingTemp) { throw 'Use a fresh test temp directory; do not remove existing paths.' }
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider --tb=short --basetemp "$rankingTemp"
```

实际 **420 passed in 4.07s**，退出码 **0**，无 warning。该目录仅供本次运行；再次复验应使用新的工作区临时目录。

## 限制和交接

- 本次仅验证跨语言排名行为，**不代表 Android 本机执行、学校登录、查询、提交、支付核验、恢复、UI 或前台服务已经完成**。
- 未运行 Gradle、SDK、模拟器或 Android ART/实机；未产 APK。主机 JVM 的 Java 17 目标编译和测试不能替代后续 Android 构建与实机验证。
- Golden 为固定且有限的有效输入合同；不证明所有 Unicode 字符、畸形/空对象输入或任意规模输入均等价。调用方必须提供有效 CourtSlot 及策略配置；零目标时段会拒绝，未定义 Java/Python 异常类型的跨语言一致性。
- 没有读取 .env、data、私密签名或真实学校信息；没有外网请求、真实账号登录、预约下单或付款。此模块不携带学校原始响应/raw、凭据或会话模型。
- Python 排序策略未变更；后续策略修改应先重新导出/检查 golden，再重新执行 Java 合同并审查行为变化。
