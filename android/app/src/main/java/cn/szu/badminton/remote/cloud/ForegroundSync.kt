package cn.szu.badminton.remote.cloud

import org.json.JSONObject
import kotlin.math.min
import kotlin.random.Random

/** 控制台节奏，与学校放场/抢场查询完全无关。 */
class ForegroundCadence(private val jitter:()->Double={Random.nextDouble(-0.15,0.15)}) {
    private var previous="";private var quiet=0;private var failures=0
    fun success(signature:String,busy:Boolean,pairingAvailable:Boolean,pendingPayment:Boolean,waitingPair:Boolean=false):Long {
        failures=0
        quiet=if(signature==previous)min(quiet+1,4) else 0;previous=signature
        return when {
            busy || pendingPayment -> 5000
            pairingAvailable -> 2000
            waitingPair -> listOf(5000L,10000L,15000L)[quiet.coerceAtMost(2)]
            else -> listOf(15000L,30000L,60000L)[quiet.coerceAtMost(2)]
        }
    }
    fun failure():Long {
        val base=listOf(5000L,10000L,20000L,40000L,60000L)[failures.coerceAtMost(4)]
        failures=min(failures+1,5)
        return (base*(1+jitter())).toLong().coerceIn(1000,60000)
    }
    fun reset(){previous="";quiet=0;failures=0}
}

data class ControlView(val settings:JSONObject,val revision:Int,val devices:List<JSONObject>,val selectedDevice:String,
                       val pairing:JSONObject,val task:JSONObject?) {
    fun fingerprint():String {
        fun clean(value:Any?):String=when(value) {
            is JSONObject -> value.keys().asSequence().filter { it !in setOf("server_time","status_checked_at","updated_at","lease_until","last_seen","retry_after") }
                .sorted().joinToString(",","{","}"){it+":"+clean(value.opt(it))}
            is org.json.JSONArray -> (0 until value.length()).joinToString(",","[","]"){clean(value.opt(it))}
            else -> value.toString()
        }
        return "$revision|$selectedDevice|"+devices.joinToString { it.optString("id")+it.optString("label") }+clean(pairing)+clean(task)
    }
}

/** 小元数据每轮核验；大快照仅变化时读取。任何失败均不会清授权或部分提交UI状态。 */
class ControlSnapshotReader(private val api:SupabaseClient,private val now:()->Long=System::currentTimeMillis) {
    private var owner="";private var generation=0
    private var fullAt=Long.MIN_VALUE
    private var settings=PlatformProjection.defaults();private var revision=0;private var devices=emptyList<JSONObject>()
    private var taskStamp="";private var lastTask:JSONObject?=null;private var selected=""
    fun reset(){owner="";generation++;fullAt=Long.MIN_VALUE;settings=PlatformProjection.defaults();revision=0;devices=emptyList();taskStamp="";lastTask=null;selected=""}
    fun invalidate(){generation++;fullAt=Long.MIN_VALUE;taskStamp=""}
    private fun owned(rows:org.json.JSONArray,who:String):List<JSONObject> = (0 until rows.length()).map { index ->
        val row=rows.getJSONObject(index)
        if(!row.has("owner_id"))throw PlatformFailure(0,"invalid_response","平台所有者字段未返回，未展示数据。")
        if(row.optString("owner_id")!=who)throw PlatformFailure(401,"identity_mismatch","平台数据账号不一致，未展示数据。")
        row
    }
    suspend fun read(device:String,force:Boolean=false):ControlView {
        val who=api.ownerId
        if(who.isBlank())throw PlatformFailure(401,"not_authenticated","请先登录平台。")
        if(owner!=who){reset();owner=who}
        val epoch=generation
        val full=force || fullAt==Long.MIN_VALUE || now()-fullAt>=60000
        var cfg=settings;var rev=revision;var list=devices
        if(full) {
            val config=owned(api.rows("platform_configs",mapOf("limit" to "1","select" to "owner_id,revision,settings")),who).firstOrNull()
            cfg=config?.getJSONObject("settings") ?: PlatformProjection.defaults();rev=config?.getInt("revision") ?: 0
            list=owned(api.rows("platform_devices",mapOf("order" to "last_seen.desc","limit" to "50","select" to "id,owner_id,label,last_seen,revoked_at")),who).filter { it.isNull("revoked_at") }
        }
        val target=device.ifBlank { if(list.size==1)list.first().getString("id") else "" }
        val pair=if(target.isBlank())JSONObject() else api.rpc("platform_pairing_state",JSONObject().put("p_device",target))
        if(target.isNotBlank() && (!pair.has("paired") || pair.get("paired") !is Boolean))
            throw PlatformFailure(0,"invalid_response","配对状态尚未核验，请等待重连。")
        var stamp="";var current:JSONObject?=null
        if(pair.optBoolean("paired")) {
            val fields="id,owner_id,device_id,request_id,state,target_date,created_at,deadline,updated_at,lease_until"
            val metadata=owned(api.rows("platform_tasks",mapOf("device_id" to "eq.$target","order" to "created_at.desc","limit" to "20","select" to fields)),who)
            if(metadata.any { it.optString("device_id")!=target })throw PlatformFailure(401,"identity_mismatch","平台设备数据不一致，未展示数据。")
            val row=metadata.firstOrNull { it.optString("state") in PlatformProjection.active } ?: metadata.firstOrNull()
            if(row!=null) {
                stamp=target+"|"+row.optString("id")+"|"+row.optString("state")+"|"+row.optString("updated_at")
                current=if(stamp==taskStamp && target==selected)lastTask else {
                    val found=owned(api.rows("platform_tasks",mapOf("id" to "eq.${row.getString("id")}","limit" to "1","select" to "$fields,snapshot")),who).firstOrNull()
                        ?: throw PlatformFailure(0,"invalid_response","任务状态变化中，请稍后核验。")
                    if(found.optString("device_id")!=target)throw PlatformFailure(401,"identity_mismatch","任务设备不一致，未展示数据。")
                    found
                }
            }
        }
        if(api.ownerId!=who || generation!=epoch)throw PlatformFailure(0,"session_changed","账号或配置已改变，忽略旧同步结果。")
        settings=JSONObject(cfg.toString());revision=rev;devices=list.map { JSONObject(it.toString()) }
        if(full)fullAt=now()
        selected=target;taskStamp=stamp;lastTask=current?.let { JSONObject(it.toString()) }
        return ControlView(JSONObject(settings.toString()),revision,devices,target,pair,lastTask?.let { JSONObject(it.toString()) })
    }
}
