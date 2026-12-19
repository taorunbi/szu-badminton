package cn.szu.badminton.remote.cloud

import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.io.IOException
import java.net.URLEncoder
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Base64
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

open class PlatformFailure(val status: Int, val reason: String, message: String) : Exception(message)
class PlatformUnknown(status: Int = 0, reason: String = "indeterminate", message: String = "变更结果未知，请按请求编号或任务编号核验后再操作。") : PlatformFailure(status, reason, message)

fun isDefinitiveAuthFailure(error:Throwable):Boolean = error is PlatformFailure && error.reason in setOf(
    "refresh_token_not_found","refresh_token_already_used","session_not_found","session_expired",
    "user_not_found","user_banned","invalid_credentials","auth_denied","identity_mismatch")
data class LogoutResult(val controlRevoked:Boolean,val sessionRevoked:Boolean) {
    val serverConfirmed:Boolean get()=controlRevoked && sessionRevoked
}

/** Sensitive fields are intentionally absent from toString; do not log body/headers. */
class PlatformRequest(val method: String, val path: String, val headers: Map<String, String>, val body: String?) {
    override fun toString() = "PlatformRequest(method=$method)"
}
class PlatformResponse(val status: Int, val body: String, val headers: Map<String, String> = emptyMap()) {
    override fun toString() = "PlatformResponse(status=$status)"
}
fun interface PlatformTransport {
    suspend fun execute(request: PlatformRequest): PlatformResponse
    fun close() {}
}

/** Fixed-origin production transport. No interceptors, redirects, TLS overrides or retry. */
private class OkHttpPlatformTransport(private val base: String) : PlatformTransport {
    private val http = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .retryOnConnectionFailure(false).connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS).writeTimeout(15, TimeUnit.SECONDS).callTimeout(20, TimeUnit.SECONDS).build()

    override suspend fun execute(request: PlatformRequest): PlatformResponse = suspendCancellableCoroutine { continuation ->
        val builder = Request.Builder().url(base + request.path)
        request.headers.forEach { (key, value) -> builder.header(key, value) }
        builder.method(request.method, request.body?.toRequestBody("application/json".toMediaType()))
        val call = http.newCall(builder.build())
        continuation.invokeOnCancellation { call.cancel() }
        call.enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                if (continuation.isActive) continuation.resumeWithException(IOException("Platform connection failed."))
            }
            override fun onResponse(call: Call, response: Response) {
                try {
                    val value = response.use { PlatformResponse(it.code, it.body?.string().orEmpty(), it.headers.toMap()) }
                    if (continuation.isActive) continuation.resume(value)
                } catch (_: IOException) {
                    if (continuation.isActive) continuation.resumeWithException(IOException("Platform response unavailable."))
                }
            }
        })
    }

    override fun close() {
        http.dispatcher.cancelAll()
        http.connectionPool.evictAll()
        http.dispatcher.executorService.shutdown()
    }
}

/** Optional phone control-plane transport. Contains no school API or credential storage. */
class SupabaseClient(baseUrl: String, private val publishableKey: String, transport: PlatformTransport? = null) : AutoCloseable {
    private val transport: PlatformTransport
    private val guard = Any()
    private val authMutex = Mutex()
    private val active = mutableSetOf<Job>()
    @Volatile private var closed = false
    @Volatile private var auth: Session? = null
    @Volatile var serverOffset: Long = 0L
        private set
    private var serial = 0L
    private var epoch = 0L
    var onSessionChanged:(()->Unit)?=null

    private class Session(val owner: String, val access: String, val refresh: String, val session: String,
                          val expiry: Long, val epoch: Long, val revision: Long) {
        override fun toString() = "PlatformSession(redacted)"
    }

    init {
        if (!Regex("https://[a-z0-9]+\\.supabase\\.co(?::443)?/?").matches(baseUrl)) invalid("invalid_url")
        if (!Regex("sb_publishable_[A-Za-z0-9_-]+").matches(publishableKey)) invalid("invalid_key")
        this.transport = transport ?: OkHttpPlatformTransport(baseUrl.removeSuffix("/"))
    }

    val ownerId: String get() = auth?.owner.orEmpty()
    val accessToken: String get() = auth?.access.orEmpty()
    val sessionId: String get() = auth?.session.orEmpty()
    val expiresAt: Long get() = auth?.expiry ?: 0L
    fun exportRefreshForSecureStorage(): String = auth?.refresh.orEmpty()

