package cn.szu.badminton.remote

import androidx.compose.runtime.MutableState
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.lifecycle.ViewModelProvider
import cn.szu.badminton.remote.cloud.*
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import java.io.IOException
import java.util.Base64

/** 真实ART运行CloudModel，所有HTTP由内存替身接管；不访问平台/学校或读取个人凭据。 */
class CloudRecoveryTest {
    @get:Rule val rule=createAndroidComposeRule<MainActivity>()
    private val model get()=ViewModelProvider(rule.activity)[CloudModel::class.java]
    private val owner="11111111-1111-4111-8111-111111111111"
    private val sid="22222222-2222-4222-8222-222222222222"
    private val device="33333333-3333-4333-8333-333333333333"
    @Volatile private var offline=true
    @Volatile private var revoked=false
    private var saved:JSONObject?=null
    private lateinit var api:SupabaseClient
    private fun field(name:String,value:Any?) { CloudModel::class.java.getDeclaredField(name).apply { isAccessible=true }.set(model,value) }
    private fun install() {
        rule.runOnUiThread {
            model.foreground(false)
            (CloudModel::class.java.getDeclaredField("client").apply { isAccessible=true }.get(model) as? SupabaseClient)?.close()
            val expiry=System.currentTimeMillis()/1000+259200
            saved=JSONObject().put("refresh","offline-fixture").put("owner",owner).put("expires",expiry).put("device",device).put("control",sid)
            api=SupabaseClient("https://offlineproject.supabase.co","sb_publishable_offline",PlatformTransport { r ->
                if(offline)throw IOException("offline fixture")
                if(r.path.startsWith("/auth/")) {
                    fun p(s:String)=Base64.getUrlEncoder().withoutPadding().encodeToString(s.toByteArray())
                    val jwt=p("{}")+"."+p(JSONObject().put("sub",owner).put("role","authenticated").put("session_id",sid).toString())+".offline"
                    return@PlatformTransport PlatformResponse(200,JSONObject().put("user",JSONObject().put("id",owner)).put("access_token",jwt).put("refresh_token","rotated-fixture").put("token_type","bearer").put("expires_in",3600).toString())
                }
                val value=when {
                    r.path.contains("platform_pairing_state") -> JSONObject().put("paired",!revoked).put("trusted",true).put("session_expires",expiry).put("reason",if(revoked)"revoked" else "no_code").put("available",false)
                    r.path.contains("platform_configs") -> JSONArray().put(JSONObject().put("owner_id",owner).put("revision",0).put("settings",PlatformProjection.defaults()))
                    r.path.contains("platform_devices") -> JSONArray().put(JSONObject().put("owner_id",owner).put("id",device).put("label","离线测试电脑").put("revoked_at",JSONObject.NULL))
                    else -> JSONArray()
                }
                PlatformResponse(200,value.toString())
            })
            val keeper=TrustedControlSession(api,object:ControlStore {
                override fun load()=saved
                override fun save(value:JSONObject?){saved=value?.let { JSONObject(it.toString()) }}
            })
            field("client",api);field("recovery",keeper);field("reader",ControlSnapshotReader(api))
            @Suppress("UNCHECKED_CAST")
            (CloudModel::class.java.getDeclaredField("trusted\$delegate").apply { isAccessible=true }.get(model) as MutableState<Boolean>).value=true
            model.modeEnabled(true);model.foreground(true)
        }
    }
    @After fun cleanup(){rule.runOnUiThread { model.foreground(false);if(::api.isInitialized)api.close() }}
    @Test fun offlineRestoreKeepsAuthorizationReconnectsAndOfflineLogoutClearsLocally() {
        install()
        rule.waitUntil(10000){model.state.value.error.contains("已保留")}
        assertNotNull(saved)
        offline=false;rule.runOnUiThread {model.refreshNow()}
        rule.waitUntil(10000){model.state.value.paired}
        assertEquals("rotated-fixture",saved!!.getString("refresh"))
        offline=true;rule.runOnUiThread {model.logout()}
        rule.waitUntil(10000){!model.state.value.working && model.state.value.error.contains("本机已退出")}
        assertNull(saved);assertEquals("",api.ownerId);assertFalse(model.state.value.authorized)
        assertTrue(model.state.value.error.contains("撤销未确认"))
    }
    @Test fun definiteControlRevocationClearsTrustWithoutSigningOutPlatformAccount() {
        offline=false;install();rule.waitUntil(10000){model.state.value.paired}
        revoked=true;rule.runOnUiThread {model.refreshNow()}
        rule.waitUntil(10000){!model.state.value.paired && !model.trusted}
        assertNull(saved);assertTrue(model.state.value.authorized);assertEquals(owner,api.ownerId)
    }
}
