package cn.szu.badminton.remote.cloud

import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.IOException
import java.util.Base64

class SupabaseClientTest {
    @Test fun temporaryRefreshFailuresRetainTheOriginalSessionForRecovery() = runBlocking {
        for (status in listOf(0,429,503)) {
            val client=SupabaseClient(url,key,fake { if(status==0)throw IOException("offline") else PlatformResponse(status,"{}") })
            client.signIn("a","b");failure { client.refreshSession() }
            assertEquals(owner,client.ownerId);assertEquals("offline-refresh-1",client.exportRefreshForSecureStorage());client.close()
        }
    }
    @Test fun explicitRefreshRevocationClearsButUnknown400DoesNot() = runBlocking {
        for (code in listOf("refresh_token_not_found","session_expired","user_banned")) {
            val client=SupabaseClient(url,key,fake { PlatformResponse(400,JSONObject().put("code",code).toString()) })
            client.signIn("a","b");val error=failure { client.refreshSession() }
            assertEquals("",client.ownerId);assertTrue(error.reason==code);client.close()
        }
        val client=SupabaseClient(url,key,fake { PlatformResponse(400,"{}") });client.signIn("a","b")
        failure { client.refreshSession() };assertEquals(owner,client.ownerId);client.close()
    }
    private val url = "https://offlineproject.supabase.co"
    private val key = "sb_publishable_offline_example"
    private val owner = "11111111-1111-4111-8111-111111111111"
    private val session = "22222222-2222-4222-8222-222222222222"
    private val other = "33333333-3333-4333-8333-333333333333"

    private fun jwt(who: String = owner, sid: String = session, version: Int = 1): String {
        fun part(s: String) = Base64.getUrlEncoder().withoutPadding().encodeToString(s.toByteArray())
        return part("{\"alg\":\"HS256\"}") + "." + part(JSONObject().put("sub", who).put("role", "authenticated").put("session_id", sid).put("version", version).toString()) + ".offline-signature"
    }
    private fun auth(version: Int = 1, who: String = owner, sid: String = session) = JSONObject()
        .put("user", JSONObject().put("id", who)).put("access_token", jwt(who, sid, version))
        .put("refresh_token", "offline-refresh-$version").put("expires_in", 3600).put("token_type", "bearer").toString()
    private fun settings() = JSONObject().put("operation_mode", "scavenge").put("time_slots", JSONArray(listOf("18:00-19:00")))
        .put("monitor_duration_seconds", 900).put("allow_different_courts", true).put("allow_single_fallback", false)
        .put("display_name", "测试名").put("court_groups", JSONObject().put("high", JSONArray(listOf("A1")))
            .put("normal", JSONArray(('A'..'D').flatMap { group -> (1..8).map { "$group$it" } }.filter { it != "A1" }))
            .put("low", JSONArray()).put("excluded", JSONArray()))
    private class Fake(val handler: suspend (PlatformRequest) -> PlatformResponse) : PlatformTransport {
        val requests = mutableListOf<PlatformRequest>()
        var closed = false
        override suspend fun execute(request: PlatformRequest): PlatformResponse { requests.add(request); return handler(request) }
        override fun close() { closed = true }
    }
    private suspend fun failure(block: suspend () -> Unit): PlatformFailure {
        try { block() } catch (error: PlatformFailure) { return error }
        throw AssertionError("Expected safe platform failure")
    }
    private fun fake(handler: suspend (PlatformRequest) -> PlatformResponse = { PlatformResponse(200, "{}") }) = Fake {
        if (it.path.startsWith("/auth/v1/token?grant_type=password")) PlatformResponse(200, auth()) else handler(it)
    }

    @Test fun normalAuthAndResourceHeadersHaveNoCredentialPersistence() = runBlocking {
        val transport = fake { request ->
            assertEquals(key, request.headers["apikey"])
            assertEquals("Bearer " + jwt(), request.headers["Authorization"])
            assertFalse(request.toString().contains("offline-"))
            if (request.path.startsWith("/rest/v1/platform_tasks")) PlatformResponse(200, "[{\"id\":\"public-task\"}]")
            else PlatformResponse(200, "{\"owner_id\":\"$owner\"}")
        }
        val client = SupabaseClient(url, key, transport)
        try {
            val before = System.currentTimeMillis()
            client.signIn("offline@example.test", "offline-password")
            val login = transport.requests.first()
            assertEquals("POST", login.method)
            assertEquals("/auth/v1/token?grant_type=password", login.path)
            assertEquals("offline-password", JSONObject(login.body!!).getString("password"))
            assertFalse(login.headers.containsKey("Authorization"))
            assertFalse(login.toString().contains("offline-password"))
            assertEquals(owner, client.ownerId); assertEquals(session, client.sessionId)
            assertEquals(jwt(), client.accessToken)
            assertEquals("offline-refresh-1", client.exportRefreshForSecureStorage())
            assertTrue(client.expiresAt >= before + 3599000)
            assertTrue(client.expiresAt <= System.currentTimeMillis() + 3601000)
            assertFalse(client.toString().contains(jwt()))
            assertEquals(owner, client.rpc("platform_join", JSONObject()).getString("owner_id"))
            assertEquals(1, client.rows("platform_tasks", mapOf("id" to "eq.a/b ? 中文")).length())
            assertFalse(transport.requests.last().path.contains(" 中文"))
        } finally { client.close() }
    }