    private fun ensureOpen() { if (closed) throw PlatformFailure(0, "closed", "平台连接已关闭。") }
    private fun current(): Session { ensureOpen(); return auth ?: throw PlatformFailure(401, "not_authenticated", "请先登录平台。") }
    private fun clear(): Long = synchronized(guard) { auth = null; serial++; epoch++; epoch }

    private suspend fun send(method: String, path: String, body: String? = null, token: String? = null, mutation: Boolean = false): PlatformResponse {
        ensureOpen()
        val headers = mutableMapOf("apikey" to publishableKey)
        if (token != null) headers["Authorization"] = "Bearer $token"
        val request = PlatformRequest(method, path, headers.toMap(), body)
        val response = try {
            coroutineScope {
                val operation = async(start = CoroutineStart.LAZY) { transport.execute(request) }
                synchronized(guard) { ensureOpen(); active.add(operation) }
                try { operation.await() } finally { synchronized(guard) { active.remove(operation) } }
            }
        } catch (error: CancellationException) { throw error }
        catch (_: Exception) {
            if (mutation) throw PlatformUnknown()
            throw PlatformFailure(0, "network_error", "平台连接未完成，请检查网络。")
        }
        ensureOpen()
        response.headers.entries.firstOrNull { it.key.equals("date", ignoreCase = true) }?.value?.let { value ->
            runCatching { ZonedDateTime.parse(value, DateTimeFormatter.RFC_1123_DATE_TIME).toInstant().toEpochMilli() }
                .getOrNull()?.let { serverOffset = it - System.currentTimeMillis() }
        }
        if (mutation && response.status >= 500) throw PlatformUnknown(response.status)
        return response
    }

    private fun fail(response: PlatformResponse, authFailure: Boolean = false): Nothing {
        val known = if (authFailure) runCatching { JSONObject(response.body).optString("code", JSONObject(response.body).optString("error_code")) }.getOrNull() else null
        val business=if(!authFailure)runCatching { JSONObject(response.body).optString("message") }.getOrNull()?.takeIf { it in BUSINESS_MESSAGES } else null
        val message = business ?: when (known) {
            "email_not_confirmed" -> "请先完成邮箱验证，再登录平台。"
            "over_email_send_rate_limit", "over_request_rate_limit" -> "发送或登录请求过于频繁，请稍后重试。"
            "invalid_credentials" -> "平台邮箱或密码不正确。"
            else -> "平台${if (authFailure) "认证" else "请求"}未完成（HTTP ${response.status}）。"
        }
        val reason=if(authFailure) {
            if(response.status in setOf(400,401,403) && known in setOf("refresh_token_not_found","refresh_token_already_used","session_not_found","session_expired","user_not_found","user_banned","invalid_credentials"))known!!
            else if(response.status==401)"auth_denied" else "auth_unavailable"
        } else if(business=="设备不属于本人或登录授权已失效")"control_revoked" else "request_failed"
        throw PlatformFailure(response.status,reason,message)
    }

    /** Decode only for response consistency; signature/authorization remain server-verified. */
    private suspend fun token(grant: String, payload: JSONObject, identityEpoch: Long, expectedOwner: String? = null, expectedSession: String? = null) {
        val response = send("POST", "/auth/v1/token?grant_type=$grant", payload.toString())
        if (response.status !in 200..299) fail(response, true)
        val parsed = try {
            val body = parse(response.body) as? JSONObject ?: error("shape")
            val user = body.getJSONObject("user").get("id") as? String ?: error("owner")
            uuid(user)
            val access = body.get("access_token") as? String ?: error("access")
            val parts = access.split('.')
            require(parts.size == 3 && parts.all { it.isNotEmpty() } && access.length <= 32768 && access.none { it.isWhitespace() })
            val claims = parse(String(Base64.getUrlDecoder().decode(parts[1]), Charsets.UTF_8)) as? JSONObject ?: error("claims")
            val sid = claims.get("session_id") as? String ?: error("session")
            uuid(sid)
            require(claims.get("sub") == user && claims.get("role") == "authenticated")
            if((expectedOwner!=null && expectedOwner!=user) || (expectedSession!=null && expectedSession!=sid))
                throw PlatformFailure(401,"identity_mismatch","平台返回了不同账号或会话，已停止恢复。")
            val refresh = body.get("refresh_token") as? String ?: error("refresh")
            require(refresh.isNotEmpty() && refresh.length <= 32768 && refresh.none { it.isWhitespace() })
            require((body.get("token_type") as? String)?.equals("bearer", true) == true)
            val lifetime = (body.get("expires_in") as? Number)?.toDouble() ?: error("expiry")
            require(lifetime.isFinite() && lifetime > 0 && lifetime * 1000 < Long.MAX_VALUE - System.currentTimeMillis())
            Session(user, access, refresh, sid, System.currentTimeMillis() + (lifetime * 1000).toLong(), identityEpoch, 0)
        } catch (error:PlatformFailure) { throw error }
        catch (_: Exception) { throw PlatformFailure(response.status, "invalid_session", "登录响应未能核验，请稍后重试。") }
        synchronized(guard) {
            ensureOpen()
            if (epoch != identityEpoch) throw PlatformFailure(401, "session_changed", "平台账号已改变，请重新核验操作。")
            serial++
            auth = Session(parsed.owner, parsed.access, parsed.refresh, parsed.session, parsed.expiry, identityEpoch, serial)
        }
        onSessionChanged?.invoke()
    }

