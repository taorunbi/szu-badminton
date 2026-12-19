package cn.szu.badminton.remote.local

import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject
import java.time.*
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

interface NativeClock {fun now():Long;suspend fun pause(ms:Long)}
data class NativeAvailability(val slots:List<BookingRanking.CourtSlot>,val notice:String="",val fullClass:Boolean=false)
interface NativeGateway {
    suspend fun identity():String
    suspend fun availability(target:String,slot:String):NativeAvailability
    suspend fun orders(target:String,user:String):NativeOrderBook
    suspend fun findOrders(target:String,user:String,orderIds:Set<String>):List<NativeOrder> = orders(target,user).orders.filter {it.id in orderIds}
    suspend fun submit(payload:JSONObject):SchoolResponse
}
data class NativeTask(val id:String,val date:String,val slots:List<String>,val mode:String,val started:Long,val deadline:Long) {
    fun json()=JSONObject().put("id",id).put("date",date).put("slots",JSONArray(slots)).put("mode",mode).put("started",started).put("deadline",deadline)
    companion object {fun from(v:JSONObject)=NativeTask(v.getString("id"),v.getString("date"),v.getJSONArray("slots").let {a->(0 until a.length()).map {a.getString(it)}},v.getString("mode"),v.getLong("started"),v.getLong("deadline"))}
}
data class PendingSubmission(val slot:String,val court:String,val at:Long,val before:Set<String>) {
    fun json()=JSONObject().put("slot",slot).put("court",court).put("at",at).put("before",JSONArray(before.toList()))
}
class NativeExecution(val task:NativeTask) {
    var user="";var phase="starting";var message="正在启动本机抢场";var monitoring=false;var stoppedByUser=false
    val records=linkedMapOf<String,NativeOrder>();val companions=mutableListOf<NativeOrder>();val reasons=linkedMapOf<String,String>()
    var pending:PendingSubmission?=null
    val logs=ArrayDeque<String>();var queryMs=0L;var queryCount=0;var lastQueryAt=0L;var discoveryToSubmitMs:Long?=null;var confirmationMs:Long?=null
    fun json()=JSONObject().put("task",task.json()).put("user",user).put("phase",phase).put("message",message).put("monitoring",monitoring)
        .put("stopped_by_user",stoppedByUser).put("records",JSONArray(records.values.map {it.json()})).put("pending",pending?.json() ?: JSONObject.NULL)
        .put("reasons",JSONObject(reasons.toMap())).put("logs",JSONArray(logs.toList()))
    companion object {
        fun from(v:JSONObject):NativeExecution=NativeExecution(NativeTask.from(v.getJSONObject("task"))).apply {
            user=v.optString("user");phase=v.optString("phase");message=v.optString("message");stoppedByUser=v.optBoolean("stopped_by_user")
            val rows=v.optJSONArray("records") ?: JSONArray();repeat(rows.length()){NativeOrder.from(rows.getJSONObject(it)).let {r->records[r.id]=r}}
            v.optJSONObject("pending")?.let {p->pending=PendingSubmission(p.getString("slot"),p.getString("court"),p.getLong("at"),p.getJSONArray("before").let {a->(0 until a.length()).map {a.getString(it)}.toSet()})}
            v.optJSONObject("reasons")?.let {r->r.keys().forEach {key->reasons[key]=r.getString(key)}}
            v.optJSONArray("logs")?.let {a->repeat(a.length()){logs.addLast(a.getString(it))}}
            // 反序列化绝不等于任务仍在运行；只有前台服务实际接管才置monitoring。
            monitoring=false
        }
    }
}

