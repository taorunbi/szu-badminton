package cn.szu.badminton.remote.cloud

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import cn.szu.badminton.remote.*
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject
import java.time.Instant
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean

/** 手机只发受授权的控制指令；页面退出、断线从不发送停止指令。 */
class CloudModel(application:Application):AndroidViewModel(application),BookingControls {
    private val prefs=application.getSharedPreferences("platform-public",0)
    private val vault=DeviceVault(application,"platform-control")
    private val config=runCatching { JSONObject(application.assets.open("platform_public.json").bufferedReader().use { it.readText() }) }.getOrElse { JSONObject() }
    private var client:SupabaseClient?=runCatching { SupabaseClient(config.getString("url"),config.getString("publishable_key")) }.getOrNull()
    private val mutable=MutableStateFlow(ScreenState())
    val state=mutable.asStateFlow()
    val notices=Channel<Notice>(Channel.BUFFERED)
    private val sync=Mutex();private val commandGuard=AtomicBoolean(false)
    private var polling:Job?=null;private var visible=false
    private var modeEnabled=true
    private val wake=Channel<Unit>(Channel.CONFLATED)
    private val cadence=ForegroundCadence()
    private var identityEpoch=0L
    private var recovery:TrustedControlSession?=null
    private var reader:ControlSnapshotReader?=null
    private var hostOnline=false
    private val network=application.getSystemService(android.content.Context.CONNECTIVITY_SERVICE) as? android.net.ConnectivityManager
    private val networkCallback=object:android.net.ConnectivityManager.NetworkCallback() {
        override fun onAvailable(value:android.net.Network) { viewModelScope.launch { wake.trySend(Unit);startPolling() } }
        override fun onLost(value:android.net.Network) { viewModelScope.launch {
            if(visible && modeEnabled && (recovery?.hasSaved==true || client?.ownerId?.isNotBlank()==true))update { it.copy(connected=false,error=connectionPending()) }
        } }
    }
    var devices by androidx.compose.runtime.mutableStateOf<List<JSONObject>>(emptyList());private set
    var deviceId by androidx.compose.runtime.mutableStateOf(prefs.getString("device","").orEmpty());private set
    var email by androidx.compose.runtime.mutableStateOf("");private set
    var trusted by androidx.compose.runtime.mutableStateOf(false);private set
    var expires=0L;private set
    private var controlId=""
    private var settings=PlatformProjection.defaults();private var revision=0
    private var task:JSONObject?=null
    private var pendingRequest:JSONObject?=null
    val serverOffset:Long get()=client?.serverOffset ?: 0
    val deviceOnline:Boolean get()=hostOnline