    suspend fun signIn(email: String, password: String) = authMutex.withLock {
        ensureOpen(); val identity = clear()
        token("password", JSONObject().put("email", email).put("password", password), identity)
    }

    suspend fun signUp(email: String, password: String): String = authMutex.withLock {
        ensureOpen(); clear()
        val response = send("POST", "/auth/v1/signup", JSONObject().put("email", email).put("password", password).toString())
        if (response.status !in 200..299) fail(response, true)
        if (runCatching { parse(response.body) is JSONObject }.getOrDefault(false).not()) throw PlatformFailure(response.status, "invalid_response", "注册响应未完成，请检查邮箱后确认状态。")
        "注册请求已受理，请检查邮箱完成验证后再登录。"
    }

    suspend fun restore(refreshToken: String, expectedOwner: String? = null) = authMutex.withLock {
        ensureOpen(); val identity = clear()
        if (refreshToken.isBlank()) invalid("invalid_refresh")
        token("refresh_token", JSONObject().put("refresh_token", refreshToken), identity, expectedOwner)
    }

    private suspend fun refresh(expected: Session) = authMutex.withLock {
        val now = current()
        if (now.epoch != expected.epoch) throw PlatformFailure(401, "session_changed", "平台账号已改变，请重新核验操作。")
        if (now.revision != expected.revision) return@withLock
        try { token("refresh_token", JSONObject().put("refresh_token", now.refresh), now.epoch, now.owner, now.session) }
        catch (error: Exception) { if(isDefinitiveAuthFailure(error))clear();throw error }
    }

    suspend fun refreshSession() { refresh(current()) }

    fun beginLocalLogout(controlId:String?=null):suspend()->LogoutResult {
        ensureOpen()
        val previous=synchronized(guard) { val value=auth;clear();value }
        val validControl=controlId!=null && runCatching { uuid(controlId) }.isSuccess
        val started=java.util.concurrent.atomic.AtomicBoolean(false)
        return operation@{
            if(!started.compareAndSet(false,true))throw PlatformFailure(0,"logout_used","退出操作已处理。")
            if(previous==null)return@operation LogoutResult(controlId==null,true)
            var control=controlId==null;var session=false
            if(validControl)try {
                val r=send("POST","/rest/v1/rpc/platform_revoke_control",JSONObject().put("p_control",controlId).toString(),previous.access,true)
                control=r.status in 200..299
            } catch(e:CancellationException){throw e} catch(_:Exception){ /* 不影响本地退出和后续Auth撤销尝试。 */ }
            try {
                val r=send("POST","/auth/v1/logout?scope=local","{}",previous.access,true)
                session=r.status in 200..299
            } catch(e:CancellationException){throw e} catch(_:Exception){ }
            LogoutResult(control,session)
        }
    }

    suspend fun signOut() {
        if(!beginLocalLogout()().sessionRevoked)throw PlatformFailure(0,"remote_logout_unconfirmed","本机已退出，服务端退出未确认。")
    }

    private suspend fun resource(path: String, method: String, body: String?, mutation: Boolean): PlatformResponse {
        val initial = current()
        repeat(2) { attempt ->
            val sent = current()
            if (sent.epoch != initial.epoch) throw PlatformFailure(401, "session_changed", "平台账号已改变，请重新核验操作。")
            val response = send(method, path, body, sent.access, mutation)
            if (auth?.epoch != initial.epoch) {
                if (mutation && response.status != 401) throw PlatformUnknown(response.status, "session_changed")
                throw PlatformFailure(response.status, "session_changed", "平台账号已改变，请重新核验操作。")
            }
            if (response.status == 401) {
                if (attempt == 0) refresh(sent)
                else {
                    authMutex.withLock { if (auth?.revision == sent.revision) clear() }
                    fail(response, true)
                }
            } else {
                if (response.status !in 200..299) fail(response)
                return response
            }
        }
        error("unreachable")
    }

