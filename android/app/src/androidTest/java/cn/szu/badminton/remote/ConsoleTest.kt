package cn.szu.badminton.remote

import android.graphics.Bitmap
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.lifecycle.ViewModelProvider
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject
import org.junit.Rule
import org.junit.Test
import org.junit.Before
import androidx.activity.compose.setContent
import androidx.compose.material3.MaterialTheme
import java.io.File
import java.time.OffsetDateTime

/** 真正运行Compose APK，以隔离的模拟状态测试界面；不连接学校、不创建真实订单。 */
class ConsoleTest {
    @get:Rule val rule=createAndroidComposeRule<MainActivity>()
    private val model get()=ViewModelProvider(rule.activity)[RemoteModel::class.java]
    @Before fun preserveLegacyRegressionSurface() {
        rule.activity.runOnUiThread { rule.activity.setContent { MaterialTheme { RemoteApp(model) } } }
        rule.waitForIdle()
    }
    @Suppress("UNCHECKED_CAST")
    private fun seed(state:ScreenState) {
        rule.runOnUiThread {
            val field=RemoteModel::class.java.getDeclaredField("mutable").apply { isAccessible=true }
            (field.get(model) as MutableStateFlow<ScreenState>).value=state
        }
        rule.waitForIdle()
    }
    private fun snapshot():JSONObject = JSONObject("""{
      "state":"monitoring","status":"已预约一个时段，继续寻找剩余时段","login_status":"已登录","busy":true,
      "today":"2026-10-17","tomorrow":"2026-10-18","result_heading":"已预约一个时段，继续寻找剩余时段",
      "time_slots":["19:00-20:00","20:00-21:00"],"durations":[900,1800,2700,3600,5400,7200,10800,14400],
      "preferences":{"revision":1,"booking":{"operation_mode":"scavenge","date_choice":"明天","display_name":"离线测试","time_slots":["19:00-20:00","20:00-21:00"],"monitor_duration_seconds":3600,"allow_different_courts":true,"allow_single_fallback":true},
       "groups":{"high":["B6","B7","C6","C7","A6","A7","D6","D7"],"normal":["B3","B5","B1","B2","C3","C5","C1","C2","A3","A5","D3","D5","D1","D2","A1","A2"],"low":["A4","B4","C4","D4","A8","B8","C8","D8"],"excluded":[]}},
      "logs":["✅ 12:30:00.432 订单已创建：19:00-20:00 B6","🔎 正在继续寻找剩余时段"],
      "result":{"records":[{"order_id":"offline","court_name":"运动广场东馆羽毛球场-B6","time_slot":"19:00-20:00","status":"未支付","reservation_date":"2026-10-18","payment_deadline_source":"estimated"}],"missing":["20:00-21:00"],"monitoring":true,"missing_reasons":{"20:00-21:00":"正在寻找可预约场地"}},"decisions":{}}
    """).also { it.getJSONObject("result").getJSONArray("records").getJSONObject(0).put("payment_deadline",OffsetDateTime.now().plusMinutes(45).toString()) }
    private fun shot(name:String) {
        val instrument=InstrumentationRegistry.getInstrumentation()
        val bitmap=instrument.uiAutomation.takeScreenshot()
        val folder=File(rule.activity.filesDir,"test-screenshots").apply { mkdirs() }
        File(folder,"$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG,100,it) }
    }
    @Test fun unavailableCodeDisablesInputAndErrorClearsAndRefocuses() {
        var s=ScreenState(connected=true,authorized=true,pairing=JSONObject().put("available",false).put("expires",System.currentTimeMillis()/1000+300))
        seed(s);rule.onNodeWithText("设置",useUnmergedTree=true).performClick()
        rule.onNodeWithTag("pair-code").assertIsNotEnabled();shot("pair-unavailable")
        s=s.copy(pairing=JSONObject().put("available",true).put("expires",System.currentTimeMillis()/1000+300))
        seed(s);rule.onNodeWithTag("pair-code").assertIsEnabled().performTextInput("123")
        seed(s.copy(working=true,clearCode=1,error="配对码错误，请重新输入"))
        seed(s.copy(working=false,clearCode=1,error="配对码错误，请重新输入"))
        rule.onNodeWithTag("pair-code").assertTextEquals("").assertIsFocused();shot("pair-error")
    }
    @Test fun partialAndPaidOrdersAndDeadlinesHaveDistinctCards() {
        val snap=snapshot();seed(ScreenState(connected=true,paired=true,authorized=true,snapshot=snap))
        rule.onNodeWithText("记录",useUnmergedTree=true).performClick()
        rule.onNodeWithText("B6").assertExists();rule.onNodeWithText("已预约一个时段，继续寻找剩余时段").assertExists()
        rule.onNodeWithText("企业微信",substring=true).performScrollTo().assertExists()
        rule.onNodeWithText("20:00-21:00 · 正在寻找可预约场地").assertExists();rule.onNodeWithText("预约结果").performScrollTo();shot("records-partial")
        snap.getJSONObject("result").getJSONArray("records").getJSONObject(0).put("status","已支付")
        seed(ScreenState(connected=true,paired=true,authorized=true,snapshot=JSONObject(snap.toString())))
        rule.onNodeWithText("已支付").assertExists();rule.onNodeWithText("支付提醒").assertDoesNotExist();shot("records-paid")
    }
    @Test fun courtsAndPreviewRenderWithoutTriggeringBooking() {
        val snap=snapshot().put("busy",false).put("result",JSONObject()).put("status","未启动")
        seed(ScreenState(connected=true,paired=true,authorized=true,snapshot=snap))
        rule.onNodeWithText("场地",useUnmergedTree=true).performClick();rule.onNodeWithText("B6").performClick()
        rule.onNodeWithText("移动 B6").assertExists();rule.onNodeWithText("移至 禁止预约 末尾").assertExists();shot("court-move")
        rule.onNodeWithText("关闭").performClick()
        rule.onNodeWithText("预约",useUnmergedTree=true).performClick()
        rule.onNodeWithText("开始抢场").performScrollTo().performClick()
        rule.onNodeWithText("确认预约方案").assertExists();shot("booking-preview")
        // 绝不点击确认开始，不连接真实学校。
        rule.onNodeWithText("返回修改").performClick()
    }
    @Test fun unknownSchoolStatusStillOffersAnExplicitVerificationAction() {
        val snap=snapshot().put("busy",false).put("result_heading","订单待核验，监测已停止")
        snap.getJSONObject("result").getJSONArray("records").getJSONObject(0).put("status","已预约").put("confirmed",false)
        seed(ScreenState(connected=true,paired=true,authorized=true,snapshot=snap))
        rule.onNodeWithText("记录",useUnmergedTree=true).performClick()
        rule.onNodeWithText("核验学校订单").performScrollTo().assertExists()
        rule.onNodeWithText("已支付").assertDoesNotExist()
        shot("records-unverified")
    }
    @Test fun ordinaryNoticeCanCloseAndExpiresAfterFiveSeconds() {
        rule.runOnUiThread { model.notices.trySend(Notice("离线通知测试")) }
        rule.onNodeWithText("离线通知测试").assertExists();shot("notice")
        rule.onAllNodesWithText("关闭").onFirst().performClick();rule.onNodeWithText("离线通知测试").assertDoesNotExist()
        rule.runOnUiThread { model.notices.trySend(Notice("五秒后关闭")) }
        rule.onNodeWithText("五秒后关闭").assertExists()
        rule.mainClock.advanceTimeBy(5300);rule.waitForIdle()
        rule.onNodeWithText("五秒后关闭").assertDoesNotExist()
    }
}
