package cn.szu.badminton.remote.local

import android.app.Activity
import android.os.Bundle
import android.view.WindowManager
import android.webkit.WebView
import android.widget.LinearLayout
import android.widget.Button
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.distinctUntilChanged

/** 展示与本机查询共用的真实学校WebView，无自制密码表单或Cookie搬运。 */
class LocalSchoolActivity:Activity() {
    private lateinit var browser:WebView
    private val scope=MainScope()
    override fun onCreate(savedInstanceState:Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        browser=LocalRuntime.get(application).browser
        (browser.parent as? android.view.ViewGroup)?.removeView(browser)
        val root=LinearLayout(this).apply { orientation=LinearLayout.VERTICAL }
        root.addView(Button(this).apply { text="返回预约平台";setOnClickListener { finish() } },LinearLayout.LayoutParams(-1,-2))
        root.addView(browser,LinearLayout.LayoutParams(-1,0,1f));setContentView(root)
        if(browser.url.isNullOrBlank() || browser.url=="about:blank")browser.loadUrl(LocalSchoolProtocol.bookingUrl)
        scope.launch {
            LocalRuntime.get(application).state.map {it.snapshot.optString("login_status")}.distinctUntilChanged().collectLatest { value ->
                if(value=="已登录") { delay(1000);finish() }
            }
        }
    }
    override fun onDestroy() { scope.cancel();(browser.parent as? android.view.ViewGroup)?.removeView(browser);super.onDestroy() }
}
