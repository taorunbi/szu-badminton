package cn.szu.badminton.remote.local

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class NativeProtocolTest {
    private val uid="2020123456"
    private val day="2030-11-14"
    private fun page(start:Int=1,end:Int=1,total:Int=1,status:String="未支付",owner:String=uid,role:String="预约人",id:String="203011131230000001")=JSONObject()
        .put("headers",JSONArray(listOf("操作","单号","预约时间段","订票时间","场地名称","体育项目","预约状态","预约人工号","类型")))
        .put("rows",JSONArray().put(JSONArray(listOf("取消预约",id,"$day 19:00:00~$day 20:00:00","2030-11-13 12:30:00","羽毛球场B6","羽毛球",status,owner,role))))
        .put("pager","$start-$end 总记录数 $total").put("grid",true).put("empty",false)
    @Test fun submitUsesVerifiedWindowsFieldsAndRequiresUniqueOrderReceipt() {
        val slot=BookingRanking.CourtSlot("wid","19:00-20:00","19:00","20:00","B6","东馆","venue")
        val p=NativeSchoolProtocol.submitPayload(uid,"测试",day,slot)
        assertEquals("pc",p.getString("PC_OR_PHONE"));assertEquals(uid,p.getString("YYRGH"));assertEquals("venue",p.getString("CGDM"))
        assertEquals("2030-11-14 19:00",p.getString("YYKS"))
        val accepted=NativeSchoolProtocol.receipt(SchoolResponse(200,"{\"code\":0,\"msg\":\"成功\",\"data\":{\"DHID\":\"203011131230000001\"}}"))
        assertEquals("203011131230000001",(accepted as NativeReceipt.Accepted).id)
        val genericExpiry=NativeSchoolProtocol.receipt(SchoolResponse(200,"{\"code\":0,\"data\":{\"DHID\":\"203011131230000001\",\"expireTime\":\"2030-11-14T20:00:00+08:00\"}}")) as NativeReceipt.Accepted
        assertNull("unverified expiry semantics must not be called a school payment deadline",genericExpiry.explicitDeadline)
        listOf("{}","{\"code\":0,\"data\":{}}","broken","<html>unknown</html>").forEach {
            assertTrue(NativeSchoolProtocol.receipt(SchoolResponse(200,it)) is NativeReceipt.Unknown)
        }
        assertTrue(NativeSchoolProtocol.receipt(SchoolResponse(503,"{}")) is NativeReceipt.Unknown)
    }
    @Test fun classifiesBusinessRaceQuotaAndLoginWithoutInventingSuccess() {
        val race=NativeSchoolProtocol.receipt(SchoolResponse(200,"{\"code\":1,\"msg\":\"该场地已预约\"}")) as NativeReceipt.Rejected
        assertFalse(race.fatal);assertFalse(race.quota)
        val quota=NativeSchoolProtocol.receipt(SchoolResponse(200,"{\"code\":1,\"msg\":\"该项目您已预订2次\"}")) as NativeReceipt.Rejected
        assertTrue(quota.quota)
        try {NativeSchoolProtocol.receipt(SchoolResponse(401,""));fail()}catch(_:SchoolLoginRequired){}
    }
    @Test fun verifiedPaginationCountsOnlyUniqueOwnOrdersNotCompanionsOrButtons() {
        val first=page(total=2,owner="2020987654",role="同行人")
        val second=page(start=2,end=2,total=2,id="203011131230000002")
        val book=NativeSchoolProtocol.orderBook(listOf(first,second),uid,day)
        assertEquals(1,book.quota.used);assertEquals(1,book.quota.remaining)
        assertEquals("同行人",book.orders.first().role)
        assertEquals("未支付",book.orders.last().status)
        assertEquals("19:00-20:00",book.orders.last().slot)
        assertTrue(book.orders.last().confirmed)
        assertNotNull(book.orders.last().deadlineMs)
    }
    @Test fun missingOrChangingPaginationAndConflictingIdentityRemainUnverified() {
        val cases=listOf(listOf(page(total=2)),listOf(page(total=2),page(start=2,end=2,total=3)),
            listOf(page().put("pager","")),listOf(page(role="未知",owner="")))
        for(pages in cases) {
            val outcome=runCatching {NativeSchoolProtocol.orderBook(pages,uid,day)}
            assertTrue(outcome.isFailure || outcome.getOrThrow().quota.remaining==null)
        }
        assertNull(NativeSchoolProtocol.orderBook(listOf(page(status="取消预约")),uid,day).quota.remaining)
    }
    @Test fun noRecordsIsZeroOnlyWithExplicitLoadedEmptyAndCompletePager() {
        val p=page(0,0,0).put("rows",JSONArray()).put("empty",true)
        assertEquals(2,NativeSchoolProtocol.orderBook(listOf(p),uid,day).quota.remaining)
        assertTrue(runCatching {NativeSchoolProtocol.orderBook(listOf(p.put("empty",false)),uid,day)}.isFailure)
    }
    @Test fun unknownStatusIsNotAConfirmedBookingAndGenericSuccessStillNeedsPaymentSync() {
        val unknown=NativeSchoolProtocol.orderBook(listOf(page(status="未知审批状态")),uid,day)
        assertFalse(unknown.orders.single().confirmed);assertNull(unknown.quota.remaining)
        val generic=NativeSchoolProtocol.orderBook(listOf(page(status="预约成功")),uid,day).orders.single()
        assertTrue(NativeSchoolProtocol.pending(generic.status));assertNotNull(generic.deadlineMs)
    }
    @Test fun realBookedStatusUsesVerifiedPaymentFieldWithoutGuessingUnknownFlags() {
        fun booked(flag:String):NativeOrderBook {
            val p=page(status="已预约")
            p.getJSONArray("headers").put("是否支付")
            p.getJSONArray("rows").getJSONArray(0).put(flag)
            return NativeSchoolProtocol.orderBook(listOf(p),uid,day)
        }
        val unpaid=booked("0")
        assertEquals("未支付",unpaid.orders.single().status)
        assertTrue(unpaid.orders.single().confirmed)
        assertNotNull(unpaid.orders.single().deadlineMs)
        assertEquals(1,unpaid.quota.remaining)
        val paid=booked("1")
        assertEquals("已支付",paid.orders.single().status)
        assertTrue(paid.orders.single().confirmed);assertNull(paid.orders.single().deadlineMs)
        assertEquals(1,paid.quota.remaining)
        for(flag in listOf("","unknown","9")) {
            val unknown=booked(flag)
            assertFalse(unknown.orders.single().confirmed);assertNull(unknown.quota.remaining)
        }
    }
}
