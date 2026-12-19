package cn.szu.badminton.remote

import kotlinx.coroutines.runBlocking
import okhttp3.OkHttpClient
import okhttp3.Response
import okhttp3.Protocol as HttpProtocol
import okhttp3.ResponseBody.Companion.toResponseBody
import org.junit.Assert.*
import org.junit.Test
import java.io.IOException

class LegacyLogoutTest {
    @Test fun offlineLogoutDetachesCredentialsBeforeNetworkAndReportsUnconfirmedRevocation()=runBlocking {
        val http=OkHttpClient.Builder().addInterceptor { throw IOException("offline fixture") }.build()
        val client=RemoteClient(http);client.base="https://fixture.ngrok-free.dev";client.identity="fixture-A";client.session="grant-A"
        val finish=client.detachLogout()
        assertEquals("",client.identity);assertEquals("",client.session)
        assertFalse(finish())
        http.dispatcher.executorService.shutdown()
    }
    @Test fun detachedLegacyLogoutUsesOldHeadersAndCannotEraseNewLogin()=runBlocking {
        var identity="";var grant=""
        val http=OkHttpClient.Builder().addInterceptor { chain ->
            identity=chain.request().header("Authorization").orEmpty();grant=chain.request().header("X-Device-Session").orEmpty()
            Response.Builder().request(chain.request()).protocol(HttpProtocol.HTTP_1_1).code(200).message("OK").body("{\"ok\":true}".toResponseBody()).build()
        }.build()
        val client=RemoteClient(http);client.base="https://fixture.ngrok-free.dev";client.identity="fixture-A";client.session="grant-A"
        val finish=client.detachLogout();client.identity="fixture-B";client.session="grant-B"
        assertTrue(finish());assertEquals("Bearer fixture-A",identity);assertEquals("grant-A",grant)
        assertEquals("fixture-B",client.identity);assertEquals("grant-B",client.session)
        http.dispatcher.executorService.shutdown()
    }
}
