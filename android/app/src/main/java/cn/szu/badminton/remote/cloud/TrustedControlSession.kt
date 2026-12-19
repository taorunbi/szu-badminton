package cn.szu.badminton.remote.cloud

import org.json.JSONObject

/** 生产适配Android Keystore；测试使用内存替身。未知响应不能等价于授权失效。 */
interface ControlStore {
    fun load():JSONObject?
    fun save(value:JSONObject?)
}

class TrustedControlSession(private val api:SupabaseClient,private val store:ControlStore,
                            private val now:()->Long=System::currentTimeMillis) {
    private var cached=store.load()?.let { JSONObject(it.toString()) }
    var persistenceWarning=false;private set
    val hasSaved:Boolean get()=cached!=null
    fun metadata():JSONObject?=cached?.let { JSONObject(it.toString()).apply { remove("refresh") } }
    init {
        api.onSessionChanged={
            try { checkpoint() } catch(_:Exception) { persistenceWarning=true }
        }
    }
    private fun write(value:JSONObject) {
        if(cached?.toString()!=value.toString())store.save(value)
        cached=JSONObject(value.toString());persistenceWarning=false
    }
    private fun checkpoint() {
        val value=cached?.let { JSONObject(it.toString()) } ?: return
        if(api.ownerId.isBlank())return
        val owner=value.optString("owner")
        if(owner.isNotBlank() && owner!=api.ownerId) { forgetTrust();return }
        write(value.put("owner",api.ownerId).put("refresh",api.exportRefreshForSecureStorage()))
    }
    suspend fun restore():JSONObject? {
        val value=cached ?: return null
        val expiry=value.optLong("expires")
        if(expiry>0 && expiry<=(now()+value.optLong("server_offset"))/1000) { forgetTrust();return null }
        api.restore(value.getString("refresh"),value.optString("owner").takeIf { it.isNotBlank() })
        // token回执成功即保存，不能等配置/订单等后续读取成功后才保存旋转令牌。
        checkpoint()
        return metadata()
    }
    fun remember(metadata:JSONObject) {
        check(api.ownerId.isNotBlank()) { "请先登录平台" }
        write(JSONObject(metadata.toString()).put("owner",api.ownerId).put("refresh",api.exportRefreshForSecureStorage()))
    }
    fun forgetTrust() {
        store.save(null);cached=null;persistenceWarning=false
    }
    fun rejectOnlyIfDefinitive(error:Throwable):Boolean {
        if(!isDefinitiveAuthFailure(error) && !(error is PlatformFailure && error.reason=="control_revoked"))return false
        forgetTrust()
        if(isDefinitiveAuthFailure(error))api.beginLocalLogout() // 仅清本机内存，不向未知账号发送请求。
        return true
    }
    fun confirmPairing(state:JSONObject):Boolean {
        if(!state.has("paired") || state.get("paired") !is Boolean)
            throw PlatformFailure(0,"invalid_response","授权状态尚未确认，保留本机信任并等待重连。")
        if(!state.getBoolean("paired")) { forgetTrust();return false }
        if(!state.has("trusted") || state.get("trusted") !is Boolean || state.optLong("session_expires")<=0)
            throw PlatformFailure(0,"invalid_response","授权回执未完整，保留本机信任并等待重连。")
        if(!state.getBoolean("trusted"))forgetTrust()
        return true
    }
    fun beginLogout(controlId:String?):suspend()->LogoutResult {
        // 清理顺序保证即使断网/抛错/进程被杀，本地凭据也已清除。
        val finish=try { api.beginLocalLogout(controlId) } finally { forgetTrust() }
        return finish
    }
}
