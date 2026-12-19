package cn.szu.badminton.remote.local

import android.annotation.SuppressLint
import android.app.Application
import android.app.NotificationManager
import android.content.Intent
import android.webkit.*
import cn.szu.badminton.remote.*
import cn.szu.badminton.remote.cloud.PlatformProjection
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.time.*
import java.util.UUID
import kotlin.coroutines.resume

@SuppressLint("SetJavaScriptEnabled")
class LocalRuntime private constructor(private val app:Application):BookingControls {
    companion object {
        @Volatile private var instance:LocalRuntime?=null
        fun get(app:Application)=instance ?: synchronized(this){instance ?: LocalRuntime(app).also {instance=it}}
        fun peek()=instance
    }
    private val scope=CoroutineScope(SupervisorJob()+Dispatchers.Main.immediate)
    private val prefs=app.getSharedPreferences("local-booking",0)
    private var settings=runCatching{JSONObject(prefs.getString("settings",null) ?: "")}.getOrElse{PlatformProjection.defaults()}
    private var revision=prefs.getInt("revision",0)
    private val vault=DeviceVault(app,"local-execution").apply {url="https://ehall.szu.edu.cn"}
    private var stored=""
    private var execution:NativeExecution?=runCatching {vault.load(false)?.optJSONObject("execution")?.let(NativeExecution::from)}.getOrNull()
    private val unreadable=execution==null && app.getSharedPreferences("local-execution",0).contains("sealed")
    private var engine:LocalBookingEngine?=null;private var job:Job?=null;private var payments:Job?=null
    private var manualCheck:Job?=null
    private var host:LocalBookingService?=null;private var loginCheck:Job?=null
    private var browserDead=false
    private var login="未检测";private var standalone="手机本机抢场 · 尚未启动"
    private var syncNotice="当前没有后台订单同步"
    var serviceRunning=false;private set
    var starting=false;private set
    private var ending=false
    val hasUnresolved:Boolean get()=unreadable || execution?.pending!=null || execution?.records?.values?.any {!it.confirmed}==true
    var foreground=false
    private var localError=""
    private var forcedPhase:String?=null;private var forcedMessage:String?=null
    private val mutable=MutableStateFlow(ScreenState())
    val state=mutable.asStateFlow();val notices=Channel<Notice>(Channel.BUFFERED)
    private val alerts=mutableSetOf<String>()
    internal var gatewayOverride:NativeGateway?=null // 仅供模块内隔离ART测试注入，无导出接口或用户入口。
    private val gateway by lazy {NativeSchoolGateway(app,{browser},{login=="已登录"},{login="未登录";emit()})}
    val serverOffset:Long get()=if(gatewayOverride==null)gateway.serverOffset else 0
    private val clock=object:NativeClock {override fun now()=System.currentTimeMillis()+serverOffset;override suspend fun pause(ms:Long){delay(ms)}}
    private var browserInstance:WebView?=null
    private fun createLoginBrowser():WebView=WebView(app).apply {
        settings.javaScriptEnabled=true;settings.domStorageEnabled=true;settings.allowFileAccess=false;settings.allowContentAccess=false
        settings.mixedContentMode=WebSettings.MIXED_CONTENT_NEVER_ALLOW;CookieManager.getInstance().setAcceptCookie(true)
        webViewClient=object:WebViewClient(){
            override fun shouldOverrideUrlLoading(view:WebView,request:WebResourceRequest)=request.isForMainFrame && !LocalSchoolProtocol.allowed(request.url.toString())
            override fun onPageFinished(view:WebView,url:String) {
                loginCheck?.cancel()
                if(url.contains("authserver")){login="未登录";emit();return}
                if(url.startsWith("https://ehall.szu.edu.cn/qljfwapp/sys/lwSzuCgyy/"))loginCheck=scope.launch {
                    repeat(20){
                        if(view.url?.startsWith("https://ehall.szu.edu.cn/qljfwapp/sys/lwSzuCgyy/")!=true)return@launch
                        val loaded=withTimeoutOrNull(4000){suspendCancellableCoroutine<Boolean>{c->view.evaluateJavascript("!!document.body && !document.querySelector('input[type=password]') && /场馆预约|我的预约/.test(document.body.innerText)"){if(c.isActive)c.resume(it=="true")}}}==true
                        if(loaded){login="已登录";CookieManager.getInstance().flush();emit();notices.trySend(Notice("学校登录已核验，正在返回抢场平台"));return@launch}
                        delay(500)
                    }
                    login="检测中";emit()
                }
            }
            override fun onReceivedSslError(view:WebView,handler:SslErrorHandler,error:android.net.http.SslError){handler.cancel();login="登录失败";standalone="学校证书校验失败，未继续访问";emit()}
            override fun onRenderProcessGone(view:WebView,detail:RenderProcessGoneDetail):Boolean {
                browserDead=true;login="未登录";(view.parent as? android.view.ViewGroup)?.removeView(view);view.destroy()
                if(browserInstance===view)browserInstance=null
                endBackground("学校浏览器已中断，请重新打开学校登录页并核验订单");return true
            }
        }
    }
    val browser:WebView
        get() {
            val current=browserInstance
            if(current!=null && !browserDead)return current
            browserDead=false
            return createLoginBrowser().also {browserInstance=it}
        }
    init {
        if(unreadable)standalone="本机加密执行记录暂不可读，请先核验学校订单，未启动新任务"
        execution?.let {s->
            if(s.phase !in listOf("completed","stopped","expired","quota","failed")){s.phase="interrupted";s.message="上次本机任务已中断，需手动恢复并核验学校订单"}
        }
        ExecutionInterlock(app).observeLocal(hasUnresolved)
        emit()
    }
    private fun activeGateway()=gatewayOverride ?: gateway
    private fun toast(text:String,error:Boolean=false){notices.trySend(Notice(text,error))}
    private fun store(s:NativeExecution) {
        if(s!==execution)throw CancellationException("旧任务回执已忽略")
        forcedPhase?.let {s.phase=it;s.message=forcedMessage.orEmpty();s.monitoring=false}
        val value=JSONObject().put("url",vault.url).put("execution",s.json());val raw=value.toString()
        if(raw!=stored){vault.save(value);stored=raw}
        ExecutionInterlock(app).observeLocal(hasUnresolved)
        emit()
    }
    private fun emit() {
        val s=execution;val rows=s?.records?.values.orEmpty().toList()
        val confirmed=rows.filter {it.confirmed && !NativeSchoolProtocol.inactive(it.status)}.map {it.slot}.toSet()
        val missing=s?.task?.slots?.filter {it !in confirmed}.orEmpty()
        val busy=starting || job!=null || s?.monitoring==true
        val heading=if(s==null)standalone else NativePresentation.heading(s,busy)
        val result=if(s==null)null else JSONObject().put("records",JSONArray(rows.map {it.json()})).put("participation_records",JSONArray(s.companions.map {it.json()}))
            .put("missing",JSONArray(missing)).put("monitoring",s.monitoring).put("missing_reasons",JSONObject().apply {missing.forEach {slot->
                put(slot,s.reasons[slot] ?: if(rows.any {it.slot==slot && !it.confirmed})"订单已创建，待学校核验；暂停重复提交" else if(busy)"尚未预约，继续寻找" else "尚未预约，监测已停止")}})
            .put("monitor_deadline_at",Instant.ofEpochMilli(s.task.deadline).toString())
        val snap=PlatformProjection.snapshot(settings,revision,null,Instant.ofEpochMilli(clock.now()))
            .put("status",s?.let {NativePresentation.status(it,busy)} ?: standalone).put("result_heading",heading).put("login_status",login).put("result",result ?: JSONObject.NULL)
            .put("busy",busy).put("state",s?.phase ?: "idle").put("logs",JSONArray(s?.logs?.toList().orEmpty()))
            .put("start_label",if(s?.phase=="interrupted")"恢复本机任务" else "开始本机抢场")
            .put("execution_mode","local").put("host_active",serviceRunning).put("order_sync_active",payments?.isActive==true)
            .put("local_task_date",s?.task?.date ?: "")
            .put("order_sync_message",if(payments?.isActive==true)syncNotice else "后台核验已停止，显示上次学校核验状态；可手动重新核验")
            .put("payment_checking",manualCheck?.isActive==true)
            .put("payment_verification_available",true)
            .put("query_count",s?.queryCount ?: 0)
            .put("last_query_at",s?.lastQueryAt ?: 0L)
            .put("last_query_ms",s?.queryMs ?: 0L)
        s?.task?.date?.let {date->snap.put("release_at",LocalDate.parse(date).minusDays(1).atTime(12,30).atZone(NativeSchoolProtocol.china).toInstant().toString())}
        mutable.value=ScreenState(connected=true,paired=true,authorized=true,snapshot=snap,error=localError)
        host?.render(snap)
    }
    fun openSchool(){login="检测中";emit();val view=browser;app.startActivity(Intent(app,LocalSchoolActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));view.loadUrl(LocalSchoolProtocol.bookingUrl)}
    override suspend fun saveAwait(booking:JSONObject,expectedRevision:Int):Boolean {
        if(expectedRevision!=revision || starting || job?.isActive==true)return false
        if(execution?.pending!=null){toast("存在待核验提交，请先核验学校订单",true);return false}
        settings=JSONObject(booking.toString()).put("court_groups",settings.getJSONObject("court_groups"));revision++
        prefs.edit().putString("settings",settings.toString()).putInt("revision",revision).commit();emit();return true
    }
    override fun move(court:String,group:String,index:Int) {
        val groups=settings.getJSONObject("court_groups");if(!groups.has(group) || !Regex("[ABCD][1-8]").matches(court))return
        val previous=listOf("high","normal","low","excluded").firstOrNull {key->groups.getJSONArray(key).toString().contains("\"$court\"")}
        listOf("high","normal","low","excluded").forEach {key->val a=groups.getJSONArray(key);groups.put(key,JSONArray((0 until a.length()).map {a.getString(it)}.filter {it!=court}))}
        val a=groups.getJSONArray(group);val values=(0 until a.length()).map {a.getString(it)}.toMutableList();values.add(index.coerceIn(0,values.size),court);groups.put(group,JSONArray(values))
        revision++;prefs.edit().putString("settings",settings.toString()).putInt("revision",revision).commit();emit();toast(if(previous==group)"场地顺序已更新" else "场地分组已更新")
    }
    override fun start(expectedRevision:Int) {
        if(ending || (serviceRunning && host?.acceptingTasks==false)){toast("正在结束上次后台服务，请稍后再开始");return}
        if(starting || job!=null){toast("本机任务正在运行或停止中");return}
        if(expectedRevision!=revision){toast("配置已变化，请重新预览",true);return}
        var prepared=false
        runCatching {
            check(!unreadable){"本机加密执行记录暂不可读，未启动新任务，请先核验学校订单"}
            ExecutionInterlock(app).requireRemoteIdle()
            check((app.getSystemService(NotificationManager::class.java)).areNotificationsEnabled()){"请允许应用通知后启动本机抢场，以便显示后台运行状态"}
            check(settings.optString("display_name").isNotBlank()){"请填写预约人真实姓名"}
            val now=clock.now();val old=execution
            if(old?.pending!=null && old.task.deadline<=now)throw IllegalStateException("上次提交结果仍待核验，请先点击核验学校状态")
            val selected=settings.getJSONArray("time_slots").let {a->(0 until a.length()).map {a.getString(it)}}
            val resume=old!=null && old.phase=="interrupted" && old.task.deadline>now && old.task.slots==selected && old.task.mode==settings.optString("operation_mode")
            if(!resume && hasUnresolved)throw IllegalStateException("上次提交或已创建订单仍待核验，不能启动另一个任务")
            if(!resume) {
                val slots=settings.getJSONArray("time_slots").let {a->(0 until a.length()).map {a.getString(it)}}
                check(slots.size in 1..2 && slots.distinct().size==slots.size){"请选择一个或两个不重复时段"}
                val today=Instant.ofEpochMilli(now).atZone(NativeSchoolProtocol.china).toLocalDate()
                val target=if(settings.optString("date_choice")=="今天")today else today.plusDays(1)
                if(settings.optString("operation_mode")=="release")check(target==today.plusDays(1)){"集中抢场只能预约明天"}
                val duration=settings.optLong("monitor_duration_seconds",1800).coerceIn(900,14400)*1000
                val release=target.minusDays(1).atTime(12,30).atZone(NativeSchoolProtocol.china).toInstant().toEpochMilli()
                val deadline=if(settings.optString("operation_mode")=="release")maxOf(now,release)+duration else now+duration
                check(deadline-now<=LocalBookingService.MAX_LIFETIME-2700000){"请在临近放场时再启动，避免超出Android后台时限"}
                execution=NativeExecution(NativeTask(UUID.randomUUID().toString(),target.toString(),slots,settings.getString("operation_mode"),now,deadline))
            }
            starting=true;prepared=true;localError="";forcedPhase=null;forcedMessage=null;execution!!.phase="starting";execution!!.message="正在启动本机前台服务";store(execution!!)
            manualCheck?.cancel()
            val existingHost=host
            if(serviceRunning && existingHost!=null)serviceAttached(existingHost,execution!!.task.id) else LocalBookingService.launch(app,execution!!.task.id)
            toast("正在启动本机抢场")
            if(login!="已登录" && gatewayOverride==null)openSchool()
        }.onFailure {starting=false;localError=it.message ?: "本机任务未启动";if(prepared)execution?.let {s->s.phase="interrupted";s.message=localError;s.monitoring=false;runCatching{store(s)}};emit();toast(localError,true)}
    }
    internal fun serviceAttached(service:LocalBookingService,id:String) {
        val s=execution
        if(s==null || s.task.id!=id || !starting || s.phase!="starting" || s.task.deadline<=clock.now() || job?.isActive==true){starting=false;service.finishHost();return}
        host=service;serviceRunning=true;starting=false
        payments?.cancel();payments=null
        engine=LocalBookingEngine(s,{settings},activeGateway(),clock,::store,{text->
            // 引擎仅在订单状态变化时发出该日志，避免每轮核验重复催付。
            if(text.endsWith("· 未支付"))toast("$text，请前往企业微信或内部网办事大厅完成支付")
            else if(text.contains("学校核验") || text.contains("额度") || text.contains("登录"))toast(text)
        },{emit()})
        job=scope.launch(start=CoroutineStart.LAZY) {
            try {engine!!.run()}
            catch(e:CancellationException){throw e}
            catch(_:Exception){s.phase="failed";s.message="本机执行中断，订单保留并等待核验";s.monitoring=false;emit()}
            finally {if(job===currentCoroutineContext().job){job=null;starting=false;emit();if(s.records.isEmpty() && s.pending==null)host?.finishHost()}}
        }
        job!!.start()
        payments=scope.launch {
            try {while(serviceRunning){
                if(s.records.isNotEmpty() || s.pending!=null)try {
                    if(s.pending==null && s.records.isNotEmpty())engine?.refreshKnownOrders(5000) else engine?.synchronize(5000)
                    syncNotice="正在与学校同步订单状态";emit()
                    for(r in s.records.values) {
                        if(NativeSchoolProtocol.pending(r.status) && r.deadlineMs!=null && r.deadlineMs!!-clock.now() in 1..600000 && alerts.add(r.id)){toast("${r.slot} ${r.court} · 支付剩余不足10分钟");host?.paymentAlert(r)}
                    }
                    if(job?.isActive!=true && s.pending==null && s.records.values.all {it.confirmed && !NativeSchoolProtocol.pending(it.status)} && (clock.now()>=s.task.deadline || s.records.values.all {NativeSchoolProtocol.inactive(it.status)})){host?.finishHost();break}
                }catch(e:CancellationException){throw e}catch(_:SchoolLoginRequired){login="未登录";syncNotice="学校登录已失效，等待正常重新登录；显示上次状态";emit()}catch(_:Exception){syncNotice="学校订单暂未完成核验，显示上次状态";emit()}
                delay(5000)
            }} finally {if(payments===currentCoroutineContext().job){payments=null;emit()}}
        }
        emit()
    }
    override fun stop(){
        if(starting && host==null)ending=true
        starting=false;engine?.stop();val current=job
        execution?.let {s->s.stoppedByUser=true;s.monitoring=false;s.phase=if(current==null)"stopped" else "stopping";s.message=if(current==null)"监测已停止，已创建订单保留" else "正在停止监测，已创建订单保留";store(s)}
        current?.cancel();if(gatewayOverride==null)gateway.abortRequests();toast(if(current==null)"监测已停止" else "正在停止监测")
    }
    override fun payment(id:String){
        if(execution==null){toast("尚无可核验订单");return}
        if(manualCheck?.isActive==true){toast("正在核验学校状态，请稍候");return}
        manualCheck=scope.launch(start=CoroutineStart.LAZY) {try {
            val e=engine ?: LocalBookingEngine(execution!!,{settings},activeGateway(),clock,::store,{},{emit()}).also {engine=it}
            if(execution!!.pending==null && execution!!.records.isNotEmpty())e.refreshKnownOrders() else e.synchronize()
            val r=execution!!.records[id]
            toast(if(r==null)"学校订单暂未定位，保留待核验状态" else if(r.status=="已支付")"${r.slot} ${r.court} · 学校已确认支付" else "学校当前状态：${r.status}",r?.status!="已支付")
        }catch(e:CancellationException){throw e}catch(_:SchoolLoginRequired){login="未登录";emit();toast("请先重新登录学校系统",true)}catch(_:Exception){toast("学校订单尚未完成核验，保留上次状态",true)}finally{if(manualCheck===currentCoroutineContext().job){manualCheck=null;emit()}}}
        manualCheck!!.start();emit()
    }
    override fun decide(id:String,answer:Boolean){toast("学校取消后的额度返还规则尚未核验，未自动重新提交",true)}
    fun endBackground(reason:String="后台任务及订单同步已停止，学校已创建订单保留"){
        ending=host!=null || serviceRunning || starting
        forcedPhase=if(execution?.pending==null)"stopped" else "needs_review";forcedMessage=reason
        engine?.stop();job?.cancel();payments?.cancel();manualCheck?.cancel();starting=false;serviceRunning=false
        execution?.let {it.monitoring=false;it.message=reason;it.phase=if(it.pending==null)"stopped" else "needs_review";runCatching {store(it)}}
        host?.finishHost();host=null;emit()
    }
    internal fun serviceDetached(service:LocalBookingService,expected:Boolean){if(host!=null && host!==service)return;val unexpected=serviceRunning && !expected;host=null;serviceRunning=false;starting=false;ending=false;if(unexpected){forcedPhase="interrupted";forcedMessage="后台服务已中断，需手动恢复并核验学校订单"};engine?.stop();job?.cancel();payments?.cancel();execution?.let {it.monitoring=false;runCatching {store(it)}};emit()}
}
