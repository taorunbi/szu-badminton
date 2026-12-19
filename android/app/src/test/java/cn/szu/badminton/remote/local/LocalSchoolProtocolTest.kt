package cn.szu.badminton.remote.local

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class LocalSchoolProtocolTest {
    @Test fun expiredSessionIsNotAnEmptyVenueList() {
        assertTrue(LocalSchoolProtocol.sessionExpired(200,"https://ehall.szu.edu.cn/","{\"msg\":\"会话失效，请先登录\"}"))
        assertTrue(LocalSchoolProtocol.sessionExpired(401,"https://ehall.szu.edu.cn/",""))
        assertFalse(LocalSchoolProtocol.sessionExpired(200,"https://ehall.szu.edu.cn/","明天场次尚未放出"))
    }
    @Test fun restrictsTopLevelNavigationToRealSchoolHttps() {
        assertTrue(LocalSchoolProtocol.allowed(LocalSchoolProtocol.bookingUrl))
        listOf("https://szu.edu.cn.evil.test/","http://ehall.szu.edu.cn/","file:///sdcard/a","https://user@ehall.szu.edu.cn/","https://ehall.szu.edu.cn:8102/").forEach { assertFalse(it,LocalSchoolProtocol.allowed(it)) }
    }
    @Test fun normalAvailabilityParsesOnlyEnabledKnownCourts() {
        val value=JSONObject("""{"code":0,"datas":{"getOpeningRoom":{"rows":[{"WID":"one","CDMC":"羽毛球场-B6","text":"可预约","disabled":false},{"WID":"two","CDMC":"C7","text":"可预约","disabled":true},{"WID":"three","CDMC":"A6","text":"0/4"}]}}}""")
        assertEquals(listOf("B6"),LocalSchoolProtocol.slots(value,"19:00-20:00").map { it.courtName })
    }
    @Test fun companionDoesNotUseQuotaAndUniqueOrganizerOrdersDo() {
        val companion=mapOf("单号" to "a","预约人工号" to "other","类型" to "同行人","预约状态" to "已支付")
        val owner=mapOf("单号" to "b","预约人工号" to "me","类型" to "预约人","预约状态" to "未支付")
        assertEquals(2,LocalSchoolProtocol.quota(listOf(companion),"me",true).remaining)
        assertEquals(1,LocalSchoolProtocol.quota(listOf(companion,owner,owner),"me",true).remaining)
        assertNull(LocalSchoolProtocol.quota(listOf(owner),"me",false).remaining)
        assertNull(LocalSchoolProtocol.quota(listOf(owner+mapOf("预约状态" to "取消预约")),"me",true).remaining)
    }
}
