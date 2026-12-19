package cn.szu.badminton.remote.local

import android.annotation.SuppressLint
import android.app.Application
import android.webkit.*
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** 真实学校HTTP仅固定两条路径；订单始终读已观察页面，不猜测后台订单API。 */
@SuppressLint("SetJavaScriptEnabled")
class NativeSchoolGateway(private val app:Application,private val loginBrowser:()->WebView,
                          private val authenticated:()->Boolean,private val lostLogin:()->Unit,
                          client:OkHttpClient?=null,private val orderSource:WebViewClient?=null,private val pageWaitMs:Long=15000):NativeGateway {
    companion object {
        const val MAX_ORDER_PAGES = 200
    }
    private val http=client ?: OkHttpClient.Builder().followRedirects(false).followSslRedirects(false).retryOnConnectionFailure(false)
        .connectTimeout(8,TimeUnit.SECONDS).readTimeout(8,TimeUnit.SECONDS).callTimeout(10,TimeUnit.SECONDS).build()
    private val submitLock=Mutex();private val pages=Mutex()
    var serverOffset=0L;private set
    private var orderError=false;private var orderLoaded=false;private var orderDead=false
    private var orderBrowserInstance:WebView?=null
    private fun ensureOrderBrowser():WebView {
        val existing=orderBrowserInstance
        if(existing!=null && !orderDead)return existing
        orderDead=false
        return WebView(app).apply {
            settings.javaScriptEnabled=true;settings.domStorageEnabled=true;settings.allowFileAccess=false;settings.allowContentAccess=false
            settings.mixedContentMode=WebSettings.MIXED_CONTENT_NEVER_ALLOW
            webViewClient=object:WebViewClient(){
                override fun shouldInterceptRequest(view:WebView,request:WebResourceRequest)=orderSource?.shouldInterceptRequest(view,request)
                override fun onPageStarted(view:WebView,url:String,favicon:android.graphics.Bitmap?){orderLoaded=false}
                override fun onPageFinished(view:WebView,url:String){orderLoaded=true}
                override fun shouldOverrideUrlLoading(view:WebView,request:WebResourceRequest)=request.isForMainFrame && !LocalSchoolProtocol.allowed(request.url.toString())
                override fun onReceivedSslError(view:WebView,handler:SslErrorHandler,error:android.net.http.SslError){handler.cancel();orderError=true}
                override fun onReceivedError(view:WebView,request:WebResourceRequest,error:WebResourceError){if(request.isForMainFrame)orderError=true}
                override fun onRenderProcessGone(view:WebView,detail:RenderProcessGoneDetail):Boolean {
                    orderError=true;orderDead=true;if(orderBrowserInstance===view)orderBrowserInstance=null;view.destroy();return true
                }
            }
        }.also {orderBrowserInstance=it}
    }
    private fun ready(){if(!authenticated()){lostLogin();throw SchoolLoginRequired()}}
    private suspend fun evaluate(view:WebView,script:String):String=withContext(Dispatchers.Main.immediate) {
        try {withTimeout(5000){suspendCancellableCoroutine {c->view.evaluateJavascript(script){if(c.isActive)c.resume(it)}}}}
        catch(_:TimeoutCancellationException){throw SchoolUnverified("学校页面响应超时，等待恢复核验")}
    }
    private fun decoded(raw:String)=runCatching {JSONObject(JSONArray("[$raw]").getString(0))}.getOrElse {throw SchoolUnverified("学校页面尚未返回可核验数据")}
    override suspend fun identity():String {
        ready()
        val browser=withContext(Dispatchers.Main.immediate){loginBrowser()}
        val raw=evaluate(browser,"""(()=>{const out=[];const add=v=>{if(typeof v==='string'||typeof v==='number')out.push(String(v));};
          for(const key of ['USER_INFO','userInfo','currentUser','_USER_INFO_','${'$'}USER']){const o=window[key];if(o&&typeof o==='object')for(const [k,v] of Object.entries(o))if(/^(user(id|name)?|account|loginname|xh|gh|id)$/i.test(k))add(v);}
          document.querySelectorAll('input[type=hidden],[data-user],[data-userid],[data-account]').forEach(e=>{if(/user|account|login|xh|gh/i.test(e.name||e.id||''))add(e.value);for(const a of ['data-user','data-userid','data-account'])add(e.getAttribute(a));});
          const text=document.body?.innerText||'';for(const m of text.matchAll(/(?:学工号|学号|工号)\s*[:：]?\s*([A-Za-z]?\d{7,12})(?!\d)/g))add(m[1]);
          return JSON.stringify({values:out,password:!!document.querySelector('input[type=password]')});})()""")
        val data=decoded(raw)
        if(data.optBoolean("password")){lostLogin();throw SchoolLoginRequired()}
        val a=data.getJSONArray("values")
        val users=(0 until a.length()).map {a.getString(it).trim()}.filter {Regex("(?:\\d{10}|[A-Za-z]\\d{7,11}|\\d{8})").matches(it) && !Regex("(?:19|20)\\d{6}").matches(it)}.distinct()
        if(users.size!=1)throw SchoolUnverified("当前登录学工号尚未唯一核验，未发送预约；请重新打开学校登录页")
        return users.single()
    }
    private suspend fun post(path:String,payload:JSONObject):SchoolResponse {
        // 下单提交严格串行防重；只读空场查询允许双时段并行发起。
        return if(path==NativeSchoolProtocol.submitPath) submitLock.withLock { postDirect(path,payload) }
        else postDirect(path,payload)
    }
    private suspend fun postDirect(path:String,payload:JSONObject):SchoolResponse {
        ready();require(path in listOf(LocalSchoolProtocol.openingPath,NativeSchoolProtocol.submitPath))
        val url="https://ehall.szu.edu.cn$path"
        val cookie=withContext(Dispatchers.Main.immediate){CookieManager.getInstance().getCookie(url).orEmpty()}
        if(cookie.isBlank()){lostLogin();throw SchoolLoginRequired()}
        val form=FormBody.Builder().apply {payload.keys().forEach {key->add(key,payload.getString(key))}}.build()
        val ua=withContext(Dispatchers.Main.immediate){loginBrowser().settings.userAgentString}
        val req=Request.Builder().url(url).post(form).header("Cookie",cookie).header("User-Agent",ua)
            .header("Origin","https://ehall.szu.edu.cn").header("Referer",LocalSchoolProtocol.bookingUrl).header("Cache-Control","no-cache").build()
        val response:Pair<SchoolResponse,List<String>> = suspendCancellableCoroutine {c->
            val call=http.newCall(req);c.invokeOnCancellation{call.cancel()}
            call.enqueue(object:Callback {
                override fun onFailure(call:Call,e:java.io.IOException){if(c.isActive)c.resumeWithException(SchoolNetworkFailure())}
                override fun onResponse(call:Call,response:Response) {
                    try {
                        val value=response.use {r->
                            val stamp=runCatching {ZonedDateTime.parse(r.header("Date"),DateTimeFormatter.RFC_1123_DATE_TIME).toInstant().toEpochMilli()}.getOrNull()
                            val location=r.header("Location").orEmpty()
                            SchoolResponse(r.code,r.body?.string().orEmpty(),if(location.contains("authserver"))location else url,stamp) to r.headers("Set-Cookie")
                        }
                        if(c.isActive)c.resume(value)
                    }catch(_:Exception){if(c.isActive)c.resumeWithException(SchoolNetworkFailure())}
                }
            })
        }
        response.first.serverMs?.let {serverOffset=it-System.currentTimeMillis()}
        withContext(Dispatchers.Main.immediate){response.second.forEach {CookieManager.getInstance().setCookie(url,it)};CookieManager.getInstance().flush()}
        if(LocalSchoolProtocol.sessionExpired(response.first.status,response.first.url,response.first.text)){lostLogin();throw SchoolLoginRequired()}
        return response.first
    }
    override suspend fun availability(target:String,slot:String):NativeAvailability {
        val started=android.os.SystemClock.elapsedRealtime()
        val r=post(LocalSchoolProtocol.openingPath,JSONObject().put("XMDM","001").put("YYRQ",target).put("YYLX","1.0")
            .put("KSSJ",slot.substringBefore('-')).put("JSSJ",slot.substringAfter('-')).put("XQDM","1"))
        if(r.status!=200)throw SchoolNetworkFailure()
        val data=runCatching{JSONObject(r.text)}.getOrNull() ?: run {
            if(r.text.contains("出错信息") && Regex("尚未放|未到|未开放|明天|次日|预约时间|可预约时间|不在预约|尚未开始").containsMatchIn(r.text))return NativeAvailability(emptyList(),"目标日期场次尚未放出")
            throw SchoolUnverified("学校场地资源尚未核验，暂不将未知页面当作空场")
        }
        if(data.optString("code")!="0")throw SchoolUnverified("学校场地接口尚未返回有效资源，等待后续核验")
        val opening=data.optJSONObject("datas")?.optJSONObject("getOpeningRoom") ?: throw SchoolUnverified("学校资源字段变化，未将其当作空场")
        val rows=opening.optJSONArray("rows") ?: throw SchoolUnverified("学校资源行字段未返回")
        val notices=(listOf(data.optString("msg"),opening.optString("text"))+(0 until rows.length()).map {rows.getJSONObject(it).optString("text")}).joinToString(" ")
        val slots=LocalSchoolProtocol.slots(data,slot)
        val partial="部分体育课占用" in notices || (slots.isNotEmpty() && "体育课占用" in notices)
        val full=!partial && (data.optString("msg")=="体育课占用" || opening.optString("text")=="体育课占用" || (rows.length()>0 && (0 until rows.length()).all {rows.getJSONObject(it).optString("text").contains("体育课占用")}))
        // USB实机验收可用log.tag.SzuBooking=DEBUG开启；默认关闭，无身份/请求体/凭据。
        if(android.util.Log.isLoggable("SzuBooking",android.util.Log.DEBUG))android.util.Log.d("SzuBooking",
            "query_ok date=$target slot=$slot available=${slots.size} duration_ms=${android.os.SystemClock.elapsedRealtime()-started}")
        return NativeAvailability(slots,if(partial)"部分体育课占用" else if(full)"体育课占用" else "",full)
    }
    override suspend fun submit(payload:JSONObject)=post(NativeSchoolProtocol.submitPath,payload)
    private suspend fun snapshot(view:WebView):JSONObject {
        ready()
        return decoded(evaluate(view,"""JSON.stringify({headers:Array.from(document.querySelectorAll('[role=columnheader],thead th')).map(e=>e.textContent.trim()),
          rows:Array.from(document.querySelectorAll('table tbody tr')).map(r=>Array.from(r.querySelectorAll('td')).map(c=>c.textContent.trim())),
          pager:Array.from(document.querySelectorAll('.bh-pager-num')).find(e=>getComputedStyle(e).visibility==='visible'&&getComputedStyle(e).display!=='none')?.textContent||'',grid:!!document.querySelector('[role=columnheader]'),
          empty:/暂无数据|暂无预约/.test(document.body?.innerText||''),login:!!document.querySelector('input[type=password]')})"""))
    }
    private suspend fun readOrderPages(stopWhen:(JSONObject)->Boolean={false}):List<JSONObject> = withContext(Dispatchers.Main.immediate){pages.withLock {
        ready();orderError=false;orderLoaded=false;val view=ensureOrderBrowser()
        if(view.url==NativeSchoolProtocol.ordersUrl)view.reload() else view.loadUrl(NativeSchoolProtocol.ordersUrl)
        val all=mutableListOf<JSONObject>();var previous:JSONObject?=null
        repeat(MAX_ORDER_PAGES) {
            val p=withTimeout(pageWaitMs) {
                while(true) {
                    if(orderDead)throw SchoolUnverified("学校订单浏览器已中断，请重试核验")
                    if(orderError)throw SchoolNetworkFailure()
                    if(view.url?.contains("authserver")==true){lostLogin();throw SchoolLoginRequired()}
                    if(!orderLoaded){delay(100);continue}
                    val value=snapshot(view)
                    if(value.optBoolean("login")){lostLogin();throw SchoolLoginRequired()}
                    val h=value.getJSONArray("headers");val r=value.getJSONArray("rows")
                    val loaded=(0 until h.length()).any {h.getString(it)=="预约状态"} && (r.length()>0 || value.optBoolean("empty")) && (!value.optBoolean("grid") || value.optString("pager").isNotBlank())
                    val advanced=previous?.let {it.optString("pager")!=value.optString("pager") && it.getJSONArray("rows").toString()!=r.toString()} ?: true
                    if(loaded && advanced)return@withTimeout value
                    delay(250)
                }
                @Suppress("UNREACHABLE_CODE") JSONObject()
            }
            all.add(p)
            if(stopWhen(p))return@withLock all
            val range=Regex("(\\d+)\\s*[-–]\\s*(\\d+)\\s*总记录数\\s*(\\d+)").find(p.optString("pager"))
            if(range==null || range.groupValues[2].toInt()>=range.groupValues[3].toInt())return@withLock all
            previous=p
            // 实校有空分页模板；只点击记录范围与本次快照一致的分页栏，防止误点模板。
            val clicked=evaluate(view,"""(()=>{const expected=${JSONObject.quote(p.optString("pager").trim())};
              const pagers=Array.from(document.querySelectorAll('.bh-pager')).filter(e=>getComputedStyle(e).visibility==='visible'&&getComputedStyle(e).display!=='none'&&e.querySelector('.bh-pager-num')?.textContent.trim()===expected);
              if(pagers.length!==1)return false;const e=pagers[0].querySelector('[pager-flag="next"]');
              if(!e||e.getAttribute('aria-disabled')==='true'||e.classList.contains('disabled'))return false;e.click();return true;})()""")
            if(clicked!="true")throw SchoolUnverified("学校订单下一页不可用，额度仍待核验")
        }
        throw SchoolUnverified("学校订单超过${MAX_ORDER_PAGES}页核验上限，需人工核验")
    }}
    override suspend fun orders(target:String,user:String):NativeOrderBook=try {
        NativeSchoolProtocol.orderBook(readOrderPages(),user,target)
    }catch(_:TimeoutCancellationException){throw SchoolUnverified("学校订单页面加载超时，等待恢复核验")}
    override suspend fun findOrders(target:String,user:String,orderIds:Set<String>):List<NativeOrder> = try {
        if(orderIds.isEmpty())emptyList()
        else {
            val matched=linkedMapOf<String,NativeOrder>()
            readOrderPages { page ->
                for(order in NativeSchoolProtocol.parsePageOrders(page,user,target)) {
                    if(order.id in orderIds)matched[order.id]=order
                }
                matched.size>=orderIds.size
            }
            matched.values.toList()
        }
    }catch(_:TimeoutCancellationException){throw SchoolUnverified("学校订单页面加载超时，等待恢复核验")}
    fun abortRequests(){http.dispatcher.cancelAll()}
}