    @Test fun signUpNeverAuthenticatesEvenIfResponseContainsTokens() = runBlocking {
        val transport = Fake { request ->
            assertEquals("/auth/v1/signup", request.path)
            assertEquals("offline-password", JSONObject(request.body!!).getString("password"))
            PlatformResponse(200, auth())
        }
        val client = SupabaseClient(url, key, transport)
        assertTrue(client.signUp("offline@example.test", "offline-password").isNotBlank())
        assertEquals("", client.ownerId); assertEquals("", client.exportRefreshForSecureStorage())
        client.close()
    }

    @Test fun restoreUsesOnlyRefreshGrantAndChecksExpectedOwner() = runBlocking {
        val transport = Fake { request ->
            assertEquals("/auth/v1/token?grant_type=refresh_token", request.path)
            assertEquals("secure-store-fixture", JSONObject(request.body!!).getString("refresh_token"))
            assertFalse(JSONObject(request.body).has("password"))
            PlatformResponse(200, auth(2))
        }
        val client = SupabaseClient(url, key, transport)
        client.restore("secure-store-fixture", owner)
        assertEquals("offline-refresh-2", client.exportRefreshForSecureStorage())
        failure { client.restore("secure-store-fixture", other) }
        assertEquals("", client.accessToken)
        client.close()
    }

    @Test fun invalidDestinationsAndNonPublishableKeysNeverConstructTransportRequests() = runBlocking {
        val transport = Fake { error("network forbidden") }
        for (bad in listOf("http://offlineproject.supabase.co", "https://evil.test", "https://offlineproject.supabase.co.evil.test", "$url/path", "$url?x=secret", "$url#x", "https://user:pass@offlineproject.supabase.co", "$url:444")) {
            failure { SupabaseClient(bad, key, transport) }
        }
        for (bad in listOf("", "sb_secret_offline", jwt(), "random")) failure { SupabaseClient(url, bad, transport) }
        assertEquals(0, transport.requests.size)
    }

    @Test fun forbiddenWindowsRpcsAndTablesAreRejectedBeforeRequests() = runBlocking {
        val transport = Fake { error("network forbidden") }
        val client = SupabaseClient(url, key, transport)
        for (name in listOf("platform_register_device", "platform_claim_windows", "platform_update_task", "platform_issue_pairing", "platform_list_controls", "platform_revoke_code", "../platform_join")) failure { client.rpc(name, JSONObject()) }
        for (table in listOf("auth.users", "platform_tasks/../users", "sql")) failure { client.rows(table) }
        assertEquals(0, transport.requests.size); client.close()
    }

    @Test fun authAndDatabaseFailuresAreBoundedAndDoNotEchoResponses() = runBlocking {
        val transport = Fake { PlatformResponse(400, "{\"message\":\"offline-password SECRET-BODY\"}") }
        val client = SupabaseClient(url, key, transport)
        val error = failure { client.signIn("offline@example.test", "offline-password") }
        assertEquals(400, error.status); assertFalse(error.message!!.contains("SECRET")); assertFalse(error.message!!.contains("offline-password"))
        assertEquals("", client.ownerId); assertEquals("", client.exportRefreshForSecureStorage())
        assertFalse(PlatformResponse(400, "SECRET").toString().contains("SECRET"))
        client.close()
    }