    suspend fun rpc(name: String, payload: JSONObject): JSONObject {
        if (name !in PARAMETERS) invalid("forbidden_rpc")
        val snapshot = try { JSONObject(payload.toString()).also { validatePayload(name, it) } }
            catch (_: Exception) { invalid("invalid_payload") }
        val mutation = name != "platform_pairing_state"
        val response = resource("/rest/v1/rpc/$name", "POST", snapshot.toString(), mutation)
        try {
            if (name in VOID_RPCS && (response.body.isBlank() || response.body.trim() == "null")) return JSONObject()
            return parse(response.body) as? JSONObject ?: error("shape")
        } catch (_: Exception) {
            if (mutation) throw PlatformUnknown(response.status)
            throw PlatformFailure(response.status, "invalid_response", "平台状态响应格式无效。")
        }
    }

    suspend fun rows(table: String, params: Map<String, String> = emptyMap()): JSONArray {
        if (table !in TABLES) invalid("forbidden_table")
        if (!(READ_FIELDS.getValue(table) + READ_OPTIONS).containsAll(params.keys)) invalid("invalid_query")
        val query = params.entries.joinToString("&") { (key, value) -> encode(key) + "=" + encode(value) }
        val response = resource("/rest/v1/$table" + if (query.isEmpty()) "" else "?$query", "GET", null, false)
        try {
            val value = parse(response.body) as? JSONArray ?: error("shape")
            for (index in 0 until value.length()) require(value.get(index) is JSONObject)
            return value
        } catch (_: Exception) { throw PlatformFailure(response.status, "invalid_response", "平台数据响应格式无效。") }
    }

    override fun close() {
        val calls = synchronized(guard) {
            if (closed) return
            closed = true; clear(); serverOffset = 0
            active.toList().also { active.clear() }
        }
        calls.forEach { it.cancel(CancellationException("Platform client closed")) }
        transport.close()
    }

