package cn.szu.badminton.remote.cloud

import org.json.JSONArray
import org.json.JSONObject
import java.time.*

/** 只投影服务端事实；指令已排队不等于Windows已启动。 */
object PlatformProjection {
    val china: ZoneId = ZoneId.of("Asia/Shanghai")
    val active = setOf("queued", "claimed", "running", "waiting_login", "stop_requested", "needs_review")
    fun withConnection(snapshot:JSONObject,authenticated:Boolean,paired:Boolean,hostOnline:Boolean):JSONObject {
        val view=JSONObject(snapshot.toString())
        view.put("authority_ready",authenticated && paired)
        val message=when {
            !authenticated -> "请先登录平台，电脑任务状态尚未同步"
            !paired -> "请配对本人电脑，任务状态尚未同步"
            !hostOnline -> "电脑离线，任务状态待核验"
            else -> null
        }
        if(message!=null) {
            view.put("status",message).put("result_heading",message)
            view.optJSONObject("result")?.put("monitoring",false)
        }
        return view
    }
    fun defaults(): JSONObject = JSONObject().put("operation_mode","scavenge").put("date_choice","明天")
        .put("time_slots",JSONArray(listOf("19:00-20:00","20:00-21:00")))
        .put("monitor_duration_seconds",1800).put("allow_different_courts",true).put("allow_single_fallback",true)
        .put("display_name", "").put("court_groups",JSONObject()
            .put("high",JSONArray("B6,B7,C6,C7,A6,A7,D6,D7".split(',')))
            .put("normal",JSONArray("B3,B5,B1,B2,C3,C5,C1,C2,A3,A5,D3,D5,D1,D2,A1,A2".split(',')))
            .put("low",JSONArray("A4,B4,C4,D4,A8,B8,C8,D8".split(','))).put("excluded",JSONArray()))

    fun snapshot(settings: JSONObject, revision: Int, task: JSONObject?, now: Instant): JSONObject {
        val booking=JSONObject(settings.toString());val groups=booking.optJSONObject("court_groups") ?: defaults().getJSONObject("court_groups")
        booking.remove("court_groups")
        if(!booking.has("date_choice"))booking.put("date_choice","明天")
        val state=task?.optString("state").orEmpty()
        val source=task?.optJSONObject("snapshot") ?: JSONObject()
        val result=source.optJSONObject("result")?.let { JSONObject(it.toString()) }
        val busy=state in active
        if(state in setOf("stopped","completed","failed","needs_review"))result?.put("monitoring",false)
        val label=when(state) {
            "queued"->"等待电脑接收任务"
            "claimed"->"电脑正在准备任务"
            "stop_requested"->"正在停止监测，等待电脑确认"
            "needs_review"->"执行连接中断，订单待核验；未重新派单"
            "stopped"->"监测已停止"
            "failed"->source.optString("status","任务未完成，请查看电脑")
            "waiting_login"->"等待学校重新登录"
            "running","completed"->source.optString("status",if(state=="completed")"任务已结束" else "电脑正在监测")
            else->"尚未启动"
        }
        val records=result?.optJSONArray("records") ?: JSONArray()
        val heading=if(records.length()>0) when {
            (result?.optJSONArray("missing")?.length() ?: 0)>0 -> if(busy && result?.optBoolean("monitoring")==true)"已预约一个时段，继续寻找剩余时段" else "已预约一个时段，监测已停止"
            else->source.optString("status",label)
        } else label
        val today=now.atZone(china).toLocalDate();val target=runCatching { LocalDate.parse(task?.optString("target_date")) }.getOrNull()
            ?: if(booking.optString("date_choice")=="今天")today else today.plusDays(1)
        val slots=(8..21).map { "%02d:00-%02d:00".format(it,it+1) }
        return JSONObject().put("state",state).put("status",label).put("result_heading",heading).put("busy",busy)
            .put("login_status",source.optString("login_status","未检测"))
            .put("result",result ?: JSONObject.NULL).put("logs",source.optJSONArray("logs") ?: JSONArray())
            .put("preferences",JSONObject().put("revision",revision).put("booking",booking).put("groups",groups))
            .put("today",today.toString()).put("tomorrow",today.plusDays(1).toString())
            .put("time_slots",JSONArray(slots)).put("today_time_slots",JSONArray(slots.filter { LocalTime.parse(it.substringBefore('-')).isAfter(now.atZone(china).toLocalTime()) }))
            .put("durations",JSONArray(listOf(900,1800,2700,3600,5400,7200,10800,14400)))
            .put("release_at",target.minusDays(1).atTime(12,30).atZone(china).toOffsetDateTime().toString())
            .put("server_time",now.toString())
    }
}