    @Test fun malformedSuccessfulAuthCannotEstablishSession() = runBlocking {
        val bodies = listOf("{}", JSONObject(auth()).put("user", JSONObject()).toString(), JSONObject(auth()).put("access_token", "bad").toString(),
            JSONObject(auth()).put("refresh_token", "").toString(), JSONObject(auth()).put("expires_in", "3600").toString(),
            JSONObject(auth()).put("expires_in", -1).toString(), JSONObject(auth()).put("token_type", "other").toString(),
            JSONObject(auth()).put("access_token", jwt(other)).toString(), JSONObject(auth()).put("access_token", jwt(sid = "bad")).toString())
        for (body in bodies) {
            val client = SupabaseClient(url, key, Fake { PlatformResponse(200, body) })
            failure { client.signIn("a", "b") }; assertEquals("", client.accessToken); client.close()
        }
    }

    @Test fun concurrent401sMergeRefreshAndOnlyRetryOnce() = runBlocking {
        val bothOld = CompletableDeferred<Unit>(); var oldCalls = 0; var refreshes = 0
        val transport = fake { request ->
            when {
                request.path.contains("grant_type=refresh_token") -> { refreshes++; yield(); PlatformResponse(200, auth(2)) }
                request.headers["Authorization"] == "Bearer " + jwt() -> {
                    oldCalls++; if (oldCalls == 2) bothOld.complete(Unit); bothOld.await(); PlatformResponse(401, "{}")
                }
                else -> { assertEquals("Bearer " + jwt(version = 2), request.headers["Authorization"]); PlatformResponse(200, "[]") }
            }
        }
        val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
        val result = awaitAll(async { client.rows("platform_tasks") }, async { client.rows("platform_devices") })
        assertEquals(2, result.size); assertEquals(1, refreshes); assertEquals(2, oldCalls)
        assertEquals("offline-refresh-2", client.exportRefreshForSecureStorage()); client.close()
    }

    @Test fun concurrentManualRefreshesDoNotConsumeRotatingTokenTwice() = runBlocking {
        var refreshes = 0
        val transport = fake { request ->
            refreshes++; assertEquals("offline-refresh-1", JSONObject(request.body!!).getString("refresh_token")); delay(10); PlatformResponse(200, auth(2))
        }
        val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
        awaitAll(async { client.refreshSession() }, async { client.refreshSession() })
        assertEquals(1, refreshes); client.close()
    }

    @Test fun refreshMustPreserveOwnerAndSessionAndRejectIdentityChanges() = runBlocking {
        for (body in listOf(auth(2, other), auth(2, sid = other))) {
            val client = SupabaseClient(url, key, fake { PlatformResponse(200, body) }); client.signIn("a", "b")
            failure { client.refreshSession() }; assertEquals("", client.accessToken); assertEquals("", client.exportRefreshForSecureStorage()); client.close()
        }
    }

    @Test fun refreshFailureAndSecond401CannotLoop() = runBlocking {
        for (refreshStatus in listOf(400, 200)) {
            var resources = 0; var refreshes = 0
            val client = SupabaseClient(url, key, fake { request ->
                if (request.path.contains("grant_type=refresh_token")) { refreshes++; PlatformResponse(refreshStatus, if(refreshStatus==400)"{\"code\":\"refresh_token_not_found\"}" else auth(2)) }
                else { resources++; PlatformResponse(401, "{}") }
            })
            client.signIn("a", "b"); failure { client.rows("platform_tasks") }
            assertEquals(1, refreshes); assertEquals(if (refreshStatus == 400) 1 else 2, resources)
            assertEquals("", client.accessToken); client.close()
        }
    }

    @Test fun stale401CannotReplayAsANewLoginOrClearTheNewLogin() = runBlocking {
        val started = CompletableDeferred<Unit>(); val release = CompletableDeferred<Unit>(); var auths = 0; var writes = 0
        val transport = Fake { request ->
            if (request.path.startsWith("/auth/v1/token")) { auths++; PlatformResponse(200, auth(auths, if (auths == 1) owner else other)) }
            else { writes++; started.complete(Unit); release.await(); PlatformResponse(401, "{}") }
        }
        val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
        val task = async { failure { client.rpc("platform_join", JSONObject()) } }
        started.await(); client.signIn("other", "b"); release.complete(Unit); task.await()
        assertEquals(1, writes); assertEquals(other, client.ownerId); assertTrue(client.accessToken.isNotBlank()); client.close()
    }

    @Test fun mutationNetworkServerAndMalformedResponsesNeverReplay() = runBlocking {
        for (kind in listOf("network", "server", "json", "array", "blank")) {
            var writes = 0
            val client = SupabaseClient(url, key, fake { writes++
                when (kind) { "network" -> throw IOException("SECRET network detail"); "server" -> PlatformResponse(503, "SECRET")
                    "json" -> PlatformResponse(200, "invalid SECRET"); "array" -> PlatformResponse(200, "[]"); else -> PlatformResponse(200, "") }
            })
            client.signIn("a", "b"); val error = failure { client.rpc("platform_create_task", JSONObject().put("p_request", owner)) }
            assertTrue(kind, error is PlatformUnknown); assertFalse(error.message!!.contains("SECRET")); assertEquals(1, writes); client.close()
        }
    }

