package cn.szu.badminton.remote.local

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import cn.szu.badminton.remote.BookingControls
import org.json.JSONObject

/** UI只是进程级服务的观察者，Activity销毁不拥有或取消执行器。 */
class LocalModel(application:Application):AndroidViewModel(application),BookingControls {
    private val runtime=LocalRuntime.get(application)
    val state=runtime.state;val notices=runtime.notices
    val serverOffset:Long get()=runtime.serverOffset
    fun openSchool()=runtime.openSchool()
    fun foreground(value:Boolean){runtime.foreground=value}
    fun endBackground()=runtime.endBackground()
    override suspend fun saveAwait(booking:JSONObject,expectedRevision:Int)=runtime.saveAwait(booking,expectedRevision)
    override fun move(court:String,group:String,index:Int)=runtime.move(court,group,index)
    override fun start(expectedRevision:Int)=runtime.start(expectedRevision)
    override fun stop()=runtime.stop()
    override fun payment(id:String)=runtime.payment(id)
    override fun decide(id:String,answer:Boolean)=runtime.decide(id,answer)
}
