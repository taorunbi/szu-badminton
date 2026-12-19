package cn.szu.badminton.remote.local

/** 运行摘要与结果摘要共用同一组学校事实，不能靠旧消息推断订单状态。 */
object NativePresentation {
    private fun active(s:NativeExecution)=s.records.values.filter {it.confirmed && it.role=="预约人" && it.owner==s.user && !NativeSchoolProtocol.inactive(it.status) && it.slot in s.task.slots}
    fun heading(s:NativeExecution,busy:Boolean):String {
        if(s.pending!=null)return if(busy)"提交结果待核验，未重复发送预约" else "提交结果待核验，监测已停止"
        if(s.phase=="interrupted")return s.message
        val rows=active(s);val slots=rows.map {it.slot}.toSet()
        if(s.task.slots.all {it in slots})return if(rows.any {NativeSchoolProtocol.pending(it.status)})"已预约${if(slots.size==2)"两个" else "一个"}时段，请及时支付" else if(rows.all {it.status=="已支付"})"目标时段已支付" else "目标时段已通过学校核验"
        if(!busy && s.records.isNotEmpty() && s.records.values.all {NativeSchoolProtocol.inactive(it.status)})return "学校已确认订单取消或释放，监测已停止"
        if(slots.isNotEmpty())return when {
            !busy->"已预约一个时段，监测已停止"
            s.phase=="waiting_login"->"已预约一个时段，等待学校重新登录"
            s.phase in setOf("waiting_review","waiting_resources","needs_review","verifying")->"已预约一个时段，其余时段等待核验"
            s.phase=="network_wait"->"已预约一个时段，等待网络恢复"
            s.phase=="ready"->"已预约一个时段，等待放场"
            else->"已预约一个时段，继续寻找剩余时段"
        }
        return s.message
    }
    fun status(s:NativeExecution,busy:Boolean):String {
        val slots=active(s).map {it.slot}.toSet()
        return if(!busy && (s.pending!=null || s.task.slots.all {it in slots} || s.records.values.any {NativeSchoolProtocol.inactive(it.status)}))heading(s,false) else s.message
    }
}