    @Test fun readsAndPairingStateFailuresDoNotBecomeEmptyResults() = runBlocking {
        for (status in listOf(401, 403, 500)) {
            val client = SupabaseClient(url, key, fake { PlatformResponse(status, "SECRET") }); client.signIn("a", "b")
            val error = failure { client.rows("platform_tasks") }; assertFalse(error is PlatformUnknown); assertFalse(error.message!!.contains("SECRET")); client.close()
        }
        val client = SupabaseClient(url, key, fake { throw IOException("SECRET") }); client.signIn("a", "b")
        assertFalse(failure { client.rpc("platform_pairing_state", JSONObject().put("p_device", owner)) } is PlatformUnknown); client.close()
    }

    @Test fun pairFailureIsAnExplicitBusinessResultWithReasonAndRetryAfter() = runBlocking {
        val transport = fake { request ->
            val body = JSONObject(request.body!!); assertEquals("012345", body.getString("p_code")); assertEquals(true, body.getBoolean("p_trust"))
            PlatformResponse(200, "{\"ok\":false,\"reason\":\"invalid_code\",\"retry_after\":30}")
        }
        val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
        val result = client.rpc("platform_pair_device", JSONObject().put("p_device", owner).put("p_code", "012345").put("p_trust", true).put("p_label", "offline phone"))
        assertFalse(result.getBoolean("ok")); assertEquals("invalid_code", result.getString("reason")); assertEquals(30, result.getInt("retry_after")); client.close()
    }

    @Test fun privateSettingsAndUnknownTopLevelParametersNeverLeaveClient() = runBlocking {
        val bad = listOf(
            JSONObject().put("credentials", JSONObject().put("pwd", "offline-school-password")),
            settings().put("credentials", JSONObject().put("pwd", "offline-school-password")),
            settings().put("time_slots", JSONArray().put(JSONObject().put("name", "JSESSIONID").put("value", "offline-school-session"))),
            settings().put("display_name", JSONObject().put("pwd", "offline-school-password")),
            settings().put("allow_single_fallback", 1), settings().put("monitor_duration_seconds", true),
            settings().put("court_groups", JSONObject().put("high", JSONArray())), settings().put("time_slots", JSONArray(listOf("18:00-20:00"))),
            settings().put("time_slots", JSONArray(listOf("18:00-19:00", "18:00-19:00"))), settings().put("raw", JSONArray())
        )
        val transport = fake { error("resource network forbidden") }; val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
        for (value in bad) { val e = failure { client.rpc("platform_save_config", JSONObject().put("p_settings", value).put("p_revision", 0)) }; assertFalse(e.message!!.contains("offline-school")) }
        failure { client.rpc("platform_join", JSONObject().put("raw", "offline-secret")) }
        failure { client.rpc("platform_create_task", JSONObject().put("p_snapshot", JSONObject())) }
        assertEquals(1, transport.requests.size); client.close()
    }

    @Test fun optionalDateChoiceAllowsOldSettingsAndRejectsInvalidChoicesLocally() = runBlocking {
        var posts = 0
        val transport = fake { posts++; PlatformResponse(200, "{}") }; val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
        for (value in listOf(settings(), settings().put("date_choice", "今天"), settings().put("date_choice", "明天"), settings().put("operation_mode", "release").put("date_choice", "明天"))) {
            client.rpc("platform_save_config", JSONObject().put("p_settings", value).put("p_revision", 0))
        }
        assertEquals(4, posts)
        for (value in listOf(settings().put("date_choice", "other"), settings().put("date_choice", true), settings().put("operation_mode", "release").put("date_choice", "今天"))) {
            failure { client.rpc("platform_save_config", JSONObject().put("p_settings", value)) }
        }
        assertEquals(4, posts); client.close()
    }

