package cn.szu.badminton.remote

import android.content.Intent
import android.graphics.Bitmap
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.platform.app.InstrumentationRegistry
import cn.szu.badminton.remote.cloud.PlatformProjection
import cn.szu.badminton.remote.local.*
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.*
import org.junit.Assert.*
import java.time.*
import java.io.File
import java.util.concurrent.atomic.AtomicInteger

/** 真正Android前台服务/后台/锁屏，所有学校网络由内存网关替代，绝不真实下单。 */
class NativeServiceTest {
    @get:Rule val rule=createAndroidComposeRule<MainActivity>()
    private lateinit var runtime:LocalRuntime
    private val queries=AtomicInteger();private val submissions=AtomicInteger()
    private val orderQueries=AtomicInteger();private var orderDelay=0L
    @Volatile private var offer=false
    private val orders=mutableListOf<NativeOrder>()
    private val uid="2020123456"
    private fun revision()=runtime.state.value.snapshot.getJSONObject("preferences").getInt("revision")
    @Before fun prepare() {
        rule.runOnUiThread {
            runtime=LocalRuntime.get(rule.activity.application);runtime.endBackground()
            LocalRuntime::class.java.getDeclaredField("execution").apply {isAccessible=true}.set(runtime,null)
            rule.activity.getSharedPreferences("execution-interlock",0).edit().clear().commit()
            runtime.gatewayOverride=object:NativeGateway {
                override suspend fun identity()=uid
                override suspend fun orders(target:String,user:String):NativeOrderBook {orderQueries.incrementAndGet();delay(orderDelay);return NativeOrderBook(orders.toList(),LocalSchoolProtocol.quota(orders.map {mapOf("单号" to it.id,"预约人工号" to uid,"类型" to "预约人","预约状态" to it.status)},uid,true))}
                override suspend fun availability(target:String,slot:String):NativeAvailability {
                    queries.incrementAndGet();delay(40)
                    return NativeAvailability(if(offer && slot.startsWith("19"))listOf(BookingRanking.CourtSlot("fixture",slot,"19:00","20:00","B6","东馆","venue"))else emptyList())
                }
                override suspend fun submit(payload:JSONObject):SchoolResponse {
                    submissions.incrementAndGet();val now=System.currentTimeMillis();val id="203011131230000001"
                    orders.add(NativeOrder(id,payload.getString("YYRQ"),payload.getString("KYYSJD"),"B6","未支付","预约人",uid,now,now+2700000))
                    return SchoolResponse(200,"{\"code\":0,\"data\":{\"DHID\":\"$id\"}}")
                }
            }
            runBlocking {assertTrue(runtime.saveAwait(PlatformProjection.defaults().put("display_name","隔离服务测试"),revision()))}
            rule.activity.getSharedPreferences("execution-mode",0).edit().putString("mode","local").commit()
        }
        rule.activityRule.scenario.recreate()
    }
    @After fun cleanup(){rule.runOnUiThread {runtime.endBackground();runtime.gatewayOverride=null;rule.activity.getSharedPreferences("execution-mode",0).edit().putString("mode","windows").commit()};shell("input keyevent KEYCODE_WAKEUP");shell("wm dismiss-keyguard")}
    private fun shell(command:String){android.os.ParcelFileDescriptor.AutoCloseInputStream(InstrumentationRegistry.getInstrumentation().uiAutomation.executeShellCommand(command)).use {it.readBytes()}}
    private fun shot(name:String){val bitmap=InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot();val folder=File(rule.activity.filesDir,"test-screenshots").apply {mkdirs()};File(folder,"$name.png").outputStream().use {bitmap.compress(Bitmap.CompressFormat.PNG,100,it)}}
    @Test fun foregroundServiceSurvivesHomeLockAndActivityRecreationThenStopsQueries() {
        rule.runOnUiThread {runtime.start(revision())}
        rule.waitUntil(10000){runtime.serviceRunning && queries.get()>1}
        rule.activityRule.scenario.recreate()
        assertSame(runtime,LocalRuntime.get(rule.activity.application));assertTrue(runtime.serviceRunning)
        val first=queries.get();shell("input keyevent KEYCODE_HOME");shell("input keyevent KEYCODE_SLEEP")
        Thread.sleep(1800)
        assertTrue(runtime.serviceRunning);assertTrue(queries.get()>first)
        shell("input keyevent KEYCODE_WAKEUP");shell("wm dismiss-keyguard")
        rule.runOnUiThread {runtime.stop()}
        rule.waitUntil(8000){!runtime.state.value.snapshot.optBoolean("busy")}
        val count=queries.get();Thread.sleep(1100);assertEquals(count,queries.get());assertEquals(0,submissions.get())
    }
    @Test fun firstBookingIsVerifiedPaidStateRefreshesAndSecondStaysMissing() {
        offer=true;rule.runOnUiThread {runtime.start(revision())}
        rule.waitUntil(12000){runtime.state.value.snapshot.optJSONObject("result")?.optJSONArray("records")?.optJSONObject(0)?.optBoolean("confirmed")==true}
        assertEquals(1,submissions.get())
        val result=runtime.state.value.snapshot.getJSONObject("result");assertEquals("20:00-21:00",result.getJSONArray("missing").getString(0))
        rule.onNodeWithText("记录",useUnmergedTree=true).performClick();rule.waitForIdle();shot("native-partial-offline")
        val before=orderQueries.get()
        rule.runOnUiThread {orders[0].status="已支付";orders[0].deadlineMs=null;orderDelay=500;runtime.payment(orders[0].id);runtime.payment(orders[0].id)}
        rule.waitUntil(8000){runtime.state.value.snapshot.getJSONObject("result").getJSONArray("records").getJSONObject(0).getString("status")=="已支付"}
        rule.waitForIdle()
        rule.onAllNodesWithText("关闭",useUnmergedTree=true).fetchSemanticsNodes().takeIf {it.isNotEmpty()}?.let {
            rule.onAllNodesWithText("关闭",useUnmergedTree=true)[0].performClick()
        }
        // 截图等待关闭过渡结束，不把短暂Toast当作持久订单状态。
        Thread.sleep(400);rule.waitForIdle();shot("native-paid-offline")
        assertEquals(before+1,orderQueries.get())
        rule.runOnUiThread {runtime.stop()};rule.waitUntil(8000){!runtime.state.value.snapshot.optBoolean("busy")}
        assertTrue(runtime.state.value.snapshot.getString("result_heading").contains("监测已停止"))
        assertEquals(1,submissions.get())
    }
    @Test fun stopBeforeServiceAcknowledgementCannotStartLater() {
        rule.runOnUiThread {runtime.start(revision());runtime.stop();runtime.start(revision())}
        Thread.sleep(1500)
        assertFalse(runtime.serviceRunning);assertEquals(0,queries.get());assertFalse(runtime.state.value.snapshot.optBoolean("busy"))
    }
    @Test fun unverifiedOrderSurvivesStoppingAndBlocksNewLocalOrRemoteExecution() {
        val now=System.currentTimeMillis();val day=LocalDate.now(NativeSchoolProtocol.china).plusDays(1).toString()
        val original=NativeExecution(NativeTask("unfinished",day,listOf("19:00-20:00","20:00-21:00"),"scavenge",now,now+600000)).apply {
            phase="stopped";records["203011131230000001"]=NativeOrder("203011131230000001",day,"19:00-20:00","B6","订单已创建，待学校核验","预约人",uid,now,now+2700000,false)
        }
        rule.runOnUiThread {
            LocalRuntime::class.java.getDeclaredField("execution").apply {isAccessible=true}.set(runtime,original)
            runtime.endBackground();runtime.start(revision())
            assertTrue(runtime.hasUnresolved);assertTrue(runCatching {ExecutionInterlock(rule.activity).requireLocalIdle()}.isFailure)
            assertSame(original,LocalRuntime::class.java.getDeclaredField("execution").apply {isAccessible=true}.get(runtime))
        }
        assertFalse(runtime.serviceRunning);assertEquals(0,submissions.get())
    }
    @Test fun androidServiceTimeoutStopsWorkAndKeepsAnHonestPersistentStatus() {
        rule.runOnUiThread {runtime.start(revision())};rule.waitUntil(10000){runtime.serviceRunning && queries.get()>0}
        rule.runOnUiThread {
            val host=LocalRuntime::class.java.getDeclaredField("host").apply {isAccessible=true}.get(runtime) as LocalBookingService
            host.onTimeout(1,android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        }
        rule.waitUntil(5000){!runtime.serviceRunning && !runtime.state.value.snapshot.optBoolean("busy")}
        assertTrue(runtime.state.value.snapshot.getString("status").contains("时限"))
    }
    @Test fun encryptedColdJournalReportsInterruptedRatherThanStillRunning() {
        rule.runOnUiThread {
            val now=System.currentTimeMillis();val day=LocalDate.now(NativeSchoolProtocol.china).plusDays(1).toString()
            val s=NativeExecution(NativeTask("cold-fixture",day,listOf("19:00-20:00"),"scavenge",now,now+600000)).apply {phase="monitoring";monitoring=true;pending=PendingSubmission("19:00-20:00","B6",now,emptySet())}
            LocalRuntime::class.java.getDeclaredField("execution").apply {isAccessible=true}.set(runtime,s)
            LocalRuntime::class.java.getDeclaredField("forcedPhase").apply {isAccessible=true}.set(runtime,null)
            LocalRuntime::class.java.getDeclaredField("forcedMessage").apply {isAccessible=true}.set(runtime,null)
            LocalRuntime::class.java.getDeclaredMethod("store",NativeExecution::class.java).apply {isAccessible=true}.invoke(runtime,s)
            val constructor=LocalRuntime::class.java.getDeclaredConstructor(android.app.Application::class.java).apply {isAccessible=true}
            val cold=constructor.newInstance(rule.activity.application)
            assertFalse(cold.serviceRunning);assertFalse(cold.state.value.snapshot.optBoolean("busy"));assertTrue(cold.hasUnresolved)
            assertEquals("interrupted",cold.state.value.snapshot.getString("state"));cold.browser.destroy()
        }
    }
}
