package cn.szu.badminton.remote.local
import org.junit.Assert.*
import org.junit.Test

class NativePresentationTest {
    private fun state()=NativeExecution(NativeTask("fixture","2030-11-14",listOf("19:00-20:00","20:00-21:00"),"scavenge",0,999999)).apply {user="me";phase="completed";message="目标时段已通过学校核验，请及时支付"}
    private fun add(s:NativeExecution,slot:String,status:String,id:String)=s.records.put(id,NativeOrder(id,s.task.date,slot,"B6",status,"预约人","me",0,null))
    @Test fun allPaidCannotRetainAnOldPleasePayMessage() {
        val s=state();add(s,"19:00-20:00","已支付","a");add(s,"20:00-21:00","已支付","b")
        assertTrue(NativePresentation.status(s,false).contains("已支付"));assertFalse(NativePresentation.status(s,false).contains("请及时支付"))
    }
    @Test fun cancelledOrReleasedOrdersCannotRetainAllBookedMessage() {
        val s=state();add(s,"19:00-20:00","取消预约","a");add(s,"20:00-21:00","已释放","b")
        assertTrue(NativePresentation.status(s,false).contains("取消或释放"))
    }
    @Test fun partialLoginWaitDoesNotClaimItIsActivelyLooking() {
        val s=state();s.phase="waiting_login";s.monitoring=true;add(s,"19:00-20:00","已支付","a")
        assertTrue(NativePresentation.heading(s,true).contains("登录"));assertFalse(NativePresentation.heading(s,true).contains("继续寻找"))
    }
    @Test fun unverifiedReceiptDoesNotCountAsConfirmedSuccess() {
        val s=state();s.records["a"]=NativeOrder("a",s.task.date,"19:00-20:00","B6","订单已创建，待学校核验","预约人","me",0,2700000,false)
        s.message="订单已创建，正在核验学校状态"
        assertFalse(NativePresentation.heading(s,true).startsWith("已预约"))
    }
}
