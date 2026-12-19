package cn.szu.badminton.remote.cloud

import kotlinx.coroutines.*
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.IOException
import java.util.Base64

class TrustedControlSessionTest {
    private val owner="11111111-1111-4111-8111-111111111111"
    private val sid="22222222-2222-4222-8222-222222222222"
    private val device="33333333-3333-4333-8333-333333333333"
    private val other="44444444-4444-4444-8444-444444444444"
    private fun auth(who:String=owner,refresh:String="rotated"):String {
        fun part(s:String)=Base64.getUrlEncoder().withoutPadding().encodeToString(s.toByteArray())
        val jwt=part("{}")+"."+part(JSONObject().put("sub",who).put("role","authenticated").put("session_id",sid).toString())+".offline"
        return JSONObject().put("user",JSONObject().put("id",who)).put("access_token",jwt).put("refresh_token",refresh).put("token_type","bearer").put("expires_in",3600).toString()
    }
    private class MemoryStore(var value:JSONObject?):ControlStore {
        var clears=0;var writes=0
        override fun load()=value?.let { JSONObject(it.toString()) }
        override fun save(value:JSONObject?) { if(value==null)clears++ else writes++;this.value=value?.let { JSONObject(it.toString()) } }
    }
    private fun record()=JSONObject().put("refresh","cached").put("owner",owner).put("expires",2000).put("device",device).put("control",sid)
    private fun api(handler:suspend(PlatformRequest)->PlatformResponse)=SupabaseClient("https://offlineproject.supabase.co","sb_publishable_offline",PlatformTransport(handler))
    @Test fun networkTimeoutServerErrorAndUnknownResponseKeepEncryptedAuthorization()=runBlocking {
        for(mode in listOf("offline","timeout","server","bad-json","unknown400")) {
            val store=MemoryStore(record());val client=api { when(mode){
                "offline"->throw IOException("offline");"timeout"->throw java.net.SocketTimeoutException()
                "server"->PlatformResponse(503,"{}");"bad-json"->PlatformResponse(200,"broken");else->PlatformResponse(400,"{}") } }
            val recovery=TrustedControlSession(client,store,now={1000_000})
            try { recovery.restore() } catch(e:Exception) { recovery.rejectOnlyIfDefinitive(e) }
            assertEquals(mode,0,store.clears);assertEquals("cached",store.value!!.getString("refresh"));client.close()
        }
    }
    @Test fun successfulRotationIsSavedBeforeTheNextReadCanFail()=runBlocking {
        val store=MemoryStore(record());var online=true
        val client=api { if(it.path.startsWith("/auth/"))PlatformResponse(200,auth()) else throw IOException("read failed") }
        val recovery=TrustedControlSession(client,store,now={1000_000})
        recovery.restore();assertEquals("rotated",store.value!!.getString("refresh"))
        try { client.rows("platform_tasks") } catch(e:Exception) { recovery.rejectOnlyIfDefinitive(e) }
        assertEquals(0,store.clears);assertEquals("rotated",store.value!!.getString("refresh"));client.close()
    }
    @Test fun confirmedRevocationExpiryAndDifferentOwnerInvalidateTrust()=runBlocking {
        val expired=MemoryStore(record().put("expires",999));val c0=api { error("expired must not send") }
        assertNull(TrustedControlSession(c0,expired,now={1000_000}).restore());assertEquals(1,expired.clears);c0.close()
        for(response in listOf(PlatformResponse(400,"{\"code\":\"refresh_token_not_found\"}"),PlatformResponse(200,auth(other)))) {
            val store=MemoryStore(record());val client=api { response };val recovery=TrustedControlSession(client,store,now={1000_000})
            try { recovery.restore() } catch(e:Exception) { recovery.rejectOnlyIfDefinitive(e) }
            assertNull(store.value);assertTrue(client.ownerId.isBlank());client.close()
        }
        val store=MemoryStore(record());val client=api { PlatformResponse(200,auth()) };val recovery=TrustedControlSession(client,store,now={1000_000})
        recovery.confirmPairing(JSONObject().put("paired",true).put("trusted",true).put("session_expires",2000).put("reason","offline"))
        assertNotNull(store.value)
        recovery.confirmPairing(JSONObject().put("paired",false));assertNull(store.value);client.close()
    }
    @Test fun unknownPairingShapeCannotEraseTrust() {
        val store=MemoryStore(record());val client=api { error("no network") };val recovery=TrustedControlSession(client,store,now={1000_000})
        try { recovery.confirmPairing(JSONObject()) } catch(e:PlatformFailure) { recovery.rejectOnlyIfDefinitive(e) }
        assertNotNull(store.value);client.close()
    }
    @Test fun offlineLogoutClearsLocalFirstAndReportsUnconfirmedRemoteRevocation()=runBlocking {
        val store=MemoryStore(record());var offline=false;val paths=mutableListOf<String>()
        val client=api { if(!offline)PlatformResponse(200,auth()) else { paths.add(it.path);throw IOException("offline") } }
        val recovery=TrustedControlSession(client,store,now={1000_000});recovery.restore();offline=true
        val finish=recovery.beginLogout(sid)
        assertNull(store.value);assertEquals("",client.ownerId)
        val result=finish();assertFalse(result.serverConfirmed);assertEquals(2,paths.size);client.close()
    }
    @Test fun lateLogoutCannotSignOutANewAccountOrUseItsCredentials()=runBlocking {
        val headers=mutableListOf<String>();var loginOwner=owner
        val client=api { if(it.path.startsWith("/auth/v1/token"))PlatformResponse(200,auth(loginOwner)) else { headers.add(it.headers["Authorization"].orEmpty());PlatformResponse(204,"") } }
        client.signIn("A","not-real");val first=client.accessToken
        val finish=client.beginLocalLogout(sid);loginOwner=other;client.signIn("B","not-real");finish()
        assertEquals(other,client.ownerId);assertTrue(headers.all { it=="Bearer $first" });client.close()
    }
    @Test fun localLogoutStillErasesStoreWhenTransportWasAlreadyClosed() {
        val store=MemoryStore(record());val client=api { error("no network") }
        val recovery=TrustedControlSession(client,store,now={1000_000});client.close()
        runCatching { recovery.beginLogout(sid) }
        assertNull(store.value)
    }
    @Test fun repeatedPairingReadsDoNotRewriteEncryptedStoreOrExtendExpiry()=runBlocking {
        val store=MemoryStore(record());val client=api { PlatformResponse(200,auth()) }
        val recovery=TrustedControlSession(client,store,now={1000_000});recovery.restore()
        val writes=store.writes
        repeat(50){recovery.confirmPairing(JSONObject().put("paired",true).put("trusted",true).put("session_expires",2000))}
        assertEquals(writes,store.writes);assertEquals(2000,store.value!!.getLong("expires"));client.close()
    }
}
