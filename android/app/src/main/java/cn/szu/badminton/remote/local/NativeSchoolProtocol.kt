package cn.szu.badminton.remote.local

import org.json.JSONArray
import org.json.JSONObject
import java.time.*

class SchoolLoginRequired:Exception("学校登录已失效，请完成正常登录")
class SchoolUnverified(message:String):Exception(message)
class SchoolNetworkFailure:Exception("学校网络暂不可用，等待恢复")
class SchoolResponse(val status:Int,val text:String,val url:String="https://ehall.szu.edu.cn/",val serverMs:Long?=null) {
    override fun toString()="SchoolResponse(status=$status)"
}
sealed class NativeReceipt {
    data class Accepted(val id:String,val explicitDeadline:Long?=null):NativeReceipt()
    data class Rejected(val message:String,val fatal:Boolean=false,val quota:Boolean=false):NativeReceipt()
    data class Unknown(val message:String="提交结果未知，已暂停新预约并等待核验"):NativeReceipt()
}
data class NativeOrder(val id:String,val date:String,val slot:String,val court:String,var status:String,
                       val role:String,val owner:String,val createdMs:Long?,var deadlineMs:Long?,
                       var confirmed:Boolean=true,val deadlineSource:String="estimated") {
    fun json()=JSONObject().put("order_id",id).put("reservation_date",date).put("time_slot",slot).put("court_name",court)
        .put("status",status).put("role",role).put("owner",owner).put("confirmed",confirmed).put("created_ms",createdMs ?: JSONObject.NULL)
        .put("deadline_ms",deadlineMs ?: JSONObject.NULL).put("payment_deadline",deadlineMs?.let {Instant.ofEpochMilli(it).toString()} ?: JSONObject.NULL)
        .put("payment_deadline_source",deadlineSource)
    companion object {
        fun from(v:JSONObject)=NativeOrder(v.getString("order_id"),v.getString("reservation_date"),v.getString("time_slot"),v.getString("court_name"),
            v.getString("status"),v.getString("role"),v.getString("owner"),if(v.isNull("created_ms"))null else v.getLong("created_ms"),
            if(v.isNull("deadline_ms"))null else v.getLong("deadline_ms"),v.optBoolean("confirmed"),v.optString("payment_deadline_source","estimated"))
    }
}
data class NativeOrderBook(val orders:List<NativeOrder>,val quota:LocalSchoolProtocol.Quota)