    init {
        vault.url=config.optString("url")
        client?.let { api ->
            recovery=TrustedControlSession(api,object:ControlStore {
                override fun load()=vault.load(checkExpiry=false)
                override fun save(value:JSONObject?)=vault.save(value)
            })
            reader=ControlSnapshotReader(api)
        }
        recovery?.metadata()?.let { saved ->
            deviceId=saved.optString("device");controlId=saved.optString("control")
            email=saved.optString("email");expires=saved.optLong("expires");trusted=true
        }
        mutable.value=ScreenState(snapshot=project())
        runCatching { network?.registerDefaultNetworkCallback(networkCallback) }
    }
    private fun project(paired:Boolean=state.value.paired):JSONObject {
        val value=PlatformProjection.withConnection(
        PlatformProjection.snapshot(settings,revision,task,Instant.ofEpochMilli(System.currentTimeMillis()+serverOffset)),
        client?.ownerId?.isNotBlank()==true,paired,deviceOnline)
        if(client?.ownerId.isNullOrBlank() && recovery?.hasSaved==true)value.put("status","正在恢复授权，电脑任务状态待同步").put("result_heading","正在恢复授权，电脑任务状态待同步")
        return value
    }
    private fun update(block:(ScreenState)->ScreenState) { mutable.value=block(mutable.value) }
    private fun connectionPending()=if(recovery?.hasSaved==true)"连接未完成；本机加密授权已保留，恢复网络后继续同步。" else "连接未完成；等待网络恢复后核验电脑状态。"
    private suspend fun notice(text:String,error:Boolean=false) { notices.send(Notice(text,error)) }
    fun foreground(value:Boolean) { visible=value;if(value){cadence.reset();wake.trySend(Unit);startPolling()} else stopPolling() }
    fun modeEnabled(value:Boolean) { modeEnabled=value;if(value){wake.trySend(Unit);startPolling()} else stopPolling() }
    private fun stopPolling(){polling?.cancel();polling=null;update { it.copy(connected=false) }}
    fun refreshNow() { reader?.invalidate();cadence.reset();wake.trySend(Unit);startPolling() }
    private fun startPolling() {
        if(!visible || !modeEnabled || (client?.ownerId.isNullOrBlank() && recovery?.hasSaved!=true) || polling?.isActive==true)return
        polling=viewModelScope.launch {
            while(isActive && visible && modeEnabled) {
                val epoch=identityEpoch
                val interval=try {
                    if(client?.ownerId.isNullOrBlank() && recovery?.hasSaved==true) {
                        val restored=recovery!!.restore()
                        if(epoch!=identityEpoch)break
                        if(restored==null){trusted=false;controlId="";expires=0;email="";task=null;reader?.reset();update { it.copy(authorized=false,paired=false,error="信任授权已到期，请重新登录配对。",snapshot=project(false)) };break}
                        deviceId=restored.optString("device");controlId=restored.optString("control");email=restored.optString("email");expires=restored.optLong("expires")
                    }
                    val view=refresh() ?: break
                    val pending=task?.optJSONObject("snapshot")?.optJSONObject("result")?.optJSONArray("records")?.let { rows ->
                        (0 until rows.length()).any { i -> rows.optJSONObject(i)?.optString("status").orEmpty().let { s -> listOf("未支付","待支付","支付状态同步中").any { it in s } } }
                    } ?: false
                    cadence.success(view.fingerprint(),task?.optString("state") in PlatformProjection.active,
                        view.pairing.optBoolean("available") && !view.pairing.optBoolean("paired"),pending,
                        deviceId.isNotBlank() && !view.pairing.optBoolean("paired"))
                }
                catch(e:CancellationException){throw e}
                catch(e:Exception){
                    if(epoch!=identityEpoch)break
                    if(recovery?.rejectOnlyIfDefinitive(e)==true) {
                        trusted=false;controlId="";task=null;hostOnline=false;reader?.reset()
                        val authorised=client?.ownerId?.isNotBlank()==true
                        if(!authorised){email="";devices=emptyList();settings=PlatformProjection.defaults();revision=0}
                        update { it.copy(connected=false,authorized=authorised,paired=false,snapshot=project(false),error="授权已明确失效，请重新登录或配对。") }
                        break
                    }
                    update { it.copy(connected=false,error=connectionPending()) }
                    cadence.failure()
                }
                withTimeoutOrNull(interval){wake.receive()}
            }
        }
    }
    private fun command(block:suspend()->Unit) {
        if(!commandGuard.compareAndSet(false,true))return
        update { it.copy(working=true,error="") }
        viewModelScope.launch {
            try { block() }
            catch(e:CancellationException){throw e}
            catch(e:Exception){ rejectAuthorization(e);val message=e.message ?: "操作未完成，请核验真实状态";update { it.copy(error=message) };notice(message,true) }
            finally { commandGuard.set(false);update { it.copy(working=false) } }
        }
    }
    private fun rejectAuthorization(error:Throwable) {
        if(recovery?.rejectOnlyIfDefinitive(error)!=true)return
        identityEpoch++;stopPolling();reader?.reset();task=null;pendingRequest=null;trusted=false;controlId="";expires=0;hostOnline=false
        val authorized=client?.ownerId?.isNotBlank()==true
        if(!authorized){email="";devices=emptyList();settings=PlatformProjection.defaults();revision=0}
        update { it.copy(authorized=authorized,paired=false,snapshot=project(false)) }
    }
    fun login(address:String,password:String)=command {
        val api=client ?: throw IllegalStateException("平台公共配置未装入 APK")
        stopPolling();identityEpoch++;recovery?.forgetTrust();reader?.reset()
        task=null;devices=emptyList();settings=PlatformProjection.defaults();revision=0;hostOnline=false;trusted=false;controlId="";expires=0;email="";pendingRequest=null
        update { it.copy(authorized=false,paired=false,snapshot=project(false)) }
        api.signIn(address.trim(),password);api.rpc("platform_join",JSONObject());email=address.trim()
        trusted=false;refresh(force=true);startPolling();notice("平台登录成功，请选择本人电脑并配对")
    }
    fun register(address:String,password:String)=command {
        notice((client ?: throw IllegalStateException("平台公共配置未装入 APK")).signUp(address.trim(),password))
    }
    fun selectDevice(id:String)=command {
        require(devices.any { it.optString("id")==id }) { "请选择本人电脑" }
        if(id==deviceId){refresh(force=true);startPolling();return@command}
        identityEpoch++;recovery?.forgetTrust();reader?.invalidate()
        deviceId=id;prefs.edit().putString("device",id).apply();task=null;pendingRequest=null
        trusted=false;controlId="";hostOnline=false;refresh(force=true);startPolling()
    }
    suspend fun refresh(force:Boolean=false):ControlView?=sync.withLock {
        val api=client ?: return@withLock null
        if(api.ownerId.isBlank())return@withLock null
        val epoch=identityEpoch
        val view=reader!!.read(deviceId,force)
        if(epoch!=identityEpoch)return@withLock null
        val pairing=view.pairing
        val paired=if(view.selectedDevice.isBlank())false else recovery!!.confirmPairing(pairing)
        settings=view.settings;revision=view.revision;devices=view.devices
        deviceId=view.selectedDevice;prefs.edit().putString("device",deviceId).apply()
        hostOnline=deviceId.isNotBlank() && pairing.optString("reason") !in listOf("offline","revoked","forbidden")
        task=view.task
        cn.szu.badminton.remote.local.ExecutionInterlock(getApplication()).observeRemote(task)
        if(paired) {
            trusted=pairing.optBoolean("trusted");expires=pairing.optLong("session_expires")
            pendingRequest?.let { pending ->
                if(task?.optString("request_id")==pending.optString("p_request"))pendingRequest=null
            }
            persistTrusted()
        } else { task=null;trusted=false;controlId="";expires=0 }
        update { it.copy(connected=true,authorized=true,paired=paired,pairing=pairing,snapshot=project(paired),error=if(recovery?.persistenceWarning==true)"加密授权暂未保存成功，请保持应用打开或稍后重试。" else "",
            cooldownUntil=maxOf(it.cooldownUntil,System.currentTimeMillis()+pairing.optInt("retry_after")*1000L)) }
        view
    }
    private fun persistTrusted() {
        if(trusted && client?.ownerId?.isNotBlank()==true && recovery?.hasSaved!=true)
            recovery!!.remember(JSONObject().put("url",vault.url).put("expires",expires).put("device",deviceId).put("control",controlId).put("email",email).put("server_offset",serverOffset))
    }
    fun pair(code:String,trust:Boolean)=command {
        if(!state.value.pairing.optBoolean("available") || System.currentTimeMillis()<state.value.cooldownUntil)
            throw IllegalStateException("请先在电脑端生成有效配对码")
        val response=client!!.rpc("platform_pair_device",JSONObject().put("p_device",deviceId).put("p_code",code)
            .put("p_trust",trust).put("p_label",android.os.Build.MODEL.take(40)))
        if(!response.optBoolean("ok")) {
            val invalid=response.optString("reason")=="invalid_code"
            val message=response.optString("message","配对未完成，请重试")
            update { it.copy(clearCode=it.clearCode+if(invalid)1 else 0,error=message,
                cooldownUntil=System.currentTimeMillis()+response.optInt("retry_after")*1000L) };notice(message,true)
            return@command
        }
        trusted=response.optBoolean("trusted");expires=response.optLong("expires");controlId=response.optString("control_id")
        update { it.copy(clearCode=it.clearCode+1) };persistTrusted();reader?.invalidate();refresh(force=true);wake.trySend(Unit);notice("设备配对成功")
    }
    fun logout()=command {
        identityEpoch++;stopPolling()
        val neededControl=state.value.paired || trusted
        val id=controlId.takeIf { it.isNotBlank() }
        val finish=recovery?.beginLogout(id)
        reader?.reset();hostOnline=false
        trusted=false;email="";task=null;controlId="";pendingRequest=null;settings=PlatformProjection.defaults();revision=0
        devices=emptyList();deviceId="";prefs.edit().remove("device").apply()
        update { ScreenState(snapshot=project(),working=true,error="本机已退出，正在确认服务端撤销。") }
        val result=try { withTimeoutOrNull(8000){finish?.invoke()} } catch(e:CancellationException){throw e} catch(_:Exception){null}
        val confirmed=result?.serverConfirmed==true && (!neededControl || id!=null)
        val message=if(confirmed)"本机已退出，服务端撤销已确认；电脑已接收的任务保留。" else "本机已退出；服务端撤销未确认，可在电脑端撤销该手机授权。"
        update { it.copy(error=if(confirmed)"" else message) };notice(message,!confirmed)
    }
    override suspend fun saveAwait(booking:JSONObject,expectedRevision:Int):Boolean {
        if(!commandGuard.compareAndSet(false,true))return false
        update { it.copy(working=true) }
        return try {
            require(state.value.paired) { "请先配对本人电脑" }
            require(expectedRevision==revision) { "设置已被其他设备更新，请恢复最新设置" }
            require(task?.optString("state") !in PlatformProjection.active) { "任务运行中，预约配置已锁定" }
            val value=JSONObject(booking.toString()).put("court_groups",settings.getJSONObject("court_groups"))
            val saved=client!!.rpc("platform_save_config",JSONObject().put("p_settings",value).put("p_revision",revision))
            settings=saved.getJSONObject("settings");revision=saved.getInt("revision");reader?.invalidate();wake.trySend(Unit);update { it.copy(snapshot=project(),error="") };true
        } catch(e:Exception) { if(e is CancellationException)throw e;rejectAuthorization(e);update { it.copy(error=e.message.orEmpty()) };notice(e.message ?: "设置保存结果待核验",true);false }
        finally { commandGuard.set(false);update { it.copy(working=false) } }
    }
    override fun move(court:String,group:String,index:Int)=command {
        require(state.value.paired) { "请先配对本人电脑" }
        val next=JSONObject(settings.toString());val groups=next.getJSONObject("court_groups")
        require(group in listOf("high","normal","low","excluded") && Regex("[ABCD][1-8]").matches(court))
        var previous=""
        listOf("high","normal","low","excluded").forEach { key ->
            val old=groups.getJSONArray(key);val values=(0 until old.length()).map { old.getString(it) }
            if(court in values)previous=key
            groups.put(key,JSONArray(values.filter { it!=court }))
        }
        val values=groups.getJSONArray(group).let { a -> (0 until a.length()).map { a.getString(it) }.toMutableList() }
        values.add(index.coerceIn(0,values.size),court);groups.put(group,JSONArray(values))
        val saved=client!!.rpc("platform_save_config",JSONObject().put("p_settings",next).put("p_revision",revision))
        settings=saved.getJSONObject("settings");revision=saved.getInt("revision");update { it.copy(snapshot=project()) }
        reader?.invalidate();wake.trySend(Unit)
        notice(if(previous==group)"场地顺序已更新，等待电脑同步" else "场地分组已更新，等待电脑同步")
    }
    override fun start(expectedRevision:Int)=command {
        cn.szu.badminton.remote.local.ExecutionInterlock(getApplication()).requireLocalIdle()
        refresh(force=true)
        require(state.value.paired && deviceOnline) { "本人电脑未在线或未配对，任务未启动" }
        require(expectedRevision==revision) { "配置已变化，请重新预览" }
        require(pendingRequest==null && task?.optString("state") !in PlatformProjection.active) { "已有任务或提交结果待核验，请勿重复启动" }
        val now=Instant.ofEpochMilli(System.currentTimeMillis()+serverOffset).atZone(PlatformProjection.china).toLocalDate()
        val target=if(settings.optString("date_choice")=="今天")now else now.plusDays(1)
        val payload=JSONObject().put("p_request",UUID.randomUUID().toString()).put("p_mode","windows")
            .put("p_device",deviceId).put("p_date",target.toString()).put("p_settings",JSONObject(settings.toString()))
        cn.szu.badminton.remote.local.ExecutionInterlock(getApplication()).requireLocalIdle()
        pendingRequest=payload
        cn.szu.badminton.remote.local.ExecutionInterlock(getApplication()).remoteRequested(payload.getString("p_request"))
        try { task=client!!.rpc("platform_create_task",payload);pendingRequest=null;reader?.invalidate();wake.trySend(Unit);update { it.copy(snapshot=project()) };notice("指令已发送，等待电脑确认启动") }
        catch(e:PlatformUnknown) { update { it.copy(error="启动结果待核验；请保持连接，不要重复启动") };refresh();throw e }
        catch(e:Exception) { pendingRequest=null;cn.szu.badminton.remote.local.ExecutionInterlock(getApplication()).remoteRejected(payload.getString("p_request"));throw e }
    }
    override fun stop()=command {
        val id=task?.optString("id").orEmpty()
        if(id.isBlank() || task?.optString("state") !in PlatformProjection.active) { notice("当前没有需要停止的任务");return@command }
        task=client!!.rpc("platform_request_stop",JSONObject().put("p_task",id));update { it.copy(snapshot=project()) }
        reader?.invalidate();wake.trySend(Unit)
        notice(if(task?.optString("state")=="stopped")"监测已停止" else "正在停止监测，等待电脑确认")
    }
    override fun payment(id:String)=command { refresh(force=true);notice("已刷新电脑最后核验状态；实时学校核验请在电脑控制台执行") }
    override fun decide(id:String,answer:Boolean)=command { notice("重新抢场的确认请在电脑控制台操作；15秒不选择默认为否") }
    override fun acknowledgeReview()=command {
        val current=task;val id=current?.optString("id").orEmpty()
        if(id.isBlank() || current?.optString("state")!="needs_review") { notice("当前没有待人工核验的远控任务");return@command }
        task=client!!.rpc("platform_acknowledge_review",JSONObject().put("p_task",id))
        cn.szu.badminton.remote.local.ExecutionInterlock(getApplication()).observeRemote(task)
        reader?.invalidate();wake.trySend(Unit);update { it.copy(snapshot=project()) }
        notice("已确认解除待核验状态；学校已有订单保留")
    }
    override fun onCleared() { polling?.cancel();runCatching{network?.unregisterNetworkCallback(networkCallback)};client?.close();super.onCleared() }
}
