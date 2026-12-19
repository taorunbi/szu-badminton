package cn.szu.badminton.remote

import android.app.Application
import android.webkit.*
import androidx.test.platform.app.InstrumentationRegistry
import cn.szu.badminton.remote.local.*
import kotlinx.coroutines.*
import okhttp3.*
import okhttp3.ResponseBody.Companion.toResponseBody
import org.json.JSONObject
import org.junit.Test
import org.junit.Assert.*
import java.io.ByteArrayInputStream

/** 真WebView/JQX异步翻页与CookieManager，HTTP全部拦截，不触达学校。 */
class NativeWebViewTest {
    @Test fun orderPageTimeoutIsRecoverableRatherThanCancellingTheWholeTask()=runBlocking {
        val app=InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val browser=withContext(Dispatchers.Main){WebView(app)}
        val source=object:WebViewClient(){override fun shouldInterceptRequest(view:WebView,request:WebResourceRequest)=WebResourceResponse("text/html","UTF-8",ByteArrayInputStream("<body>加载中</body>".toByteArray()))}
        val gateway=NativeSchoolGateway(app,{browser},{true},{},orderSource=source,pageWaitMs=500)
        try {gateway.orders("2030-11-14","2020123456");fail("must not treat loading page as empty orders")}
        catch(e:SchoolUnverified){assertTrue(e.message.orEmpty().contains("超时"))}
        finally {gateway.abortRequests();withContext(Dispatchers.Main){browser.destroy()}}
    }
    @Test fun sameAppSessionAndCompleteRealDomPagingWorkWithoutAnActivityHost()=runBlocking {
        val app=InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as Application
        val uid="2020123456";val date="2030-11-14";var hits=0;val paths=mutableListOf<String>()
        val http=OkHttpClient.Builder().addInterceptor {chain->
            val r=chain.request();synchronized(paths){paths.add(r.url.encodedPath)}
            assertEquals("ehall.szu.edu.cn",r.url.host);assertTrue(r.header("Cookie").orEmpty().contains("fixture_session"))
            val response=if(r.url.encodedPath==LocalSchoolProtocol.openingPath)"""{"code":0,"datas":{"getOpeningRoom":{"rows":[{"WID":"fixture","CGBM":"venue","CDMC":"B6","text":"可预约"}]}}}""" else {
                val text=okio.Buffer().also {r.body!!.writeTo(it)}.readUtf8();assertTrue(text.contains("YYRGH=$uid"));assertTrue(text.contains("PC_OR_PHONE=pc"))
                """{"code":0,"data":{"DHID":"203011131230000001"}}"""
            }
            Response.Builder().request(r).protocol(okhttp3.Protocol.HTTP_1_1).code(200).message("OK").body(response.toResponseBody()).build()
        }.build()
        fun row(id:String,owner:String,role:String)="<tr>"+listOf(id,"$date 19:00:00~$date 20:00:00","2030-11-13 12:30:00","羽毛球场B6","羽毛球","已支付",owner,role).joinToString(""){"<td>$it</td>"}+"</tr>"
        val first=row("203011131230000001",uid,"预约人");val second=row("203011131230000002","2020987654","同行人")
        // 实校有一套不含记录范围的空分页；不能点击全局第一个next。
        val html="<div class=bh-pager style='visibility:hidden'><span class=bh-pager-num>1-1 总记录数 2</span><a pager-flag=next>空分页按钮</a></div>"+listOf("单号","预约时间段","订票时间","场地名称","体育项目","预约状态","预约人工号","类型").joinToString(""){"<div role=columnheader>$it</div>"}+
            "<table><tbody>$first</tbody></table><div class='bh-pager actual-pager'><span class=bh-pager-num>1-1 总记录数 2</span><button pager-flag=next>下一页</button></div>"+
            "<script>document.querySelector('button').onclick=()=>{document.querySelector('.actual-pager .bh-pager-num').textContent='2-2 总记录数 2';setTimeout(()=>document.querySelector('tbody').innerHTML=${JSONObject.quote(second)},180);};</script>"
        val browser=withContext(Dispatchers.Main){WebView(app).apply {
            settings.javaScriptEnabled=true;CookieManager.getInstance().setAcceptCookie(true)
            CookieManager.getInstance().setCookie("https://ehall.szu.edu.cn","fixture_session=offline; Secure; Path=/")
            loadDataWithBaseURL(LocalSchoolProtocol.bookingUrl,"<body>场馆预约<script>window.USER_INFO={userId:'$uid'};</script></body>","text/html","UTF-8",null)
        }}
        val source=object:WebViewClient(){override fun shouldInterceptRequest(view:WebView,request:WebResourceRequest):WebResourceResponse {
            hits++;return WebResourceResponse("text/html","UTF-8",ByteArrayInputStream(html.toByteArray()))
        }}
        val gateway=NativeSchoolGateway(app,{browser},{true},{error("fixture must stay logged in")},http,source)
        try {
            delay(500);assertEquals(uid,gateway.identity())
            val book=gateway.orders(date,uid);assertEquals(1,book.quota.used);assertEquals(1,book.quota.remaining);assertEquals(2,book.orders.size)
            val slot=gateway.availability(date,"19:00-20:00").slots.single();assertEquals("B6",slot.courtName)
            assertTrue(NativeSchoolProtocol.receipt(gateway.submit(NativeSchoolProtocol.submitPayload(uid,"隔离验证",date,slot))) is NativeReceipt.Accepted)
            assertEquals(2,paths.size);assertTrue(hits>0)
        }finally {gateway.abortRequests();http.dispatcher.executorService.shutdown();withContext(Dispatchers.Main){browser.destroy();CookieManager.getInstance().removeAllCookies(null)}}
    }
}