/** 常量/字段只来自已核验Windows协议与2026-11-11真实JQX观察，不猜造订单HTTP接口。 */
object NativeSchoolProtocol {
    val china:ZoneId=ZoneId.of("Asia/Shanghai")
    const val submitPath="/qljfwapp/sys/lwSzuCgyy/sportVenue/insertVenueBookingInfo.do"
    const val ordersUrl="https://ehall.szu.edu.cn/qljfwapp/sys/lwSzuCgyy/index.do#/myBooking"
    val terminal=listOf("已取消","取消预约","取消成功","已退订","已释放","已超时","已失效","已过期")
    fun inactive(status:String)=terminal.any {it in status}
    fun pending(status:String)=!inactive(status) && listOf("未支付","待支付","同步中","待学校核验","待核验").any {it in status}
    fun normalize(status:String,paymentFlag:String?=null):String? {
        terminal.firstOrNull {it in status}?.let {return it}
        // 2026-11-14实机同单付款前后核验：状态均为“已预约”，“是否支付”由0变1。
        if(status.trim()=="已预约")return when(paymentFlag?.trim()) {"0"->"未支付";"1"->"已支付";else->null}
        if(listOf("已支付","支付成功").any {it in status})return "已支付"
        if(listOf("未支付","待支付").any {it in status})return "未支付"
        if(status.trim()=="预约成功")return "订单已创建，支付状态同步中"
        if(status.trim()=="已完成")return "已完成"
        return null
    }
    fun dateTime(value:String):Long?=runCatching {
        val s=value.trim().replace('/','-')
        runCatching {Instant.parse(s).toEpochMilli()}.getOrElse {
            runCatching {OffsetDateTime.parse(s.replace(' ','T')).toInstant().toEpochMilli()}.getOrElse {
                LocalDateTime.parse(s.replace(' ','T')).atZone(china).toInstant().toEpochMilli()
            }
        }
    }.getOrNull()
    fun submitPayload(uid:String,name:String,date:String,s:BookingRanking.CourtSlot):JSONObject {
        require(uid.isNotBlank() && name.isNotBlank() && s.wid.isNotBlank() && s.venueCode.isNotBlank()) {"预约身份或场地字段尚未核验"}
        return JSONObject().put("DHID","").put("YYRGH",uid).put("CYRS","").put("YYRXM",name)
            .put("CGDM",s.venueCode).put("CDWID",s.wid).put("XMDM","001").put("XQWID","1").put("KYYSJD",s.timeSlot)
            .put("YYRQ",date).put("YYLX","1.0").put("YYKS","$date ${s.startTime}").put("YYJS","$date ${s.endTime}").put("PC_OR_PHONE","pc")
    }
    fun receipt(r:SchoolResponse):NativeReceipt {
        if(LocalSchoolProtocol.sessionExpired(r.status,r.url,r.text))throw SchoolLoginRequired()
        if(r.status!=200)return NativeReceipt.Unknown()
        val data=runCatching {JSONObject(r.text)}.getOrNull()
        if(data?.optString("code")=="0" && (!data.has("msg") || data.isNull("msg") || data.optString("msg") in listOf("成功","success"))) {
            val body=data.optJSONObject("data");val id=body?.optString("DHID").orEmpty()
            if(!Regex("\\d{16,24}").matches(id))return NativeReceipt.Unknown("学校未返回可核验订单号，已暂停新预约")
            // 当前真实证据只核验到DHID；不把未核验语义的expireTime等字段冒充学校支付截止。
            return NativeReceipt.Accepted(id)
        }
        val html=Regex("出错信息：[\\s\\S]*?bh-color-caption[^>]*>\\s*(.*?)\\s*</div>").find(r.text)?.groupValues?.get(1)?.replace(Regex("<[^>]+>"),"")
        val msg=if(data!=null && data.has("code") && data.optString("code")!="0")data.optString("msg").takeIf(String::isNotBlank) else html
        if(msg==null)return NativeReceipt.Unknown()
        val clean=msg.replace(Regex("\\s+")," ").replace(Regex("(?<![A-Za-z0-9])[A-Za-z]?\\d{7,24}(?![A-Za-z0-9])"),"[已隐去]").take(160)
        return NativeReceipt.Rejected(clean,listOf("预约人学工号","学工号不是当前登录人","无权限","没有权限").any {it in clean},
            listOf("只能预订2次","只能预约2次","已预订2次","已预约2次","预约上限").any {it in clean.replace(" ","")})
    }
    fun parsePageOrders(p:JSONObject,uid:String,target:String):List<NativeOrder> {
        val headers=p.getJSONArray("headers").strings();val rows=p.getJSONArray("rows")
        if(!headers.containsAll(listOf("单号","预约时间段","场地名称","预约状态")) || headers.distinct().size!=headers.size)throw SchoolUnverified("学校订单列尚未核验")
        if(rows.length()==0 && !p.optBoolean("empty"))throw SchoolUnverified("订单列表尚未加载")
        val found=mutableListOf<NativeOrder>()
        for(i in 0 until rows.length()) {
            val cells=rows.getJSONArray(i).strings();if(cells.size!=headers.size)throw SchoolUnverified("学校订单列数变化")
            val f=headers.zip(cells).toMap()
            if(f["体育项目"].orEmpty().isNotBlank() && f["体育项目"]!="羽毛球")continue
            val time=f["预约时间段"].orEmpty();val d=Regex("20\\d{2}[-/]?\\d{2}[-/]?\\d{2}").find(time)?.value?.replace('/','-').orEmpty()
            val date=if(d.length==8)d.take(4)+"-"+d.substring(4,6)+"-"+d.takeLast(2) else d
            if(runCatching {LocalDate.parse(date)}.isFailure)throw SchoolUnverified("学校订单日期无法核验")
            if(date!=target)continue
            val times=Regex("(?<!\\d)([0-2]\\d:[0-5]\\d)(?::[0-5]\\d)?").findAll(time).map {it.groupValues[1]}.toList()
            val id=f["单号"].orEmpty();val court=Regex("([A-D])\\s*([1-8])",RegexOption.IGNORE_CASE).find(f["场地名称"].orEmpty())?.let {it.groupValues[1].uppercase()+it.groupValues[2]}
            if(times.size!=2 || !Regex("\\d{16,24}").matches(id) || court==null)throw SchoolUnverified("目标日期订单关键字段无法核验")
            val ids=listOf("YYRGH","预约人学工号","预约人工号","预约人学号").mapNotNull {f[it]?.trim()?.takeIf(String::isNotBlank)}.toSet()
            val owner=ids.singleOrNull().orEmpty();val declared=f["类型"] ?: f["角色"] ?: f["预约角色"].orEmpty()
            val role=when {ids.size>1->"待核验";owner==uid && declared !in listOf("同行人","我作为同行人")->"预约人";owner!=uid && declared in listOf("同行人","我作为同行人")->"同行人";else->"待核验"}
            val normalized=normalize(f["预约状态"].orEmpty(),f["是否支付"])
            val status=normalized ?: f["预约状态"].orEmpty()
            val created=f["订票时间"]?.let(::dateTime)
            found.add(NativeOrder(id,date,times.joinToString("-"),court,status,role,owner,created,if(pending(status))created?.plus(2700000) else null,normalized!=null && role!="待核验"))
        }
        return found
    }
    fun orderBook(pages:List<JSONObject>,uid:String,target:String):NativeOrderBook {
        if(uid.isBlank() || pages.isEmpty())throw SchoolUnverified("本人身份或订单分页尚未核验")
        val records=linkedMapOf<String,NativeOrder>();val quotaRows=mutableListOf<Map<String,String>>()
        var end=0;var total:Int?=null;var complete=false
        for((_,p) in pages.withIndex()) {
            if(complete)throw SchoolUnverified("订单分页重复或多出未知页面")
            val rows=p.getJSONArray("rows")
            val pager=p.optString("pager");val range=Regex("(\\d+)\\s*[-–]\\s*(\\d+)\\s*总记录数\\s*(\\d+)").find(pager)
            if(range==null) {
                if(pager.isNotBlank() || p.optBoolean("grid") || pages.size!=1)throw SchoolUnverified("学校订单分页格式尚未核验")
                complete=true
            } else {
                val (s,e,n)=range.destructured;val start=s.toInt();val stop=e.toInt();val count=n.toInt()
                if(count==0 && p.optBoolean("empty") && rows.length()==0){complete=true;continue}
                if(start!=end+1 || start>stop || stop>count || (total!=null && total!=count) || rows.length()!=stop-start+1)
                    throw SchoolUnverified("学校订单分页不完整或数据变化，暂不判断额度")
                end=stop;total=count;complete=end==count
            }
            for(order in parsePageOrders(p,uid,target)) {
                records[order.id]?.let {if(it!=order)throw SchoolUnverified("同一订单身份或状态冲突")}
                records[order.id]=order;quotaRows.add(mapOf("单号" to order.id,"预约人工号" to order.owner,"类型" to order.role,"预约状态" to order.status))
            }
        }
        if(!complete)throw SchoolUnverified("学校订单分页未读完，不推断剩余额度")
        return NativeOrderBook(records.values.toList(),LocalSchoolProtocol.quota(quotaRows,uid,true))
    }
    private fun JSONArray.strings()=(0 until length()).map {getString(it).trim()}
}
