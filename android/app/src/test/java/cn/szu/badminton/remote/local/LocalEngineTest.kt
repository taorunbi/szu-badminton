package cn.szu.badminton.remote.local

import cn.szu.badminton.remote.cloud.PlatformProjection
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class LocalEngineTest {
    private val uid="2020123456";private val date="2030-11-14";private val start=1920803400000L
    private class Clock(var time:Long):NativeClock {var afterPause:(()->Unit)?=null;override fun now()=time;override suspend fun pause(ms:Long){time+=ms;afterPause?.invoke()}}
    private inner class Gateway:NativeGateway {
        val actual=mutableListOf<NativeOrder>();val attempts=mutableListOf<String>();var login=false;var network=0;var ambiguous=false;var rejectSecond=0
        var queries=0;var orderQueries=0;var beforeSubmit:(()->Unit)?=null;var onQuery:(()->Unit)?=null;var createOnUnknown=true;var secondReady=true;var oldReceipt:String?=null;var missingCreationTime=false;var firstClassBlocked=false
        override suspend fun identity():String {if(login)throw SchoolLoginRequired();return uid}
        override suspend fun orders(target:String,user:String):NativeOrderBook {orderQueries++;return NativeOrderBook(actual.map {if(missingCreationTime)it.copy(createdMs=null,deadlineMs=null)else it},LocalSchoolProtocol.quota(actual.map {mapOf("单号" to it.id,"预约人工号" to it.owner,"类型" to it.role,"预约状态" to it.status)},user,true))}
        override suspend fun availability(target:String,slot:String):NativeAvailability {
            onQuery?.invoke();queries++;if(login)throw SchoolLoginRequired();if(network-->0)throw SchoolNetworkFailure()
            if(firstClassBlocked && slot.startsWith("19"))return NativeAvailability(emptyList(),"体育课占用",true)
            return NativeAvailability(if(!secondReady && slot.startsWith("20"))emptyList() else listOf(BookingRanking.CourtSlot(slot,slot,slot.substringBefore('-'),slot.substringAfter('-'),"B6","东馆","venue")))
        }
        override suspend fun submit(payload:JSONObject):SchoolResponse {
            beforeSubmit?.invoke();val slot=payload.getString("KYYSJD");attempts.add(slot)
            oldReceipt?.let {return SchoolResponse(200,"{\"code\":0,\"data\":{\"DHID\":\"$it\"}}")}
            if(slot.startsWith("20") && rejectSecond-->0)return SchoolResponse(200,"{\"code\":1,\"msg\":\"该场地已预约\"}")
            val id="203011131230"+attempts.size.toString().padStart(6,'0')
            if(!ambiguous || createOnUnknown)actual.add(NativeOrder(id,date,slot,"B6","未支付","预约人",uid,start,start+2700000))
            if(ambiguous)throw SchoolNetworkFailure()
            return SchoolResponse(200,"{\"code\":0,\"data\":{\"DHID\":\"$id\"}}")
        }
    }
    private fun config(single:Boolean=true)=PlatformProjection.defaults().put("operation_mode","scavenge").put("allow_single_fallback",single).put("display_name","离线测试")
    private fun state(config:JSONObject,clock:Clock)=NativeExecution(NativeTask("fixture",date,config.getJSONArray("time_slots").let {a->(0 until a.length()).map {a.getString(it)}},"scavenge",clock.now(),clock.now()+120000))
    @Test fun pairIsSubmittedAndVerifiedWithoutRepeatingTheFirstAfterSecondFailure()=runBlocking {
        val c=Clock(start);val g=Gateway();g.rejectSecond=1;val cfg=config(false);val s=state(cfg,c)
        LocalBookingEngine(s,{cfg},g,c,{}).run()
        assertEquals(listOf("19:00-20:00","20:00-21:00","20:00-21:00"),g.attempts)
        assertEquals(2,s.records.values.count {it.confirmed});assertEquals("completed",s.phase)
    }
    @Test fun singleSlotUsesTheSameExecutionAndQuotaRules()=runBlocking {
        val c=Clock(start);val cfg=config().put("time_slots",JSONArray(listOf("19:00-20:00")));val g=Gateway();val s=state(cfg,c)
        LocalBookingEngine(s,{cfg},g,c,{}).run();assertEquals(1,g.attempts.size);assertEquals("completed",s.phase)
    }
    @Test fun companionsDoNotCompleteTargetsOrConsumeOwnQuota()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();g.actual.add(NativeOrder("203011130000000099",date,"19:00-20:00","C7","已支付","同行人","2020987654",start,null));val s=state(cfg,c)
        LocalBookingEngine(s,{cfg},g,c,{}).run();assertEquals(2,g.attempts.size);assertEquals(2,s.records.size)
    }
    @Test fun unknownSubmissionIsReconciledPositivelyBeforeAnyNewSubmission()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();g.ambiguous=true;val s=state(cfg,c);val writes=mutableListOf<String>()
        LocalBookingEngine(s,{cfg},g,c,{writes.add(it.json().toString())}).run()
        assertEquals(2,g.attempts.size);assertNull(s.pending);assertTrue(writes.any {JSONObject(it).optJSONObject("pending")!=null})
        assertEquals(2,s.records.values.count {it.confirmed})
    }
    @Test fun unverifiedRoleAndTwoOwnedOrdersPreventAllNewSubmissions()=runBlocking {
        for(role in listOf("待核验","预约人")) {
            val c=Clock(start);val cfg=config();val g=Gateway()
            repeat(if(role=="预约人")2 else 1){g.actual.add(NativeOrder("2030111300000000${10+it}",date,"${8+it}:00-${9+it}:00","C6","已支付",role,if(role=="待核验")"" else uid,start,null))}
            val s=state(cfg,c);LocalBookingEngine(s,{cfg},g,c,{}).run();assertTrue(g.attempts.isEmpty())
        }
    }
    @Test fun currentExclusionIsCheckedAtTheLastSubmissionBoundary()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();val s=state(cfg,c)
        g.onQuery={cfg.getJSONObject("court_groups").put("excluded",JSONArray(listOf("B6")))}
        LocalBookingEngine(s,{cfg},g,c,{}).run();assertTrue(g.attempts.isEmpty())
    }
    @Test fun stopDuringQueryPreventsSubmissionAndPreservesAcceptedOrders()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();val s=state(cfg,c);val engine=LocalBookingEngine(s,{cfg},g,c,{})
        g.onQuery={engine.stop()};engine.run();assertTrue(g.attempts.isEmpty());assertEquals("stopped",s.phase)
    }
    @Test fun networkRecoveryDoesNotResetOriginalDeadline()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();g.network=3;val s=state(cfg,c);val deadline=s.task.deadline
        LocalBookingEngine(s,{cfg},g,c,{}).run();assertEquals(deadline,s.task.deadline);assertEquals(2,g.attempts.size)
    }
    @Test fun negativeOrderLookupCannotAutomaticallyReplayAnUnknownSubmission()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();g.ambiguous=true;g.createOnUnknown=false;val s=state(cfg,c)
        LocalBookingEngine(s,{cfg},g,c,{}).run();assertEquals(1,g.attempts.size);assertNotNull(s.pending);assertTrue(s.records.isEmpty())
    }
    @Test fun fallbackThenLoginRecoveryFillsOnlyTheRemainingSlotAndKeepsDeadline()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();g.secondReady=false;val s=state(cfg,c)
        var expired=false
        c.afterPause={if(g.attempts.size==1 && !expired){g.login=true;expired=true}else if(expired){g.login=false;g.secondReady=true}}
        val deadline=s.task.deadline;LocalBookingEngine(s,{cfg},g,c,{}).run()
        assertEquals(listOf("19:00-20:00","20:00-21:00"),g.attempts);assertEquals(deadline,s.task.deadline)
    }
    @Test fun aRestartReconcilesExistingOrdersAndDoesNotSubmitAgain()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();val s=state(cfg,c)
        LocalBookingEngine(s,{cfg},g,c,{}).run();val restored=NativeExecution.from(s.json())
        assertFalse(restored.monitoring);LocalBookingEngine(restored,{cfg},g,c,{}).run();assertEquals(2,g.attempts.size)
    }
    @Test fun stopWhileFirstRequestCompletesPreservesItAndDoesNotSubmitSecond()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();val s=state(cfg,c);val engine=LocalBookingEngine(s,{cfg},g,c,{})
        g.beforeSubmit={engine.stop()};engine.run();assertEquals(1,g.attempts.size);assertEquals(1,s.records.size);assertEquals("stopped",s.phase)
    }
    @Test fun slowQueryCannotSubmitAfterTheOriginalDeadline()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();val s=state(cfg,c)
        g.onQuery={c.time=s.task.deadline+1}
        LocalBookingEngine(s,{cfg},g,c,{}).run();assertTrue("no submission after deadline",g.attempts.isEmpty())
    }
    @Test fun reusedOrderReceiptCannotOverwriteTheFirstSlotOrTriggerAnotherAttempt()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();val s=state(cfg,c)
        g.beforeSubmit={if(g.actual.isNotEmpty())g.oldReceipt=g.actual.first().id}
        LocalBookingEngine(s,{cfg},g,c,{}).run()
        assertEquals(2,g.attempts.size);assertEquals("19:00-20:00",s.records.values.single().slot);assertNotNull(s.pending)
    }
    @Test fun resourceMonitoringDoesNotRepeatedlyBlockOnTheCompleteOrderHistory()=runBlocking {
        val c=Clock(start);val cfg=config();cfg.getJSONObject("court_groups").put("excluded",JSONArray(listOf("B6")))
        val g=Gateway();val s=state(cfg,c);LocalBookingEngine(s,{cfg},g,c,{}).run()
        assertTrue(g.queries>10);assertEquals("prewarm full history once, not inside the release loop",1,g.orderQueries)
    }
    @Test fun knownSubmissionEstimateSurvivesAMissingCreationTimeInTheOrderPage()=runBlocking {
        val c=Clock(start);val cfg=config();val g=Gateway();g.missingCreationTime=true;val s=state(cfg,c)
        LocalBookingEngine(s,{cfg},g,c,{}).run()
        assertEquals(2,s.records.size);assertTrue(s.records.values.all {it.confirmed && it.deadlineMs==start+2700000})
    }
    @Test fun disabledFallbackDoesNotBecomeAnActiveSingleWhenTheOtherSlotIsClassBlocked()=runBlocking {
        val c=Clock(start);val cfg=config(false);val g=Gateway();g.firstClassBlocked=true;val s=state(cfg,c)
        LocalBookingEngine(s,{cfg},g,c,{}).run();assertTrue(g.attempts.isEmpty())
    }
    @Test fun disabledFallbackStopsBeforeSubmittingWhenOnlyOneQuotaRemains()=runBlocking {
        val c=Clock(start);val cfg=config(false);val g=Gateway()
        g.actual.add(NativeOrder("203011130000000011",date,"14:00-15:00","C6","已支付","预约人",uid,start,null))
        val s=state(cfg,c)
        LocalBookingEngine(s,{cfg},g,c,{}).run()
        assertTrue("剩余1额度且关闭保底时不得提交单场",g.attempts.isEmpty())
        assertEquals("waiting_review",s.phase)
    }
    @Test fun secondSlotSwitchesToAnotherCourtInSameRoundWithoutBeingBlockedByFirstSlotCooldown()=runBlocking {
        val c=Clock(start);val cfg=config(true);val s=state(cfg,c)
        val actual=mutableListOf<NativeOrder>();val attempts=mutableListOf<String>();var availQueries=0
        val g=object:NativeGateway {
            override suspend fun identity()=uid
            override suspend fun orders(target:String,user:String)=NativeOrderBook(actual.toList(),
                LocalSchoolProtocol.quota(actual.map {mapOf("单号" to it.id,"预约人工号" to it.owner,"类型" to it.role,"预约状态" to it.status)},user,true))
            override suspend fun availability(target:String,slot:String):NativeAvailability {
                availQueries++
                return if(slot.startsWith("19")) NativeAvailability(listOf(BookingRanking.CourtSlot("19-B6",slot,"19:00","20:00","B6","东馆","v1")))
                else NativeAvailability(listOf(
                    BookingRanking.CourtSlot("20-B6",slot,"20:00","21:00","B6","东馆","v1"),
                    BookingRanking.CourtSlot("20-B7",slot,"20:00","21:00","B7","东馆","v1")
                ))
            }
            override suspend fun submit(payload:JSONObject):SchoolResponse {
                val wid=payload.getString("CDWID");val slot=payload.getString("KYYSJD")
                attempts.add(wid)
                if(wid=="20-B6")return SchoolResponse(200,"{\"code\":1,\"msg\":\"该场地已预约\"}")
                val id="203011131230"+attempts.size.toString().padStart(6,'0')
                actual.add(NativeOrder(id,date,slot,wid.substringAfter('-'),"未支付","预约人",uid,start,start+2700000))
                return SchoolResponse(200,"{\"code\":0,\"data\":{\"DHID\":\"$id\"}}")
            }
        }
        LocalBookingEngine(s,{cfg},g,c,{}).run()
        assertEquals(listOf("19-B6","20-B6","20-B7"),attempts)
        assertEquals("首场成功后换场应在同轮完成，不应再等一轮查询",2,availQueries)
        assertEquals("completed",s.phase)
    }
    @Test fun refreshKnownOrdersUsesFastFindOrdersAndTracksQueryHealth()=runBlocking {
        val c=Clock(start);val cfg=config(true);val s=state(cfg,c)
        var fullOrdersCalls=0;var fastFindCalls=0;var heartbeats=0
        val order=NativeOrder("203011131230000001",date,"19:00-20:00","B6","未支付","预约人",uid,start,start+2700000,true)
        s.user=uid;s.records[order.id]=order
        val g=object:NativeGateway {
            override suspend fun identity()=uid
            override suspend fun orders(target:String,user:String):NativeOrderBook {
                fullOrdersCalls++
                return NativeOrderBook(listOf(order),LocalSchoolProtocol.quota(listOf(mapOf("单号" to order.id,"预约人工号" to uid,"类型" to "预约人","预约状态" to "未支付")),user,true))
            }
            override suspend fun findOrders(target:String,user:String,orderIds:Set<String>):List<NativeOrder> {
                fastFindCalls++
                return listOf(order.copy(status="已支付",deadlineMs=null))
            }
            override suspend fun availability(target:String,slot:String)=NativeAvailability(emptyList())
            override suspend fun submit(payload:JSONObject)=SchoolResponse(200,"{}")
        }
        val engine=LocalBookingEngine(s,{cfg},g,c,{},{},{heartbeats++})
        engine.refreshKnownOrders()
        assertEquals(0,fullOrdersCalls);assertEquals(1,fastFindCalls)
        assertEquals("已支付",s.records[order.id]?.status)
        // 验证运行期查询健康计数递增与心跳回调
        val s2=state(cfg,c);val g2=Gateway();g2.secondReady=false
        val e2=LocalBookingEngine(s2,{cfg},g2,c,{},{},{heartbeats++})
        e2.run()
        assertTrue("运行期应累计查询次数并记录最近查询时间",s2.queryCount>0 && s2.lastQueryAt>=start && heartbeats>0)
    }
}
