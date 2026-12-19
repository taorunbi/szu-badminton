package cn.szu.badminton.remote

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import okhttp3.*
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.IOException
import java.security.KeyStore
import java.util.concurrent.TimeUnit
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

class RemoteFailure(val status: Int, val reason: String, val retry: Int, message: String) : Exception(message)

/** 凭据只在用户勾选3天信任后使用Android Keystore加密，不保存学校输入。 */
class DeviceVault(context: Context, private val namespace:String="device") {
    private val prefs = context.getSharedPreferences(namespace, Context.MODE_PRIVATE)
    private val keyName=if(namespace=="device") "szu-device-v1" else "szu-$namespace-v1"
    var url: String
        get() = prefs.getString("url", "") ?: ""
        set(value) { prefs.edit().putString("url", value).apply() }
    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(keyName, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(keyName, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
        }.generateKey()
    }
    fun save(value: JSONObject?) {
        if (value == null) { check(prefs.edit().remove("sealed").commit()) { "无法清除本地加密授权，请重试" }; return }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val bytes = cipher.iv + cipher.doFinal(value.toString().toByteArray(Charsets.UTF_8))
        check(prefs.edit().putString("sealed", Base64.encodeToString(bytes, Base64.NO_WRAP)).commit()) { "无法保存本地加密授权，请重试" }
    }
    fun load(checkExpiry:Boolean=true): JSONObject? = runCatching {
        val data = Base64.decode(prefs.getString("sealed", null) ?: return null, Base64.NO_WRAP)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, data.copyOfRange(0,12))) }
        JSONObject(String(cipher.doFinal(data.copyOfRange(12,data.size)), Charsets.UTF_8))
            .takeIf { it.optString("url") == url && (!checkExpiry || it.optLong("expires") > System.currentTimeMillis()/1000) }
    }.getOrNull()
}

class RemoteClient(val http:OkHttpClient = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .connectTimeout(15,TimeUnit.SECONDS).readTimeout(30,TimeUnit.SECONDS).pingInterval(20,TimeUnit.SECONDS).build()) {
    var base = ""
    var identity = ""
    var session = ""
    fun request(path: String): Request.Builder = Request.Builder().url(base + path)
        .header("Origin", base).header("ngrok-skip-browser-warning", "1")
        .apply { if (identity.isNotBlank()) header("Authorization", "Bearer $identity"); if(session.isNotBlank()) header("X-Device-Session",session) }
    suspend fun call(path: String, data: JSONObject? = null): JSONObject {
        val req = request(path).apply { if (data != null) post(data.toString().toRequestBody("application/json".toMediaType())) }.build()
        return execute(req)
    }
    /** 捕获旧会话后先清内存，远端失败不能阻止本机退出，也不能使用后来登录的账号。 */
    fun detachLogout():suspend()->Boolean {
        val req=if(base.isNotBlank() && identity.isNotBlank())request("/native/logout")
            .post("{}".toRequestBody("application/json".toMediaType())).build() else null
        session="";identity=""
        return {
            if(req==null)true else try { withTimeoutOrNull(8000){execute(req);true} ?: false }
            catch(e:CancellationException){throw e} catch(_:Exception){false}
        }
    }
    private suspend fun execute(req:Request):JSONObject = suspendCancellableCoroutine { continuation ->
            val call = http.newCall(req)
            continuation.invokeOnCancellation { call.cancel() }
            call.enqueue(object : Callback {
                override fun onFailure(call: Call,e: IOException) { if(continuation.isActive) continuation.resumeWithException(IOException("连接未完成，请检查主机与公网连接；不会自动重复下单")) }
                override fun onResponse(call: Call,response: Response) {
                    response.use {
                        val body = it.body?.string().orEmpty()
                        val json = runCatching { JSONObject(body) }.getOrNull()
                        if(!continuation.isActive) return
                        if(!it.isSuccessful || json == null || (json.has("ok") && !json.optBoolean("ok"))) {
                            continuation.resumeWithException(RemoteFailure(it.code,json?.optString("reason").orEmpty(),json?.optInt("retry_after") ?: 0,
                                json?.optString("message")?.takeIf { s -> s.isNotBlank() } ?: "入口认证或连接未完成，请重新进行浏览器认证（HTTP ${it.code}）"))
                        } else continuation.resume(json)
                    }
                }
            })
    }
    suspend fun image(bytes: String) = withContext(Dispatchers.Default) {
        val decoded = Base64.decode(bytes,Base64.DEFAULT)
        android.graphics.BitmapFactory.decodeByteArray(decoded,0,decoded.size)
    }
}
