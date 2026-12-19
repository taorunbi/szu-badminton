package cn.szu.badminton.remote

import android.app.Application
import android.net.Uri
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.*
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import okhttp3.*
import org.json.JSONObject
import java.time.OffsetDateTime
import java.util.concurrent.atomic.AtomicBoolean

data class Notice(val message: String,val error: Boolean = false)
data class ScreenState(val connected: Boolean = false,val paired: Boolean = false,val authorized: Boolean = false,
    val pairing: JSONObject = JSONObject(),val snapshot: JSONObject = JSONObject(),val working: Boolean = false,
    val cooldownUntil: Long = 0,val clearCode: Int = 0,val error: String = "",val school: JSONObject? = null)

/** 所有操作复用Windows共享任务；生命周期结束只关闭WebSocket，不调用停止接口。 */
class RemoteModel(application: Application) : AndroidViewModel(application), BookingControls {
    val client = RemoteClient()
    private val vault = DeviceVault(application)
    private val mutable = MutableStateFlow(ScreenState())
    val state = mutable.asStateFlow()
    val notices = Channel<Notice>(Channel.BUFFERED)
    var address = vault.url; private set
    private var socket: WebSocket? = null
    private var reconnect: Job? = null
    private var foreground = false
    private var verifier = ""
    private var oauthState = ""
    private var oauthUntil = 0L
    private val commandLock = AtomicBoolean(false)
    var trusted = false; private set
    var expires = 0L; private set
    var serverOffset = 0L; private set
    init {
        runCatching { if(address.isNotBlank()) client.base=Protocol.baseUrl(address) }
        vault.load()?.let { value -> client.identity=value.optString("identity");client.session=value.optString("session");trusted=true;expires=value.optLong("expires") }
        update { it.copy(authorized=client.identity.isNotBlank()) }
    }
    private fun update(block:(ScreenState)->ScreenState) { mutable.value=block(mutable.value) }
    private suspend fun notice(message:String,error:Boolean=false) { notices.send(Notice(message,error)) }
    private fun persist() { vault.save(if(trusted) JSONObject().put("url",client.base).put("identity",client.identity).put("session",client.session).put("expires",expires) else null) }
    fun authorizationUrl(raw:String): String? = try {
        val value=Protocol.baseUrl(raw) ?: throw IllegalArgumentException("固定域名无效")
        if(value!=client.base) { client.session="";client.identity="";trusted=false;persist(); socket?.cancel() }
        client.base=value;address=value;vault.url=value
        verifier=Protocol.nonce();oauthState=Protocol.nonce();oauthUntil=System.currentTimeMillis()+300000
        Uri.parse("$value/mobile/authorize").buildUpon().appendQueryParameter("challenge",Protocol.challenge(verifier)).appendQueryParameter("state",oauthState).build().toString()
    } catch(_:Exception) { update { it.copy(error="请输入电脑展示的固定 ngrok HTTPS 根地址") };null }
    fun oauthResult(uri:Uri) {
        if(uri.scheme!="szu-badminton" || uri.host!="oauth" || uri.path!="/callback") return
        val code=uri.getQueryParameter("code")
        if(verifier.isBlank() || oauthState.isBlank() || System.currentTimeMillis()>oauthUntil || uri.getQueryParameter("state")!=oauthState || code.isNullOrBlank()) {
            update { it.copy(error="授权流程已过期，请重新进行浏览器认证") };return
        }
        val proof=verifier;verifier="";oauthState=""
        command {
            val value=client.call("/native/exchange",JSONObject().put("code",code).put("verifier",proof))
            client.identity=value.getString("access_token");update { it.copy(authorized=true,error="") };persist();connect()
            notice("本人身份认证完成，请完成设备配对")
        }
    }
    fun foreground(value:Boolean) {
        foreground=value
        if(value) connect() else { reconnect?.cancel();socket?.close(1000,"background");socket=null;update { it.copy(connected=false) } }
    }
    private fun connect() {
        if(!foreground || client.identity.isBlank() || client.base.isBlank()) return
        reconnect?.cancel();socket?.cancel()
        socket=client.http.newWebSocket(client.request("/native/events").build(),object:WebSocketListener() {
            override fun onMessage(webSocket:WebSocket,text:String) {
                val value=runCatching { JSONObject(text) }.getOrNull() ?: return
                viewModelScope.launch(Dispatchers.Main) {
                    if(socket!==webSocket) return@launch
                    val snap=value.optJSONObject("snapshot") ?: state.value.snapshot
                    if(value.optBoolean("paired"))cn.szu.badminton.remote.local.ExecutionInterlock(getApplication()).observeLegacy(snap)
                    value.optJSONObject("pairing")?.optDouble("server_time")?.takeIf { it.isFinite() && it>0 }?.let { serverOffset=(it*1000).toLong()-System.currentTimeMillis() }
                    snap.optString("server_time").takeIf { it.isNotBlank() }?.let { iso -> runCatching { serverOffset=OffsetDateTime.parse(iso).toInstant().toEpochMilli()-System.currentTimeMillis() } }
                    update { it.copy(connected=true,paired=value.optBoolean("paired"),pairing=value.optJSONObject("pairing") ?: JSONObject(),snapshot=snap,error="") }
                }
            }
            override fun onFailure(ws:WebSocket,t:Throwable,response:Response?) { disconnected(ws,response?.code ?: 0) }
            override fun onClosed(ws:WebSocket,code:Int,reason:String) { disconnected(ws,code) }
            override fun onClosing(ws:WebSocket,code:Int,reason:String) { ws.close(code,"");disconnected(ws,code) }
        })
    }
    private fun disconnected(ws:WebSocket,code:Int) { viewModelScope.launch(Dispatchers.Main) {
        if(socket!==ws) return@launch
        socket=null;update { it.copy(connected=false,error=if(code==4401) "设备授权已过期或已撤销，请重新配对" else "连接已断开，正在重连；电脑任务状态暂未同步") }
        if(code==4401) { client.session="";trusted=false;persist();update { it.copy(paired=false) } }
        if(code==401 || code==403) { update { it.copy(authorized=false,error="入口身份认证已失效，请重新进行浏览器认证") };return@launch }
        reconnect?.cancel();reconnect=viewModelScope.launch { delay(4000);connect() }
    } }
    fun pair(code:String,trust:Boolean) = command {
        if(!Protocol.canPair(state.value.pairing.optBoolean("available"),state.value.pairing.optLong("expires"),state.value.cooldownUntil/1000,System.currentTimeMillis()/1000)) return@command
        try {
            val value=client.call("/native/pair",JSONObject().put("code",code).put("trust",trust).put("name",android.os.Build.MODEL.take(40)))
            client.session=value.getString("device_token");client.identity=value.getString("access_token");trusted=value.optBoolean("trusted");expires=value.optLong("expires")
            persist();update { it.copy(paired=true,clearCode=it.clearCode+1,error="") };connect();notice("设备配对成功")
        } catch(e:RemoteFailure) {
            update { it.copy(clearCode=it.clearCode+if(e.reason=="invalid_code") 1 else 0,cooldownUntil=System.currentTimeMillis()+e.retry*1000L,error=e.message.orEmpty()) };notice(e.message.orEmpty(),true)
        }
    }
    private fun command(block:suspend()->Unit) {
        if(!commandLock.compareAndSet(false,true)) return
        update { it.copy(working=true) }
        viewModelScope.launch {
            try { block() } catch(e:CancellationException) { throw e } catch(e:Exception) { update { it.copy(error=e.message ?: "操作未完成，请核对真实状态") };notice(state.value.error,true) }
            finally { commandLock.set(false);update { it.copy(working=false) } }
        }
    }
    private fun revision()=state.value.snapshot.optJSONObject("preferences")?.optInt("revision") ?: 0
    private suspend fun refresh() {
        val snap=client.call("/native/state")
        cn.szu.badminton.remote.local.ExecutionInterlock(getApplication()).observeLegacy(snap)
        runCatching { serverOffset=OffsetDateTime.parse(snap.getString("server_time")).toInstant().toEpochMilli()-System.currentTimeMillis() }
        update { it.copy(snapshot=snap) }
    }
    override suspend fun saveAwait(booking:JSONObject,expectedRevision:Int):Boolean {
        if(!commandLock.compareAndSet(false,true)) return false
        update { it.copy(working=true) }
        return try {
            client.call("/native/config",JSONObject().put("booking",booking).put("revision",expectedRevision));refresh()
            update { it.copy(error="") };true
        } catch(e:CancellationException) { throw e } catch(e:Exception) {
            runCatching { refresh() }
            update { it.copy(error=e.message ?: "配置保存未确认，请重新核对并保存") };notice(state.value.error,true);false
        } finally { commandLock.set(false);update { it.copy(working=false) } }
    }
    override fun move(court:String,group:String,index:Int) = command { client.call("/native/court",JSONObject().put("court",court).put("group",group).put("index",index).put("revision",revision()));refresh();notice("场地顺序已更新") }
    override fun start(expectedRevision:Int) = command {
        val guard=cn.szu.badminton.remote.local.ExecutionInterlock(getApplication());guard.requireLocalIdle();guard.requireRemoteIdle();guard.remoteRequested("legacy")
        val r=try {client.call("/native/start",JSONObject().put("revision",expectedRevision))}catch(e:RemoteFailure){guard.remoteRejected("legacy");throw e}
        refresh();notice(r.optString("message"))
    }
    override fun stop() = command { val r=client.call("/native/stop",JSONObject());refresh();notice(r.optString("message")) }
    override fun payment(id:String) = command { val r=client.call("/native/payment",JSONObject().put("order_id",id));refresh();notice(r.optString("message")) }
    override fun decide(id:String,answer:Boolean) = command { client.call("/native/decision",JSONObject().put("order_id",id).put("answer",answer));refresh() }
    fun logout() = command {
        val finish=client.detachLogout()
        trusted=false;expires=0;persist();reconnect?.cancel();socket?.cancel();socket=null
        verifier="";oauthState="";oauthUntil=0
        update { ScreenState(working=true,error="本机已退出，正在确认服务端撤销。") }
        val confirmed=finish()
        val message=if(confirmed)"本机已退出，服务端撤销已确认；电脑已接收的任务保留。" else "本机已退出；服务端撤销未确认，可在电脑端撤销该手机授权。"
        update { ScreenState(working=true,error=if(confirmed)"" else message) };notice(message,!confirmed)
    }
    fun beginSchool() = command {
        val frame=client.call("/native/school/begin",JSONObject());update { it.copy(school=frame) }
    }
    suspend fun schoolAction(data:JSONObject) { client.call("/native/school/action",data) }
    suspend fun schoolFrame():JSONObject = client.call("/native/school/frame",JSONObject()).also { frame -> update { it.copy(school=frame) } }
    suspend fun schoolStatus():JSONObject = client.call("/native/school/status",JSONObject()).also { frame -> if(frame.optString("state")=="authenticated") update { it.copy(school=frame) } }
    fun closeSchool() { update { it.copy(school=null) };viewModelScope.launch { runCatching { client.call("/native/school/close",JSONObject()) } } }
    override fun onCleared() { reconnect?.cancel();socket?.cancel();client.http.dispatcher.cancelAll();super.onCleared() }
}
