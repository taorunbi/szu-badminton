package cn.szu.badminton.remote.local

import android.app.*
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.*
import cn.szu.badminton.remote.MainActivity
import kotlinx.coroutines.*
import org.json.JSONObject

/** 仅用户在前台主动启动；无开机启动/WorkManager/自动强杀复活。 */
class LocalBookingService:Service() {
    companion object {
        const val MAX_LIFETIME=20700000L // 5h45，主动留出系统dataSync六小时时限余量。
        private const val CHANNEL="local-booking-v121"
        fun launch(app:Application,id:String){app.startForegroundService(Intent(app,LocalBookingService::class.java).putExtra("task",id))}
    }
    private val scope=MainScope();private var lock:PowerManager.WakeLock?=null
    private var started=false;private var finished=false;private var lastText="";private var lastNotifyAt=0L
    val acceptingTasks:Boolean get()=started && !finished
    override fun onCreate(){super.onCreate();getSystemService(NotificationManager::class.java).createNotificationChannel(NotificationChannel(CHANNEL,"本机预约任务",NotificationManager.IMPORTANCE_LOW))}
    private fun notification(text:String):Notification {
        val open=PendingIntent.getActivity(this,0,Intent(this,MainActivity::class.java),PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val stop=PendingIntent.getService(this,1,Intent(this,LocalBookingService::class.java).setAction("stop"),PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val end=PendingIntent.getService(this,2,Intent(this,LocalBookingService::class.java).setAction("end"),PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        return Notification.Builder(this,CHANNEL).setSmallIcon(cn.szu.badminton.remote.R.drawable.brand_foreground).setContentTitle("深羽有约 · 手机本机")
            .setContentText(text).setStyle(Notification.BigTextStyle().bigText(text)).setContentIntent(open).setOngoing(true).setOnlyAlertOnce(true)
            .addAction(Notification.Action.Builder(null,"停止抢场",stop).build()).addAction(Notification.Action.Builder(null,"结束后台核验",end).build()).build()
    }
    override fun onStartCommand(intent:Intent?,flags:Int,startId:Int):Int {
        val runtime=LocalRuntime.get(application)
        if(intent?.action=="end"){runtime.endBackground();finishHost();return START_NOT_STICKY}
        if(intent?.action=="stop"){runtime.stop();if(!started)finishHost();return START_NOT_STICKY}
        val task=intent?.getStringExtra("task")
        if(task==null){finishHost();return START_NOT_STICKY}
        if(started)return START_NOT_STICKY
        try {
            if(Build.VERSION.SDK_INT>=29)startForeground(121,notification("正在启动本机任务"),ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC) else startForeground(121,notification("正在启动本机任务"))
            started=true
            lock=(getSystemService(POWER_SERVICE) as PowerManager).newWakeLock(PowerManager.PARTIAL_WAKE_LOCK,"szu:local-booking").apply {setReferenceCounted(false);acquire(MAX_LIFETIME)}
            runtime.serviceAttached(this,task)
            scope.launch {delay(MAX_LIFETIME);runtime.endBackground("后台运行时限已到，订单保留，请重新进入核验");finishHost()}
        }catch(_:Exception){runtime.endBackground("Android未允许启动前台服务，本机任务未启动");finishHost()}
        return START_NOT_STICKY
    }
    fun render(snapshot:JSONObject){
        if(!started || finished)return
        val base=snapshot.optString("status")
        val count=snapshot.optInt("query_count",0)
        val text=if(snapshot.optBoolean("busy") && count>0)"$base · 已查询${count}次" else base
        val now=SystemClock.elapsedRealtime()
        if(text!=lastText && (base!=lastText.substringBefore(" · 已查询") || now-lastNotifyAt>=5000L)){
            lastText=text;lastNotifyAt=now
            getSystemService(NotificationManager::class.java).notify(121,notification(text))
        }
    }
    fun paymentAlert(order:NativeOrder){getSystemService(NotificationManager::class.java).notify(122,notification("${order.slot} ${order.court} · 支付剩余不足10分钟，请前往企业微信或内部网办事大厅支付"))}
    fun finishHost(){if(finished)return;finished=true;stopForeground(STOP_FOREGROUND_REMOVE);stopSelf()}
    override fun onTimeout(startId:Int,fgsType:Int){LocalRuntime.get(application).endBackground("Android后台时限已到，任务已停止，订单仍待学校核验");finishHost()}
    override fun onBind(intent:Intent?)=null
    override fun onDestroy(){scope.cancel();lock?.let {if(it.isHeld)it.release()};getSystemService(NotificationManager::class.java).cancel(122);LocalRuntime.peek()?.serviceDetached(this,finished);super.onDestroy()}
}
