package cn.szu.badminton.remote.cloud

import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.async
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.util.Base64

class ForegroundSyncTest {
    @Test fun idleAndFailureBackoffAreBoundedAndActivityResetsDelay() {
        val cadence=ForegroundCadence(jitter={0.0})
        assertEquals(15000,cadence.success("same",false,false,false))
        assertEquals(30000,cadence.success("same",false,false,false))
        assertEquals(60000,cadence.success("same",false,false,false))
        repeat(10){assertEquals(60000,cadence.success("same",false,false,false))}
        assertEquals(5000,cadence.success("active",true,false,false))
        assertEquals(2000,cadence.success("pair",false,true,false))
        assertEquals(5000,cadence.success("pending-payment",false,false,true))
        assertEquals(listOf(5000L,10000L,20000L,40000L,60000L,60000L),(1..6).map {cadence.failure()})
    }
    private val owner="11111111-1111-4111-8111-111111111111"
    private val sid="22222222-2222-4222-8222-222222222222"
    private val device="33333333-3333-4333-8333-333333333333"
    private val other="44444444-4444-4444-8444-444444444444"
    private fun auth():String {
        fun part(s:String)=Base64.getUrlEncoder().withoutPadding().encodeToString(s.toByteArray())
        val jwt=part("{}")+"."+part(JSONObject().put("sub",owner).put("role","authenticated").put("session_id",sid).toString())+".offline"
        return JSONObject().put("user",JSONObject().put("id",owner)).put("access_token",jwt).put("refresh_token","offline-refresh").put("token_type","bearer").put("expires_in",3600).toString()
    }
    @Test fun unchangedPollUsesSmallMetadataAndChangedTaskLoadsOnlyOneSnapshot()=runBlocking {
        var now=0L;var stamp="one";val calls=mutableListOf<String>();var tenant=owner
        val api=SupabaseClient("https://offlineproject.supabase.co","sb_publishable_offline",PlatformTransport { r ->
            if(r.path.startsWith("/auth/"))return@PlatformTransport PlatformResponse(200,auth())
            calls.add(r.path)
            val row=JSONObject().put("owner_id",tenant)
            val data=when {
                r.path.startsWith("/rest/v1/platform_configs") -> JSONArray().put(row.put("revision",1).put("settings",PlatformProjection.defaults()))
                r.path.startsWith("/rest/v1/platform_devices") -> JSONArray().put(row.put("id",device).put("label","fixture").put("revoked_at",JSONObject.NULL))
                r.path.contains("platform_pairing_state") -> return@PlatformTransport PlatformResponse(200,"{\"paired\":true,\"trusted\":true,\"session_expires\":999999,\"reason\":\"available\"}")
                else -> JSONArray().put(row.put("id",sid).put("device_id",device).put("state","completed").put("updated_at",stamp)
                    .put("snapshot",JSONObject().put("status","已停止")))
            }
            PlatformResponse(200,data.toString())
        })
        api.signIn("a","b");val reader=ControlSnapshotReader(api,now={now})
        reader.read(device);assertEquals(5,calls.size)
        calls.clear();now=5000;reader.read(device)
        assertEquals(2,calls.size);assertTrue(calls.none { it.contains("snapshot") })
        calls.clear();stamp="two";reader.read(device)
        assertEquals(3,calls.size);assertEquals(1,calls.count { it.contains("snapshot") })
        assertTrue(calls.filter { it.contains("snapshot") }.all { it.contains("limit=1") })
        calls.clear();now=65000;reader.read(device);assertEquals(4,calls.size)
        tenant=other;reader.reset()
        try { reader.read(device);fail("must not expose account B data to account A") } catch(e:PlatformFailure) { assertEquals("identity_mismatch",e.reason) }
        api.close()
    }
    @Test fun cacheSeparatesDevicesAndDiscardsAReadInvalidatedByNewSettings()=runBlocking {
        var selected=device;var block=false
        val entered=CompletableDeferred<Unit>();val release=CompletableDeferred<Unit>()
        val api=SupabaseClient("https://offlineproject.supabase.co","sb_publishable_offline",PlatformTransport { r ->
            if(r.path.startsWith("/auth/"))return@PlatformTransport PlatformResponse(200,auth())
            val row=JSONObject().put("owner_id",owner)
            val data=when {
                r.path.startsWith("/rest/v1/platform_configs") -> JSONArray().put(row.put("revision",1).put("settings",PlatformProjection.defaults()))
                r.path.startsWith("/rest/v1/platform_devices") -> JSONArray().put(row.put("id",selected).put("revoked_at",JSONObject.NULL))
                r.path.contains("platform_pairing_state") -> {
                    if(block){entered.complete(Unit);release.await()}
                    return@PlatformTransport PlatformResponse(200,"{\"paired\":true,\"trusted\":true,\"session_expires\":999999}")
                }
                else -> JSONArray().put(row.put("id",sid).put("device_id",selected).put("state","completed").put("updated_at","same").put("snapshot",JSONObject().put("device",selected)))
            }
            PlatformResponse(200,data.toString())
        })
        api.signIn("a","b");val reader=ControlSnapshotReader(api)
        assertEquals(device,reader.read(device).task!!.getJSONObject("snapshot").getString("device"))
        selected=other
        assertEquals(other,reader.read(other).task!!.getJSONObject("snapshot").getString("device"))
        block=true
        val late=async { runCatching { reader.read(other) }.exceptionOrNull() }
        entered.await();reader.invalidate();release.complete(Unit)
        assertEquals("session_changed",(late.await() as? PlatformFailure)?.reason)
        api.close()
    }
}
