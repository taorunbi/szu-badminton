package cn.szu.badminton.remote

import android.app.Application
import android.content.Intent
import android.os.Bundle
import androidx.test.platform.app.InstrumentationRegistry
import cn.szu.badminton.remote.local.*
import kotlinx.coroutines.*
import android.webkit.WebView
import okhttp3.OkHttpClient
import org.json.JSONObject
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.util.concurrent.TimeUnit

/** 显式USB验收才运行；没有提交/支付/取消入口，不在普通离线回归中访问学校。 */
class UsbSchoolReadOnlyTest {
    private val instrument=InstrumentationRegistry.getInstrumentation()
    private fun report(stage:String,data:JSONObject=JSONObject()) {
        instrument.sendStatus(0,Bundle().apply {putString("stream","USB_READ_ONLY "+data.put("stage",stage).toString()+"\n")})
    }
    @Test fun inspectRealSchoolWithoutWrites() {
        val args=InstrumentationRegistry.getArguments()
        assumeTrue(args.getString("usbReadOnly")=="explicit-user-authorized")
        val target=args.getString("targetDay") ?: error("Missing target day")
        val slot=args.getString("targetSlot") ?: error("Missing target slot")
        require(target=="2026-11-15" && slot=="13:00-14:00")
        val app=instrument.targetContext.applicationContext as Application
        // vivo限制后台进程拉起界面；USB工具用shell正常打开APK，不放宽正式应用权限。
        android.os.ParcelFileDescriptor.AutoCloseInputStream(instrument.uiAutomation.executeShellCommand("am start -n cn.szu.badminton.remote/.MainActivity")).use {it.readBytes()}
        Thread.sleep(1500)
        lateinit var runtime:LocalRuntime
        instrument.runOnMainSync {
            runtime=LocalRuntime.get(app)
            check(!runtime.serviceRunning && !runtime.starting) {"Existing native task must not be interrupted"}
            runtime.openSchool()
        }
        report("waiting-normal-login")
        val until=System.currentTimeMillis()+120000
        while(runtime.state.value.snapshot.optString("login_status")!="已登录" && System.currentTimeMillis()<until)Thread.sleep(500)
        check(runtime.state.value.snapshot.optString("login_status")=="已登录") {"School normal login not verified"}
        report("login-confirmed")
        val client=OkHttpClient.Builder().followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false)
            .connectTimeout(8,TimeUnit.SECONDS).readTimeout(8,TimeUnit.SECONDS).callTimeout(10,TimeUnit.SECONDS)
            .addInterceptor {chain->
                // 仅报告JSON字段名称和HTTP状态，绝不输出Cookie/请求体/响应原文。
                val response=chain.proceed(chain.request())
                val value=runCatching {JSONObject(response.peekBody(524288).string())}.getOrNull()
                val info=JSONObject().put("http",response.code)
                if(value!=null) {
                    info.put("top_keys",value.keys().asSequence().toList().joinToString(","))
                    info.put("code",value.optString("code"))
                    value.optJSONObject("datas")?.let {datas->
                        info.put("datas_keys",datas.keys().asSequence().toList().joinToString(","))
                        datas.optJSONObject("getOpeningRoom")?.optJSONArray("rows")?.optJSONObject(0)?.let {row->info.put("row_keys",row.keys().asSequence().toList().joinToString(","))}
                    }
                }
                report("availability-response-shape",info)
                response
            }.build()
        val gateway=NativeSchoolGateway(app,{runtime.browser},{runtime.state.value.snapshot.optString("login_status")=="已登录"},{},client)
        runBlocking {
            val uid=try {gateway.identity()} catch(e:SchoolUnverified) {
                instrument.runOnMainSync {
                    runtime.browser.evaluateJavascript("""JSON.stringify({globals:Object.keys(window).filter(k=>/user|account|login|context/i.test(k)),hidden:Array.from(document.querySelectorAll('input[type=hidden]')).map(e=>({id:e.id,name:e.name}))})""") {raw->report("identity-structure",JSONObject().put("structure",raw))}
                }
                Thread.sleep(500)
                report("identity-unverified",JSONObject().put("reason",e.message));throw e
            }
            report("identity-confirmed",JSONObject().put("unique",true))
            if(args.getString("paymentFieldsOnly")=="true") {
                withContext(Dispatchers.Main){runtime.browser.loadUrl(NativeSchoolProtocol.ordersUrl)}
                val fields=withTimeout(20000) {
                    var value="null"
                    while(value=="null") {
                        value=withContext(Dispatchers.Main) {suspendCancellableCoroutine<String>{c->runtime.browser.evaluateJavascript("""(()=>{const h=Array.from(document.querySelectorAll('[role=columnheader],thead th')).map(e=>e.textContent.trim());if(!h.includes('预约状态'))return null;const rows=Array.from(document.querySelectorAll('table tbody tr')).map(r=>Array.from(r.querySelectorAll('td')).map(c=>c.textContent.trim()));if(!rows.length)return null;return JSON.stringify(rows.map(c=>Object.fromEntries(h.map((k,i)=>[k,c[i]||'']))).filter(r=>r['预约时间段'].includes('2026-11-15')).map(r=>Object.fromEntries(['预约状态','是否支付','类型','预约订单类型','订票时间'].map(k=>[k,r[k]]))));})()"""){if(c.isActive)c.resume(it,{_,_,_->})}}}
                        if(value=="null")delay(250)
                    }
                    value
                }
                report("target-payment-fields",JSONObject().put("fields",fields));return@runBlocking
            }
            val available=gateway.availability(target,slot)
            report("availability-confirmed",JSONObject().put("court_count",available.slots.size).put("courts",available.slots.map {it.courtName}.joinToString(",")))
            val book=coroutineScope {
                val monitor=launch(Dispatchers.Main) {
                    val field=NativeSchoolGateway::class.java.getDeclaredField("orderBrowser\$delegate").apply {isAccessible=true}
                    var previous=""
                    while(isActive) {
                        delay(2000)
                        val lazyView=field.get(gateway) as Lazy<*>
                        if(!lazyView.isInitialized())continue
                        val loaded=NativeSchoolGateway::class.java.getDeclaredField("orderLoaded").apply {isAccessible=true}.getBoolean(gateway)
                        val waitMs=NativeSchoolGateway::class.java.getDeclaredField("pageWaitMs").apply {isAccessible=true}.getLong(gateway)
                        (lazyView.value as WebView).evaluateJavascript("""JSON.stringify({pager:Array.from(document.querySelectorAll('.bh-pager-num')).find(e=>getComputedStyle(e).visibility==='visible')?.textContent||'',headers:Array.from(document.querySelectorAll('[role=columnheader],thead th')).map(e=>e.textContent.trim()),rows:document.querySelectorAll('table tbody tr').length,ready:document.readyState,next:Array.from(document.querySelectorAll('.bh-pager [pager-flag="next"]')).map(e=>({tag:e.tagName,cls:e.className,hidden:!e.getClientRects().length,style:getComputedStyle(e).display,parent:e.parentElement?.className,onclick:typeof e.onclick})),pagers:Array.from(document.querySelectorAll('.bh-pager')).map(e=>({text:e.innerText,hidden:!e.getClientRects().length})),viewport:[innerWidth,innerHeight]})""") {raw->
                            if(raw!=previous){previous=raw;report("order-page-structure",JSONObject().put("structure",raw).put("load_finished",loaded).put("page_timeout_ms",waitMs))}
                        }
                    }
                }
                try {withTimeout(180000){gateway.orders(target,uid)}} catch(e:SchoolUnverified) {
                    withContext(Dispatchers.Main) {
                        val v=(NativeSchoolGateway::class.java.getDeclaredField("orderBrowser\$delegate").apply {isAccessible=true}.get(gateway) as Lazy<*>).value as WebView
                        val raw=suspendCancellableCoroutine<String>{c->v.evaluateJavascript("""JSON.stringify(Array.from(document.querySelectorAll('.bh-pager')).map(p=>({cls:p.className,id:p.id,range:p.querySelector('.bh-pager-num')?.textContent||'',visibility:getComputedStyle(p).visibility,display:getComputedStyle(p).display,parent:p.parentElement?.className,next:Array.from(p.querySelectorAll('[pager-flag="next"]')).map(e=>({cls:e.className,visibility:getComputedStyle(e).visibility,disabled:e.getAttribute('aria-disabled'),events:typeof window.jQuery==='function'?Object.keys(window.jQuery._data(e,'events')||{}):[]}))})))"""){if(c.isActive)c.resume(it,{_,_,_->})}}
                        report("pager-failure-structure",JSONObject().put("structure",raw))
                    }
                    throw e
                } finally {monitor.cancel()}
            }
            report("orders-complete",JSONObject().put("target_record_count",book.orders.size)
                .put("roles",book.orders.groupingBy {it.role}.eachCount().toString())
                .put("statuses",book.orders.groupingBy {it.status}.eachCount().toString())
                .put("quota_used",book.quota.used).put("quota_remaining",book.quota.remaining ?: JSONObject.NULL).put("quota_reason",book.quota.reason))
            val prior=LocalRuntime::class.java.getDeclaredField("execution").apply {isAccessible=true}.get(runtime) as NativeExecution?
            val matched=book.orders.filter {prior?.records?.containsKey(it.id)==true}
            if(matched.isNotEmpty())report("receipt-compared-with-school",JSONObject()
                .put("matches",matched.size).put("all_confirmed",matched.all {it.confirmed})
                .put("masked_ids",matched.map {it.id.take(4)+"…"+it.id.takeLast(4)}.joinToString(",")))
        }
        report("finished-no-write",JSONObject().put("submit_calls",0))
    }
}
