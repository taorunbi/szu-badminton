package cn.szu.badminton.remote

import android.graphics.Bitmap
import androidx.compose.runtime.MutableState
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.lifecycle.ViewModelProvider
import androidx.test.platform.app.InstrumentationRegistry
import cn.szu.badminton.remote.cloud.CloudModel
import cn.szu.badminton.remote.cloud.PlatformProjection
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject
import org.junit.Rule
import org.junit.Test
import org.junit.After
import java.io.File
import java.time.Instant

/** 真实ART/Compose，注入内存UI状态；不注册账号、不请求学校、不提交预约。 */
class UnifiedConsoleTest {
    @get:Rule val rule=createAndroidComposeRule<MainActivity>()
    private val model get()=ViewModelProvider(rule.activity)[CloudModel::class.java]
    @After fun resetMode() { rule.activity.getSharedPreferences("execution-mode",0).edit().putString("mode","local").commit() }
    private fun switchToWindowsMode() {
        rule.onNodeWithText("设置",useUnmergedTree=true).performClick()
        rule.onNodeWithText("远程控制 Windows").performClick()
        rule.waitForIdle()
    }
    @Suppress("UNCHECKED_CAST") private fun seed(value:ScreenState) {
        rule.runOnUiThread {
            val field=CloudModel::class.java.getDeclaredField("mutable").apply { isAccessible=true }
            (field.get(model) as MutableStateFlow<ScreenState>).value=value
            val device=CloudModel::class.java.getDeclaredField("deviceId\$delegate").apply { isAccessible=true }
            (device.get(model) as MutableState<String>).value="11111111-1111-4111-8111-111111111111"
            val devices=CloudModel::class.java.getDeclaredField("devices\$delegate").apply { isAccessible=true }
            (devices.get(model) as MutableState<List<JSONObject>>).value=listOf(JSONObject().put("id","11111111-1111-4111-8111-111111111111")
                .put("label","界面测试电脑（模拟状态）").put("last_seen",Instant.now().toString()))
        };rule.waitForIdle()
    }
    private fun shot(name:String) {
        val bitmap=InstrumentationRegistry.getInstrumentation().uiAutomation.takeScreenshot()
        val folder=File(rule.activity.filesDir,"test-screenshots").apply { mkdirs() }
        File(folder,"$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG,100,it) }
    }
    @Test fun unavailablePairingIsDisabledAndDefiniteErrorClearsDigits() {
        switchToWindowsMode()
        var s=ScreenState(connected=true,authorized=true,pairing=JSONObject().put("available",false))
        seed(s);rule.onNodeWithText("设置",useUnmergedTree=true).performClick()
        rule.onNodeWithTag("platform-pair-code").performScrollTo().assertIsNotEnabled();shot("platform-pair-disabled")
        s=s.copy(pairing=JSONObject().put("available",true).put("expires",System.currentTimeMillis()/1000+300))
        seed(s);rule.onNodeWithTag("platform-pair-code").performScrollTo().performTextInput("123")
        seed(s.copy(working=true,clearCode=1,error="配对码错误，请重新输入"))
        seed(s.copy(clearCode=1,error="配对码错误，请重新输入"))
        rule.onNodeWithTag("platform-pair-code").performScrollTo().assertTextEquals("").assertIsFocused().assertIsDisplayed();shot("platform-pair-error")
    }
    @Test fun platformResultsRetainPartialAndPaidFacts() {
        switchToWindowsMode()
        val task=JSONObject().put("state","running").put("snapshot",JSONObject().put("status","已预约一个时段，继续寻找剩余时段")
            .put("result",JSONObject("""{"monitoring":true,"records":[{"order_id":"offline-ui-only","time_slot":"19:00-20:00","court_name":"B6","status":"已支付","role":"预约人"}],"missing":["20:00-21:00"]}""")))
        val snapshot=PlatformProjection.snapshot(PlatformProjection.defaults(),0,task,Instant.now())
        seed(ScreenState(connected=true,authorized=true,paired=true,snapshot=snapshot))
        rule.onNodeWithText("记录",useUnmergedTree=true).performClick()
        rule.onNodeWithText("B6").assertExists();rule.onNodeWithText("已支付").assertExists()
        rule.onNodeWithText("支付提醒").assertDoesNotExist();shot("platform-results-partial")
    }
    @Test fun lockedPoliciesKeepTheirValuesAndDistinctOnOffLabels() {
        switchToWindowsMode()
        rule.onNodeWithText("预约",useUnmergedTree=true).performClick()
        val settings=PlatformProjection.defaults().put("allow_single_fallback",false)
        val task=JSONObject().put("state","running")
        val snap=PlatformProjection.snapshot(settings,1,task,Instant.now())
        seed(ScreenState(connected=true,paired=true,authorized=true,snapshot=snap))
        rule.onNodeWithText("允许不同场地").performScrollTo()
        rule.onNodeWithText("已开启").assertExists();rule.onNodeWithText("已关闭").assertExists()
        rule.onAllNodes(isToggleable()).onFirst().assertIsNotEnabled().assertIsOn()
        rule.onAllNodes(isToggleable()).onLast().assertIsNotEnabled().assertIsOff()
        shot("locked-policy-values")
    }
    @Test fun localModeOffersSchoolEntryAndForegroundServiceBoundary() {
        rule.onNodeWithText("设置",useUnmergedTree=true).performClick()
        rule.onNodeWithText("手机本机抢场").performClick()
        rule.onNodeWithText("打开学校原生登录页面").performScrollTo().assertExists()
        // 不点击学校或开始，真实提交只在隔离NativeGateway测试替身中验证。
        rule.onNodeWithText("预约",useUnmergedTree=true).performClick()
        rule.onNodeWithText("开始本机抢场").performScrollTo().assertExists();shot("local-native-idle")
    }
}
