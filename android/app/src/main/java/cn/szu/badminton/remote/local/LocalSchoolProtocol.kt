package cn.szu.badminton.remote.local

import org.json.JSONObject

/** 学校正常登录、场地解析与角色额度；独立提交协议见NativeSchoolProtocol。 */
object LocalSchoolProtocol {
    const val bookingUrl="https://ehall.szu.edu.cn/qljfwapp/sys/lwSzuCgyy/index.do#/sportVenue"
    const val openingPath="/qljfwapp/sys/lwSzuCgyy/modules/sportVenue/getOpeningRoom.do"
    fun sessionExpired(status:Int,url:String,text:String):Boolean = status in listOf(401,403) || url.contains("authserver",true) ||
        listOf("统一身份认证","请先登录","登录已失效","会话失效","认证失效","name=\"username\"").any { text.contains(it,true) }
    fun allowed(url:String):Boolean=runCatching {
        val value=java.net.URI(url)
        value.scheme=="https" && (value.host=="szu.edu.cn" || value.host?.endsWith(".szu.edu.cn")==true) && value.rawUserInfo==null && value.port in listOf(-1,443)
    }.getOrDefault(false)
    fun slots(data:JSONObject,slot:String):List<BookingRanking.CourtSlot> {
        if(data.optString("code")!="0")return emptyList()
        val rows=data.optJSONObject("datas")?.optJSONObject("getOpeningRoom")?.optJSONArray("rows") ?: return emptyList()
        return (0 until rows.length()).mapNotNull { i ->
            val row=rows.getJSONObject(i);val text=row.optString("text").trim()
            val ratio=Regex("(\\d+)\\s*/\\s*(\\d+)").matchEntire(text)
            val available=!row.optString("disabled","false").equals("true",true) && (text=="可预约" || ratio?.let { it.groupValues[1].toIntOrNull()?.let { n -> n>0 && n<=(it.groupValues[2].toIntOrNull() ?: -1) } }==true)
            val court=Regex("(?<![A-Z0-9])([A-D])\\s*[-_]?\\s*([1-8])(?!\\d)",RegexOption.IGNORE_CASE)
                .find(row.optString("CDMC")+" "+row.optString("CGBM_DISPLAY"))?.let { it.groupValues[1].uppercase()+it.groupValues[2] }
            if(!available || court==null || row.optString("WID").isBlank())null else BookingRanking.CourtSlot(row.getString("WID"),slot,slot.substringBefore('-'),slot.substringAfter('-'),court,row.optString("CGBM_DISPLAY"),row.optString("CGBM"))
        }
    }
    data class Quota(val used:Int,val remaining:Int?,val reason:String)
    fun quota(rows:List<Map<String,String>>,currentUser:String,complete:Boolean):Quota {
        if(!complete || currentUser.isBlank())return Quota(0,null,"订单分页或本人身份尚未核验")
        val seen=mutableMapOf<String,Map<String,String>>();var used=0
        for(row in rows) {
            val id=row["单号"].orEmpty();if(id.isBlank())return Quota(used,null,"订单号缺失")
            seen[id]?.let { if(it!=row)return Quota(used,null,"同一订单返回冲突") }
            if(seen.putIfAbsent(id,row)!=null)continue
            val ids=listOf("YYRGH","预约人学工号","预约人工号","预约人学号").mapNotNull { row[it]?.takeIf(String::isNotBlank) }.toSet()
            val owner=ids.singleOrNull().orEmpty();val role=row["类型"] ?: row["角色"].orEmpty()
            if(ids.size>1)return Quota(used,null,"学校身份字段冲突")
            if(role in listOf("同行人","我作为同行人") && owner!=currentUser)continue
            if(owner!=currentUser || role in listOf("同行人","我作为同行人"))return Quota(used,null,"订单角色待核验")
            val status=row["预约状态"].orEmpty()
            if(listOf("已取消","取消预约","取消成功","已退订","已释放","已超时","已失效").any { it in status })return Quota(used,null,"取消或释放后的额度返还规则待核验")
            if(status !in listOf("预约成功","已完成") && listOf("未支付","待支付","待核验支付状态","支付状态同步中","已支付","支付成功").none { it in status })return Quota(used,null,"学校订单状态待核验")
            used++
        }
        return Quota(used,(2-used).coerceAtLeast(0),"")
    }
}
