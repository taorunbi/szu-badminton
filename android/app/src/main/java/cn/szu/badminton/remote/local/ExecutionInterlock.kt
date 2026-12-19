package cn.szu.badminton.remote.local

import android.content.Context
import org.json.JSONObject

/** 同一APK的本机/远控互斥；学校服务端仍是跨设备权限与额度的最终裁决者。 */
class RemoteReservations(value:JSONObject=JSONObject()) {
    private val entries=JSONObject(value.toString())
    fun request(id:String){entries.put(id,JSONObject().put("seen",false))}
    fun observe(task:JSONObject?) {
        val id=task?.optString("request_id").orEmpty();if(id.isBlank())return
        when(task!!.optString("state")) {
            "queued","claimed","running","waiting_login","stop_requested","needs_review"->entries.put(id,JSONObject().put("seen",true))
            "completed","stopped","failed","expired"->entries.remove(id)
        }
    }
    fun reject(id:String){entries.remove(id)}
    fun seen(id:String)=entries.optJSONObject(id)?.optBoolean("seen")==true
    fun blocked()=entries.length()>0
    fun json()=JSONObject(entries.toString())
}
class ExecutionInterlock(context:Context) {
    companion object {private val lock=Any()}
    private val prefs=context.getSharedPreferences("execution-interlock",0)
    private fun <T> use(action:(RemoteReservations)->T):T=synchronized(lock) {
        val guard=RemoteReservations(runCatching {JSONObject(prefs.getString("requests","{}").orEmpty())}.getOrElse {JSONObject().put("unknown",JSONObject())})
        val old=guard.json().toString();val result=action(guard);val next=guard.json().toString()
        if(old!=next)check(prefs.edit().putString("requests",next).commit()){"无法保存执行互斥状态，未启动新任务"}
        result
    }
    fun remoteOutstanding()=use {it.blocked()}
    fun observeRemote(task:JSONObject?){use {it.observe(task)}}
    fun remoteRequested(id:String){use {it.request(id)}}
    fun remoteRejected(id:String){use {it.reject(id)}}
    fun observeLegacy(snapshot:JSONObject){use {g->if(snapshot.optBoolean("busy"))g.observe(JSONObject().put("request_id","legacy").put("state","running")) else if(g.seen("legacy"))g.observe(JSONObject().put("request_id","legacy").put("state","completed"))}}
    fun observeLocal(unresolved:Boolean){synchronized(lock){prefs.edit().putBoolean("local_unresolved",unresolved).commit()}}
    fun localAlive():Boolean=LocalRuntime.peek()?.let {it.serviceRunning || it.starting || it.hasUnresolved} ?: prefs.getBoolean("local_unresolved",false)
    fun requireRemoteIdle(){check(!remoteOutstanding()){"已有远控任务或状态待确认，请先在远控模式确认停止后再启动本机"}}
    fun requireLocalIdle(){check(!localAlive()){"本机任务或未核验订单仍存在，请先完成核验并结束本机后台服务"}}
}