    private companion object {
        val BUSINESS_MESSAGES=setOf("请先加入平台","请填写预约人姓名","配置版本冲突，请刷新后重试","已有同日期的任务或在途订单待核验",
            "绑定电脑不在线或未授权，任务未启动","请先配对此设备，当前会话未获控制授权","当前会话未获此设备控制授权，请重新配对",
            "设备不属于本人或登录授权已失效","目标日期不合法；集中抢场只能预约明天","预约日期选择与目标日期不一致",
            "没有需要停止的任务，或任务状态需先核验","没有待核验的任务，或任务不属于当前账号","仅待核验状态的任务可手动确认解除",
            "登录会话已撤销或失效，请重新登录","平台当前最多接纳50名用户")
        val TABLES = setOf("platform_profiles", "platform_configs", "platform_devices", "platform_tasks")
        val READ_OPTIONS = setOf("select", "order", "limit", "offset", "and", "or")
        val READ_FIELDS = mapOf(
            "platform_profiles" to setOf("owner_id", "joined_at"),
            "platform_configs" to setOf("owner_id", "revision", "settings", "updated_at"),
            "platform_devices" to setOf("id", "owner_id", "auth_session_id", "label", "last_seen", "revoked_at"),
            "platform_tasks" to setOf("id", "owner_id", "request_id", "mode", "device_id", "target_date", "settings", "state", "created_at", "deadline", "updated_at", "lease_token", "lease_until", "snapshot"))
        val PARAMETERS = mapOf(
            "platform_join" to emptySet(), "platform_save_config" to setOf("p_settings", "p_revision"),
            "platform_create_task" to setOf("p_request", "p_mode", "p_device", "p_date", "p_settings"),
            "platform_request_stop" to setOf("p_task"), "platform_acknowledge_review" to setOf("p_task"),
            "platform_revoke_device" to setOf("p_device"),
            "platform_pairing_state" to setOf("p_device"), "platform_pair_device" to setOf("p_device", "p_code", "p_trust", "p_label"),
            "platform_revoke_control" to setOf("p_control"))
        val VOID_RPCS = setOf("platform_revoke_device", "platform_revoke_control")
        val REQUIRED_SETTINGS = setOf("operation_mode", "time_slots", "monitor_duration_seconds", "allow_different_courts", "allow_single_fallback", "display_name", "court_groups")
        val GROUPS = setOf("high", "normal", "low", "excluded")
        fun invalid(reason: String): Nothing = throw PlatformFailure(0, reason, "平台地址、公开密钥或公开参数无效，未发送请求。")
        fun encode(value: String) = URLEncoder.encode(value, "UTF-8")
        fun parse(body: String): Any {
            val tokener = JSONTokener(body)
            val value = tokener.nextValue()
            require(tokener.nextClean() == '\u0000')
            return value
        }
        fun keys(value: JSONObject): Set<String> = value.keys().asSequence().toSet()
        fun uuid(value: Any?) { require(value is String && Regex("[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}").matches(value)) }
        fun text(value: Any?, min: Int, max: Int) { require(value is String && value.codePointCount(0, value.length) in min..max) }
        fun jsonbText(value: Any): String = when (value) {
            is JSONObject -> keys(value).joinToString(", ", "{", "}") { JSONObject.quote(it) + ": " + jsonbText(value.get(it)) }
            is JSONArray -> (0 until value.length()).joinToString(", ", "[", "]") { jsonbText(value.get(it)) }
            is String -> JSONObject.quote(value)
            else -> value.toString()
        }
        fun validatePayload(name: String, value: JSONObject) {
            require(PARAMETERS.getValue(name).containsAll(keys(value)))
            keys(value).forEach { key ->
                val item = value.get(key)
                when (key) {
                    "p_settings" -> validateSettings(item as? JSONObject ?: error("settings"))
                    "p_request", "p_task", "p_device", "p_control" -> if (!(key == "p_device" && name == "platform_create_task" && item == JSONObject.NULL)) uuid(item)
                    "p_revision" -> require(item is Number && item.toString().matches(Regex("[0-9]+")) && item.toString().toLong() >= 0)
                    "p_mode" -> require(item == "windows" || item == "cloud")
                    "p_date" -> { require(item is String && Regex("[0-9]{4}-[0-9]{2}-[0-9]{2}").matches(item)); java.time.LocalDate.parse(item) }
                    "p_label" -> text(item, 1, 60)
                    "p_code" -> require(item is String && Regex("[0-9]{6}").matches(item))
                    "p_trust" -> require(item is Boolean)
                }
            }
        }
        fun validateSettings(value: JSONObject) {
            val fields = keys(value)
            require(fields.containsAll(REQUIRED_SETTINGS) && (REQUIRED_SETTINGS + "date_choice").containsAll(fields))
            require(jsonbText(value).toByteArray(Charsets.UTF_8).size <= 8192)
            require(value.get("operation_mode") in listOf("release", "scavenge"))
            if (value.has("date_choice")) {
                val choice = value.get("date_choice")
                require(choice == "今天" || choice == "明天")
                require(value.get("operation_mode") != "release" || choice == "明天")
            }
            val slots = value.get("time_slots") as? JSONArray ?: error("slots")
            require(slots.length() in 1..2)
            val seenSlots = mutableSetOf<String>()
            for (index in 0 until slots.length()) {
                val slot = slots.get(index)
                require(slot is String && Regex("(?:0[89]|1[0-9]|2[01]):00-(?:09|1[0-9]|2[0-2]):00").matches(slot))
                require(slot.substring(0, 2).toInt() + 1 == slot.substring(6, 8).toInt() && seenSlots.add(slot))
            }
            val duration = value.get("monitor_duration_seconds")
            require(duration is Number && duration.toString() in setOf("900", "1800", "2700", "3600", "5400", "7200", "10800", "14400"))
            require(value.get("allow_different_courts") is Boolean && value.get("allow_single_fallback") is Boolean)
            val name = value.get("display_name") as? String ?: error("name")
            text(name.trim(' '), 1, 50)
            val groups = value.get("court_groups") as? JSONObject ?: error("groups")
            require(keys(groups) == GROUPS)
            val seen = mutableSetOf<String>()
            GROUPS.forEach { group ->
                val courts = groups.get(group) as? JSONArray ?: error("courts")
                require(courts.length() <= 32)
                for (index in 0 until courts.length()) {
                    val court = courts.get(index)
                    require(court is String && Regex("[ABCD][1-8]").matches(court) && seen.add(court))
                }
            }
            require(seen.size == 32)
        }
    }
}
