package cn.szu.badminton.remote.cloud

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.time.Instant

class PlatformProjectionTest {
    private val now=Instant.parse("2026-11-12T11:00:00Z")
    @Test fun processLostTemporaryLoginCannotClaimThatWindowsTaskStopped() {
        val snap=PlatformProjection.snapshot(PlatformProjection.defaults(),0,null,now)
        val disconnected=PlatformProjection.withConnection(snap,false,false,false)
        assertEquals("请先登录平台，电脑任务状态尚未同步",disconnected.getString("status"))
        assertFalse(disconnected.getBoolean("authority_ready"))
        val offline=PlatformProjection.withConnection(snap,true,true,false)
        assertEquals("电脑离线，任务状态待核验",offline.getString("status"))
    }
    @Test fun queuedDoesNotClaimRunningAndStoppedCannotClaimMonitoring() {
        val task=JSONObject().put("state","queued")
        assertEquals("等待电脑接收任务",PlatformProjection.snapshot(PlatformProjection.defaults(),1,task,now).getString("status"))
        task.put("state","stopped").put("snapshot",JSONObject().put("result",JSONObject().put("monitoring",true)))
        val snap=PlatformProjection.snapshot(PlatformProjection.defaults(),1,task,now)
        assertFalse(snap.getBoolean("busy"));assertFalse(snap.getJSONObject("result").getBoolean("monitoring"))
    }
    @Test fun todayFilteringUsesChinaTimeAndDoesNotShowCurrentlyRunningSlot() {
        val snap=PlatformProjection.snapshot(PlatformProjection.defaults(),1,null,now)
        assertEquals("2026-11-12",snap.getString("today"))
        val available=snap.getJSONArray("today_time_slots").toString()
        assertFalse(available.contains("19:00-20:00"));assertTrue(available.contains("20:00-21:00"))
    }
    @Test fun defaultsKeepAllCourtsAndFallbackWithoutChangingPriority() {
        val settings=PlatformProjection.defaults();val groups=settings.getJSONObject("court_groups")
        assertTrue(settings.getBoolean("allow_single_fallback"));assertEquals("B6",groups.getJSONArray("high").getString(0))
        assertEquals(32,listOf("high","normal","low","excluded").sumOf { groups.getJSONArray(it).length() })
    }
}