    @Test fun pairingParametersAreStrictAndVoidRevokeIsSupported() = runBlocking {
        var posts = 0
        val transport = fake { posts++; PlatformResponse(204, "") }; val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
        for (value in listOf(JSONObject().put("p_device", owner).put("p_code", "１２３４５６"), JSONObject().put("p_device", owner).put("p_code", "123456").put("p_trust", "true"), JSONObject().put("p_device", owner).put("p_code", "123456").put("p_label", "x".repeat(61)))) {
            failure { client.rpc("platform_pair_device", value) }
        }
        failure { client.rpc("platform_pairing_state", JSONObject().put("p_device", owner).put("raw", JSONObject())) }
        assertEquals(0, posts)
        assertEquals(0, client.rpc("platform_revoke_control", JSONObject().put("p_control", owner)).length())
        assertEquals(1, posts)
        failure { client.rpc("platform_acknowledge_review", JSONObject().put("p_task", "not-a-uuid")) }
        failure { client.rpc("platform_acknowledge_review", JSONObject().put("p_task", owner).put("extra", true)) }
        assertEquals(1, posts); client.close()
    }

    @Test fun serverDateOffsetAndSafeDatabaseErrorsAreReported() = runBlocking {
        val client = SupabaseClient(url, key, Fake { PlatformResponse(200, auth(), mapOf("Date" to "Wed, 12 Nov 2025 00:00:00 GMT")) })
        client.signIn("a", "b"); assertTrue(client.serverOffset < -1000); client.close()
        val c2 = SupabaseClient(url, key, fake { PlatformResponse(400, "{\"code\":\"P0001\",\"message\":\"SECRET SQL detail\"}") }); c2.signIn("a", "b")
        val error = failure { c2.rpc("platform_join", JSONObject()) }; assertEquals(400, error.status); assertFalse(error.message!!.contains("SECRET")); c2.close()
    }

    @Test fun signOutIsLocalAndClearsMemoryEvenOnFailure() = runBlocking {
        for (status in listOf(204, 500)) {
            val transport = fake { request -> assertEquals("/auth/v1/logout?scope=local", request.path); PlatformResponse(status, "") }
            val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
            if (status == 204) client.signOut() else failure { client.signOut() }
            assertEquals("", client.ownerId); assertEquals("", client.exportRefreshForSecureStorage()); client.close()
        }
    }

    @Test fun callerCancellationPropagatesAndDoesNotBecomeRetryableFailure() = runBlocking {
        val started = CompletableDeferred<Unit>(); var cancelled = false
        val transport = fake { started.complete(Unit); try { awaitCancellation() } finally { cancelled = true } }
        val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
        val request = launch { client.rows("platform_tasks") }; started.await(); request.cancelAndJoin()
        assertTrue(cancelled); assertEquals(2, transport.requests.size); client.close()
    }

    @Test fun closeCancelsInflightAuthAndCannotRestoreTokensAfterClosure() = runBlocking {
        val started = CompletableDeferred<Unit>(); var cancelled = false
        val transport = Fake { started.complete(Unit); try { awaitCancellation() } finally { cancelled = true } }
        val client = SupabaseClient(url, key, transport)
        val request = launch { client.signIn("a", "b") }; started.await(); client.close(); request.join()
        assertTrue(cancelled); assertTrue(transport.closed); assertEquals("", client.accessToken); assertEquals("", client.exportRefreshForSecureStorage())
        failure { client.signIn("a", "b") }; assertEquals(1, transport.requests.size)
    }

    @Test fun oversizedJsonbSettingsAndCredentialQueryKeysHaveZeroResourceRequests() = runBlocking {
        val transport = fake { error("resource network forbidden") }
        val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
        // Compact JSON fits, but PostgreSQL jsonb's comma/colon spaces exceed 8192.
        val value = settings()
        val overhead = value.toString().toByteArray(Charsets.UTF_8).size
        value.put("display_name", " ".repeat(8191 - overhead) + "测试名")
        assertEquals(8191, value.toString().toByteArray(Charsets.UTF_8).size)
        failure { client.rpc("platform_save_config", JSONObject().put("p_settings", value)) }
        failure { client.rows("platform_tasks", mapOf("password" to "offline-school-password")) }
        failure { client.rows("platform_tasks", mapOf("credentials" to "offline-school-session")) }
        assertEquals(1, transport.requests.size); client.close()
    }

    @Test fun redirectedResourcesAndMalformedReadsAreSafeFailures() = runBlocking {
        for (response in listOf(PlatformResponse(307, "SECRET", mapOf("Location" to "https://evil.test")), PlatformResponse(200, "{}"), PlatformResponse(200, "[false]"))) {
            val transport = fake { response }; val client = SupabaseClient(url, key, transport); client.signIn("a", "b")
            val error = failure { client.rows("platform_tasks") }; assertFalse(error.message!!.contains("SECRET"))
            assertEquals(2, transport.requests.size); client.close()
        }
    }
}