/** Activity无关的单请求执行循环；沿用既有Java排序，不重写优先级。 */
class LocalBookingEngine(val state:NativeExecution,private val settings:()->JSONObject,private val gateway:NativeGateway,
                         private val clock:NativeClock,private val commit:(NativeExecution)->Unit,
                         private val event:(String)->Unit={},private val onHeartbeat:()->Unit={}) {
    private val stop=AtomicBoolean(false)
    private var book:NativeOrderBook?=null;private var checkedAt=Long.MIN_VALUE;private var failure=0;private var lastHeartbeat=Long.MIN_VALUE
    private val attempts=mutableMapOf<String,Long>()
    private var discovered:Long?=null
    private val verification=Mutex()
    fun stop(){stop.set(true);state.stoppedByUser=true}
    private fun change(phase:String,message:String) {
        if(state.phase==phase && state.message==message)return
        state.phase=phase;state.message=message;log(message);commit(state)
    }
    private fun log(text:String) {
        val stamp=Instant.ofEpochMilli(clock.now()).atZone(NativeSchoolProtocol.china).toLocalTime().toString()
        if(state.logs.size>=50)state.logs.removeFirst();state.logs.addLast("$stamp · $text");event(text)
    }
    private fun excluded():Set<String> = settings().getJSONObject("court_groups").getJSONArray("excluded").let {a->(0 until a.length()).map {a.getString(it)}.toSet()}
    private fun heldSlots()=state.records.values.filter {it.role=="预约人" && it.owner==state.user && !NativeSchoolProtocol.inactive(it.status)}.map {it.slot}.toSet()
    private fun confirmedSlots()=state.records.values.filter {it.confirmed && it.role=="预约人" && it.owner==state.user && !NativeSchoolProtocol.inactive(it.status)}.map {it.slot}.toSet()
    private fun missing()=state.task.slots.filter {it !in heldSlots() && it !in state.reasons}
    private fun activeOwn(o:NativeOrder)=o.role=="预约人" && o.owner==state.user && !NativeSchoolProtocol.inactive(o.status)
    suspend fun synchronize(minAge:Long=0)=verification.withLock {
        if(minAge>0 && checkedAt!=Long.MIN_VALUE && clock.now()-checkedAt<minAge && state.pending==null)return@withLock
        val uid=gateway.identity()
        if(uid.isBlank())throw SchoolUnverified("当前学校身份尚未核验，未发送预约")
        if(state.user.isNotBlank() && state.user!=uid)throw SchoolUnverified("学校登录账号已变化，请恢复原账号后核验订单")
        state.user=uid
        val fresh=gateway.orders(state.task.date,uid)
        // 完整分页必须先成功；失败不可当成空订单，也不覆盖之前的真实状态。
        book=fresh;checkedAt=clock.now();state.companions.clear();state.companions.addAll(fresh.orders.filter {it.role=="同行人"})
        for(order in fresh.orders) {
            if(order.id in state.records || (activeOwn(order) && order.slot in state.task.slots)) {
                val previous=state.records[order.id]
                if(order.role!="预约人" || order.owner!=uid)throw SchoolUnverified("已创建订单的预约身份未能核验")
                val resolved=if(previous?.deadlineMs!=null && NativeSchoolProtocol.pending(order.status) && (previous.deadlineSource=="server" || order.deadlineMs==null))
                    order.copy(createdMs=order.createdMs ?: previous.createdMs,deadlineMs=previous.deadlineMs,deadlineSource=previous.deadlineSource) else order
                state.records[order.id]=resolved
                if(previous!=null && !previous.confirmed)state.confirmationMs=clock.now()-(previous.createdMs ?: clock.now())
                if(previous?.status!=order.status)log("${order.slot} ${order.court} · ${order.status}")
            }
        }
        state.pending?.let {p->
            val matches=fresh.orders.filter {activeOwn(it) && it.id !in p.before && it.slot==p.slot && it.court==p.court && it.createdMs!=null && it.createdMs>=p.at-60000}
            if(matches.size==1){state.records[matches[0].id]=matches[0];state.pending=null;log("${p.slot} ${p.court} · 已通过学校订单核验")}
        }
        commit(state)
    }
    /** 已知订单支付状态核验：找到目标单号即停翻，不重复翻完几十页历史；存在未知在途提交时退回全量核验。 */
    suspend fun refreshKnownOrders(minAge:Long=0) {
        if(state.pending!=null || state.records.isEmpty()) { synchronize(minAge); return }
        verification.withLock {
            if(minAge>0 && checkedAt!=Long.MIN_VALUE && clock.now()-checkedAt<minAge)return@withLock
            val uid=gateway.identity()
            if(uid.isBlank())throw SchoolUnverified("当前学校身份尚未核验，未发送预约")
            if(state.user.isNotBlank() && state.user!=uid)throw SchoolUnverified("学校登录账号已变化，请恢复原账号后核验订单")
            state.user=uid
            val found=gateway.findOrders(state.task.date,uid,state.records.keys.toSet())
            checkedAt=clock.now()
            for(order in found) {
                val previous=state.records[order.id] ?: continue
                if(order.role!="预约人" || order.owner!=uid)throw SchoolUnverified("已创建订单的预约身份未能核验")
                val resolved=if(previous.deadlineMs!=null && NativeSchoolProtocol.pending(order.status) && (previous.deadlineSource=="server" || order.deadlineMs==null))
                    order.copy(createdMs=order.createdMs ?: previous.createdMs,deadlineMs=previous.deadlineMs,deadlineSource=previous.deadlineSource) else order
                state.records[order.id]=resolved
                if(!previous.confirmed)state.confirmationMs=clock.now()-(previous.createdMs ?: clock.now())
                if(previous.status!=order.status)log("${order.slot} ${order.court} · ${order.status}")
            }
            commit(state)
        }
    }
    private suspend fun trySubmit(slot:BookingRanking.CourtSlot):Boolean {
        if(stop.get() || clock.now()>=state.task.deadline || slot.timeSlot in heldSlots() || slot.courtName in excluded())return false
        val remaining=book?.quota?.remaining ?: return false
        val ids=book!!.orders.map {it.id}.toSet()
        val createdAfterCheck=state.records.values.count {activeOwn(it) && it.id !in ids}
        if(remaining-createdAfterCheck<=0)return false
        if(!settings().optBoolean("allow_different_courts")) {
            val first=state.records.values.firstOrNull(::activeOwn)
            if(first!=null && first.court!=slot.courtName)return false
        }
        if(slot.venueCode.isBlank() || slot.wid.isBlank())throw SchoolUnverified("学校场地编码不完整，未提交预约")
        val now=clock.now();state.pending=PendingSubmission(slot.timeSlot,slot.courtName,now,ids+state.records.keys)
        commit(state) // 必须在网络请求前完成加密落盘；失败则根本不能发出提交。
        change("booking","正在预约 ${slot.timeSlot} ${slot.courtName}")
        if(stop.get() || clock.now()>=state.task.deadline || slot.courtName in excluded()){state.pending=null;commit(state);return false}
        state.discoveryToSubmitMs=discovered?.let {clock.now()-it}
        val receipt=try {NativeSchoolProtocol.receipt(gateway.submit(NativeSchoolProtocol.submitPayload(state.user,settings().getString("display_name"),state.task.date,slot)))}
            catch(e:CancellationException){throw e}
            catch(e:SchoolLoginRequired){state.pending=null;commit(state);throw e}
            catch(_:Exception){NativeReceipt.Unknown()}
        when(receipt) {
            is NativeReceipt.Accepted -> {
                if(receipt.id in (state.pending?.before ?: emptySet())) {
                    change("needs_review","学校返回的订单号与已有记录重复，已暂停新预约并等待核验")
                    return false
                }
                val deadline=receipt.explicitDeadline ?: now+2700000
                state.records[receipt.id]=NativeOrder(receipt.id,state.task.date,slot.timeSlot,slot.courtName,"订单已创建，待学校核验","预约人",state.user,now,deadline,false,if(receipt.explicitDeadline==null)"estimated" else "server")
                state.pending=null;commit(state)
                log("${slot.timeSlot} ${slot.courtName} · 订单已创建，待学校核验")
                return true
            }
            is NativeReceipt.Rejected -> {
                state.pending=null;commit(state)
                if(receipt.quota){change("quota","目标日期的预约额度已达上限");stop.set(true)}
                else if(receipt.fatal){change("failed",receipt.message);stop.set(true)}
                else log("${slot.timeSlot} ${slot.courtName} · 预约未成功：${receipt.message}")
            }
            is NativeReceipt.Unknown -> change("needs_review",receipt.message)
        }
        return false
    }
    suspend fun run() {
        state.monitoring=true;state.stoppedByUser=false;commit(state)
        try {
            while(!stop.get() && clock.now()<state.task.deadline) {
                try {
                    if(book==null || checkedAt==Long.MIN_VALUE || state.pending!=null)synchronize()
                    if(stop.get())break
                    if(state.pending!=null){change("needs_review","提交结果待核验，已暂停新预约；未找到订单不等于未创建");clock.pause(5000);continue}
                    if(state.task.slots.all {it in confirmedSlots()}){change("completed",if(state.records.values.any {NativeSchoolProtocol.pending(it.status)})"目标时段已通过学校核验，请及时支付" else "目标时段已通过学校核验");break}
                    val quota=book!!.quota
                    if(quota.remaining==null){change("waiting_review",quota.reason);clock.pause(5000);checkedAt=Long.MIN_VALUE;continue}
                    if(quota.remaining==0){change("quota","目标日期的预约额度已达上限");break}
                    val left=missing()
                    if(left.isEmpty()) {
                        if(state.task.slots.any {it !in heldSlots()}){change("completed","所选时段已停止，详情请查看预约结果");break}
                        change("verifying","订单已创建，正在核验学校状态");checkedAt=Long.MIN_VALUE;clock.pause(5000);continue
                    }
                    val syncedIds=book!!.orders.map {it.id}.toSet()
                    val effectiveRemaining=(quota.remaining-state.records.values.count {activeOwn(it) && it.id !in syncedIds}).coerceAtLeast(0)
                    if(effectiveRemaining==0){change("quota","目标日期的预约额度已达上限");break}
                    if(heldSlots().isEmpty() && left.size>effectiveRemaining && !settings().optBoolean("allow_single_fallback")) {
                        change("waiting_review","目标日期仅剩${effectiveRemaining}个预约人额度，无法同时预约所选时段；未开启单时段保底")
                        break
                    }
                    val cycle=clock.now()
                    val release=LocalDate.parse(state.task.date).minusDays(1).atTime(12,30).atZone(NativeSchoolProtocol.china).toInstant().toEpochMilli()
                    if(state.task.mode=="release" && cycle<release-60000){change("ready","已准备就绪，等待进入放场监测");clock.pause(minOf(1000,release-60000-cycle));continue}
                    val available=linkedMapOf<String,List<BookingRanking.CourtSlot>>()
                    var resourceIssue=false
                    val began=clock.now()
                    val fetched=try {
                        if(left.size>1) {
                            coroutineScope {
                                left.map { slot -> async { slot to gateway.availability(state.task.date,slot) } }.awaitAll()
                            }
                        } else {
                            val slot=left.single()
                            listOf(slot to gateway.availability(state.task.date,slot))
                        }
                    } catch(e:SchoolUnverified) {
                        change("waiting_resources",e.message ?: "学校场地资源待核验")
                        resourceIssue=true
                        emptyList()
                    }
                    if(resourceIssue){clock.pause(5000);continue}
                    state.queryMs=(clock.now()-began).coerceAtLeast(0L)
                    state.queryCount++
                    state.lastQueryAt=clock.now()
                    if(lastHeartbeat==Long.MIN_VALUE || state.lastQueryAt-lastHeartbeat>=1500L) {
                        lastHeartbeat=state.lastQueryAt
                        onHeartbeat()
                    }
                    for((slot,value) in fetched) {
                        if(value.fullClass){state.reasons[slot]="体育课占用，已停止该时段";commit(state);continue}
                        if(value.notice.contains("部分体育课占用") && state.reasons["notice:$slot"]!=value.notice){state.reasons["notice:$slot"]=value.notice;log("$slot · 部分体育课占用，继续寻找开放场地")}
                        available[slot]=value.slots
                    }
                    if(stop.get())break
                    val groups=settings().getJSONObject("court_groups");val order=mutableListOf<String>();val tiers=mutableMapOf<String,Int>()
                    listOf("high","normal","low").forEachIndexed {tier,key->val a=groups.getJSONArray(key);repeat(a.length()){val court=a.getString(it);order.add(court);tiers[court]=tier}}
                    val wanted=missing();if(wanted.isEmpty())continue
                    if(state.task.slots.size==2 && wanted.size==1 && heldSlots().isEmpty() && !settings().optBoolean("allow_single_fallback")) {
                        state.reasons[wanted.single()]="另一时段已停止且未开启单时段保底，未主动提交该时段"
                        change("completed","一个目标时段已停止，未开启单时段保底，监测已结束");break
                    }
                    val candidates=BookingRanking.buildCandidates(available,wanted,order,settings().optBoolean("allow_different_courts"),settings().optBoolean("allow_single_fallback") || heldSlots().isNotEmpty(),tiers,excluded())
                    discovered=if(available.values.any {it.isNotEmpty()})clock.now() else null
                    var sent=0;val touched=mutableSetOf<String>()
                    for(plan in candidates) {
                        if(stop.get() || clock.now()>=state.task.deadline || state.pending!=null || sent>=12)break
                        val held=heldSlots()
                        val pendingSlots=plan.slots.filter {it.timeSlot !in held}
                        if(pendingSlots.isEmpty())continue
                        val blocked=pendingSlots.any {it.courtName in excluded() || clock.now()-(attempts[it.timeSlot+it.wid] ?: Long.MIN_VALUE/2)<10000}
                        if(blocked && ((held.isEmpty() && plan.slots.size>1) || pendingSlots.all {it.courtName in excluded() || clock.now()-(attempts[it.timeSlot+it.wid] ?: Long.MIN_VALUE/2)<10000}))continue
                        for(slot in pendingSlots) {
                            if(stop.get() || clock.now()>=state.task.deadline || state.pending!=null || sent>=12)break
                            if(slot.timeSlot in heldSlots() || slot.courtName in excluded())continue
                            val key=slot.timeSlot+slot.wid
                            if(clock.now()-(attempts[key] ?: Long.MIN_VALUE/2)<10000 || !touched.add(key)) {
                                if(heldSlots().isEmpty() && plan.slots.size>1)break
                                continue
                            }
                            attempts[key]=clock.now();sent++
                            val ok=trySubmit(slot)
                            if(!ok && heldSlots().isEmpty() && plan.slots.size>1)break
                        }
                    }
                    failure=0
                    if(state.pending==null && !stop.get())change("monitoring",if(confirmedSlots().isNotEmpty())"已预约一个时段，继续寻找剩余时段" else if(heldSlots().isNotEmpty())"订单已创建，继续核验并寻找剩余时段" else available.values.takeIf {all->all.all {it.isEmpty()}}?.let {"正在扫描所选时段，当前暂无可预约场地"} ?: "正在扫描所选时段")
                    val interval=when {
                        state.task.mode=="release" && cycle in (release-5000)..(release+5000) -> kotlin.random.Random.nextLong(250L,301L)
                        state.task.mode=="release" && cycle in (release-60000)..(release+120000) -> 500L
                        else -> 800L
                    }
                    clock.pause((interval-(clock.now()-cycle)).coerceAtLeast(1))
                } catch(e:CancellationException){throw e}
                catch(_:SchoolLoginRequired){change("waiting_login","等待学校重新登录；完成后先核验已有订单");book=null;clock.pause(5000)}
                catch(e:SchoolUnverified){change("waiting_review",e.message ?: "学校状态待核验");book=null;clock.pause(5000)}
                catch(e:Exception){book=null;if(e is SchoolNetworkFailure)change("network_wait","学校网络暂不可用，等待恢复；已有订单保留") else change("waiting_review","本机执行状态尚待核验，已暂停新预约");clock.pause(minOf(15000L,1000L shl failure.coerceAtMost(4)));failure++}
            }
        } finally {
            state.monitoring=false
            if(state.stoppedByUser)change("stopped",if(state.pending==null)"监测已停止，已创建订单保留" else "监测已停止，在途提交结果待核验")
            else if(clock.now()>=state.task.deadline)change("expired",if(state.pending==null)"监测时长已到，已创建订单保留" else "监测时长已到，提交结果仍待核验")
            commit(state)
        }
    }
}
