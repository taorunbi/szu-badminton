package cn.szu.badminton.remote

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.viewModels
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.boundsInRoot
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject
import java.time.OffsetDateTime

private val Teal=Color(0xff0f766e)
private val Background=Color(0xfff2f7f6)
private val Muted=Color(0xff52696b)

class MainActivity:ComponentActivity() {
    private val model:RemoteModel by viewModels()
    private val cloud:cn.szu.badminton.remote.cloud.CloudModel by viewModels()
    private val local:cn.szu.badminton.remote.local.LocalModel by viewModels()
    override fun onCreate(savedInstanceState:Bundle?) {
        super.onCreate(savedInstanceState)
        intent.data?.let { model.oauthResult(it) }
        setContent { MaterialTheme(colorScheme=lightColorScheme(primary=Teal,secondary=Teal,secondaryContainer=Color(0xffdaf0ea),onSecondaryContainer=Teal,background=Background,surface=Color.White)) { UnifiedApp(cloud,local) { RemoteApp(model) } } }
    }
    override fun onNewIntent(intent:Intent) { super.onNewIntent(intent);setIntent(intent);intent.data?.let { model.oauthResult(it) } }
    override fun onStart() { super.onStart();cloud.modeEnabled(getSharedPreferences("execution-mode",0).getString("mode","local")!="local");cloud.foreground(true);local.foreground(true) }
    override fun onStop() { model.foreground(false);cloud.foreground(false);local.foreground(false);super.onStop() }
}

@Composable internal fun RemoteApp(model:RemoteModel) {
    val lifecycle=androidx.lifecycle.compose.LocalLifecycleOwner.current.lifecycle
    DisposableEffect(model,lifecycle) {
        val observer=androidx.lifecycle.LifecycleEventObserver { _,event ->
            if(event==androidx.lifecycle.Lifecycle.Event.ON_START)model.foreground(true)
            if(event==androidx.lifecycle.Lifecycle.Event.ON_STOP)model.foreground(false)
        }
        lifecycle.addObserver(observer)
        onDispose { lifecycle.removeObserver(observer);model.foreground(false) }
    }
    val state by model.state.collectAsState()
    var tab by remember { mutableIntStateOf(if(state.paired)0 else 3) }
    LaunchedEffect(state.paired) { if(state.paired)tab=0 }
    val snack=remember { SnackbarHostState() }
    val scope=rememberCoroutineScope()
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    LaunchedEffect(Unit) { while(true) { now=System.currentTimeMillis()+model.serverOffset;delay(1000) } }
    LaunchedEffect(model) {
        var notification:kotlinx.coroutines.Job?=null
        model.notices.receiveAsFlowCompat { notice ->
            notification?.cancel();snack.currentSnackbarData?.dismiss()
            notification=launch { kotlinx.coroutines.withTimeoutOrNull(5000) { snack.showSnackbar(notice.message,"关闭",withDismissAction=true,duration=SnackbarDuration.Indefinite) } }
        }
    }
    Scaffold(containerColor=Background,
        snackbarHost={ SnackbarHost(snack) { data -> Snackbar(data,containerColor=Color(0xffe1f3ee),contentColor=Color(0xff183f3b),actionColor=Teal) } },
        bottomBar={ NavigationBar(containerColor=Color.White) {
            listOf("预约" to "◷","场地" to "▦","记录" to "✓","设置" to "⚙").forEachIndexed { i,(title,icon) ->
                NavigationBarItem(selected=tab==i,onClick={tab=i},icon={Text(icon,fontSize=23.sp)},label={Text(title)})
            }
        } }
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).padding(horizontal=16.dp)) {
            Row(Modifier.fillMaxWidth().padding(vertical=14.dp),verticalAlignment=Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) { Text("深羽有约",fontSize=24.sp,fontWeight=FontWeight.Bold,color=Teal);Text("深大羽毛球智能预约助手",fontSize=12.sp,color=Muted) }
                Text(if(state.connected) "● 已连接" else "○ 未连接",color=if(state.connected) Teal else Muted,fontSize=13.sp)
            }
            if(!state.connected) Info(if(state.authorized) "连接尚未同步。手机断线不会停止电脑任务；主机离线时无法继续抢场。" else "请先在设置中连接电脑，完成本人认证和设备配对。")
            if(state.error.isNotBlank()) Text(state.error,color=Color(0xffa43737),fontSize=13.sp,modifier=Modifier.padding(vertical=6.dp))
            Box(Modifier.weight(1f)) {
                when(tab) {
                    0 -> BookingScreen(model,state,now)
                    1 -> CourtsScreen(model,state)
                    2 -> RecordsScreen(model,state,now)
                    else -> SettingsScreen(model,state,now)
                }
            }
        }
    }
    state.school?.let { SchoolDialog(model,it) }
    val decisions=state.snapshot.optJSONObject("decisions") ?: JSONObject()
    val decisionId=decisions.keys().asSequence().firstOrNull()
    if(decisionId!=null) {
        val decision=decisions.getJSONObject(decisionId)
        val remaining=(epoch(decision.optString("deadline"))-now)/1000
        if(remaining>=0) AlertDialog(onDismissRequest={model.decide(decisionId,false)},title={Text("是否继续抢这个时段？")},
            text={Text("学校已确认 ${decision.optString("time_slot")} 取消预约。${remaining+1} 秒内未选择将默认不再抢。")},
            confirmButton={TextButton(onClick={model.decide(decisionId,true)}){Text("继续抢")}},dismissButton={TextButton(onClick={model.decide(decisionId,false)}){Text("不再抢")}})
    }
}

private suspend fun <T> kotlinx.coroutines.channels.ReceiveChannel<T>.receiveAsFlowCompat(block:suspend kotlinx.coroutines.CoroutineScope.(T)->Unit) = kotlinx.coroutines.coroutineScope { for(item in this@receiveAsFlowCompat) block(item) }
private fun epoch(value:String)=runCatching { OffsetDateTime.parse(value).toInstant().toEpochMilli() }.getOrDefault(0L)
private fun JSONObject.strings(key:String):List<String> = optJSONArray(key)?.let { array -> (0 until array.length()).map { array.optString(it) } } ?: emptyList()
private fun JSONObject.objects(key:String):List<JSONObject> = optJSONArray(key)?.let { array -> (0 until array.length()).mapNotNull { array.optJSONObject(it) } } ?: emptyList()
private fun clone(value:JSONObject)=JSONObject(value.toString())
@Composable private fun Panel(title:String,content:@Composable ColumnScope.()->Unit) {
    Card(Modifier.fillMaxWidth().padding(bottom=12.dp),shape=RoundedCornerShape(18.dp),colors=CardDefaults.cardColors(containerColor=Color.White)) {
        Column(Modifier.padding(16.dp),verticalArrangement=Arrangement.spacedBy(10.dp)) { Text(title,fontWeight=FontWeight.SemiBold,fontSize=17.sp);content() }
    }
}
@Composable private fun Info(text:String) { Text(text,color=Muted,fontSize=13.sp,modifier=Modifier.fillMaxWidth().background(Color(0xffe6f1ee),RoundedCornerShape(12.dp)).padding(12.dp)) }
@Composable private fun PolicySwitch(label:String,checked:Boolean,enabled:Boolean,onChange:(Boolean)->Unit) {
    Row(verticalAlignment=Alignment.CenterVertically) {
        Text(label,Modifier.weight(1f))
        Text(if(checked)"已开启" else "已关闭",fontSize=12.sp,color=if(checked)Teal else Muted,modifier=Modifier.padding(end=8.dp))
        Switch(checked,onChange,enabled=enabled,colors=SwitchDefaults.colors(
            checkedThumbColor=Color.White,checkedTrackColor=Teal,
            disabledCheckedThumbColor=Color.White,disabledCheckedTrackColor=Color(0xff4b9d91),disabledCheckedBorderColor=Color(0xff4b9d91),
            disabledUncheckedThumbColor=Color(0xff7e9290),disabledUncheckedTrackColor=Color(0xffe2e9e7),disabledUncheckedBorderColor=Color(0xffa4b5b0)))
    }
}
@OptIn(ExperimentalMaterial3Api::class)
@Composable private fun Pick(label:String,value:String,options:List<String>,enabled:Boolean=true,onPick:(String)->Unit) {
    var expanded by remember { mutableStateOf(false) }
    ExposedDropdownMenuBox(expanded=expanded,onExpandedChange={if(enabled)expanded=it}) {
        OutlinedTextField(value,onValueChange={},readOnly=true,label={Text(label)},modifier=Modifier.fillMaxWidth().menuAnchor(ExposedDropdownMenuAnchorType.PrimaryNotEditable,enabled),
            trailingIcon={ExposedDropdownMenuDefaults.TrailingIcon(expanded)},colors=OutlinedTextFieldDefaults.colors(disabledTextColor=Color(0xff263e40)),enabled=enabled)
        ExposedDropdownMenu(expanded,onDismissRequest={expanded=false}) { options.forEach { option -> DropdownMenuItem(text={Text(option)},onClick={expanded=false;onPick(option)}) } }
    }
}

@Composable internal fun BookingScreen(model:BookingControls,state:ScreenState,now:Long) {
    val prefs=state.snapshot.optJSONObject("preferences") ?: JSONObject()
    val saved=prefs.optJSONObject("booking") ?: JSONObject()
    var draft by remember { mutableStateOf(clone(saved)) }
    var dirty by remember { mutableStateOf(false) }
    var draftRevision by remember { mutableIntStateOf(prefs.optInt("revision")) }
    var preview by remember { mutableStateOf(false) }
    var confirmReviewClear by remember { mutableStateOf(false) }
    var previewRevision by remember { mutableIntStateOf(-1) }
    var previewData by remember { mutableStateOf(JSONObject()) }
    var previewExcluded by remember { mutableStateOf("") }
    val editScope=rememberCoroutineScope()
    LaunchedEffect(prefs.optInt("revision"),dirty) { if(!dirty) { draft=clone(saved);draftRevision=prefs.optInt("revision") } }
    LaunchedEffect(draft.toString(),dirty) { if(dirty) { delay(650);if(model.saveAwait(clone(draft),draftRevision))dirty=false } }
    fun edit(key:String,value:Any) { if(!dirty)draftRevision=prefs.optInt("revision");draft=clone(draft).put(key,value);dirty=true }
    val enabled=state.connected && state.paired && !state.working && !state.snapshot.optBoolean("busy")
    val slots=state.snapshot.strings(if(draft.optString("date_choice")=="今天") "today_time_slots" else "time_slots")
    val selected=draft.strings("time_slots")
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        Panel("运行状态") {
            Text(if(state.snapshot.optJSONObject("result")?.objects("records")?.isNotEmpty()==true) state.snapshot.optString("result_heading") else state.snapshot.optString("status","尚未启动"),color=Teal,fontWeight=FontWeight.Bold,fontSize=19.sp)
            Text("学校登录：${state.snapshot.optString("login_status","未检测")}",fontSize=14.sp,color=Muted)
            if(state.snapshot.optString("local_task_date").isNotBlank())Text("本次任务日期：${state.snapshot.optString("local_task_date")}",fontSize=13.sp,color=Muted)
            if(draft.optString("operation_mode")!="scavenge") {
                val remaining=(epoch(state.snapshot.optString("release_at"))-now)/1000
                val allDone=state.snapshot.optJSONObject("result")?.let { it.objects("records").isNotEmpty() && it.strings("missing").isEmpty() } ?: false
                Text(if(allDone) "目标已预约，请查看记录" else if(remaining>0) "预计放场 ${remaining/3600}小时${remaining%3600/60}分${remaining%60}秒" else if(state.snapshot.optBoolean("busy")) "正在监测放场" else "监测未启动或已停止",fontSize=13.sp,color=Muted)
            }
            val result=state.snapshot.optJSONObject("result")
            if(result?.optString("monitor_deadline_at")?.isNotBlank()==true && state.snapshot.optBoolean("busy")) {
                val remaining=((epoch(result.optString("monitor_deadline_at"))-now)/1000).coerceAtLeast(0)
                Text("本次监测剩余 ${remaining/60}分${remaining%60}秒",color=Muted)
            }
            if(state.snapshot.optBoolean("busy")) LinearProgressIndicator(Modifier.fillMaxWidth())
            if(state.snapshot.optString("execution_mode")=="local" && state.snapshot.optBoolean("busy")) {
                val queryCount=state.snapshot.optInt("query_count",0)
                val lastQueryAt=state.snapshot.optLong("last_query_at",0L)
                val lastQueryMs=state.snapshot.optLong("last_query_ms",0L)
                if(queryCount>0 && lastQueryAt>0L) {
                    val staleSec=((now-lastQueryAt)/1000).coerceAtLeast(0)
                    Text("查询健康：累计 $queryCount 次 · ${staleSec}秒前响应（${lastQueryMs}ms）",fontSize=12.sp,color=Muted)
                    if(staleSec>=15 && state.snapshot.optString("state")=="monitoring") {
                        Text("疑似被系统冻结：已超过 ${staleSec} 秒无新查询响应，请检查后台电量策略。",fontSize=12.sp,color=Color(0xffa43737),fontWeight=FontWeight.SemiBold)
                    }
                }
            }
            if(state.snapshot.optString("state")=="needs_review" && state.connected && state.paired) {
                OutlinedButton(onClick={confirmReviewClear=true},enabled=!state.working,modifier=Modifier.fillMaxWidth()) {
                    Text("我已核对学校订单 · 解除待核验")
                }
            }
        }
        Panel("预约什么时间") {
            Pick("预约模式",if(draft.optString("operation_mode")=="scavenge") "持续捡漏" else "集中抢场",listOf("集中抢场","持续捡漏"),enabled) {
                edit("operation_mode",if(it=="持续捡漏") "scavenge" else "release");if(it=="集中抢场")edit("date_choice","明天")
            }
            val scavenge=draft.optString("operation_mode")=="scavenge"
            Pick("预约日期",draft.optString("date_choice","明天"),if(scavenge) listOf("今天","明天") else listOf("明天"),enabled) {
                edit("date_choice",it)
                if(it=="今天") { val possible=state.snapshot.strings("today_time_slots");val kept=selected.filter { s -> s in possible };edit("time_slots",JSONArray(if(kept.isEmpty())possible.take(2)else kept)) }
            }
            if(draft.optString("date_choice")=="今天" && slots.isEmpty()) Info("今天已无尚未开场的可选时段，请选择明天。")
            Text(if(draft.optString("date_choice")=="今天") state.snapshot.optString("today") else state.snapshot.optString("tomorrow"),fontSize=13.sp,color=Muted)
            Pick("时间段一",selected.firstOrNull().orEmpty(),slots.filter { it!=selected.getOrNull(1) },enabled) { edit("time_slots",JSONArray(listOfNotNull(it,selected.getOrNull(1)))) }
            Pick("时间段二（可不选）",selected.getOrNull(1) ?: "不选第二时段",listOf("不选第二时段")+slots.filter { it!=selected.firstOrNull() },enabled) {
                edit("time_slots",JSONArray(listOfNotNull(selected.firstOrNull(),it.takeIf { it!="不选第二时段" })))
            }
            if(scavenge) Pick("持续监测时长","${draft.optInt("monitor_duration_seconds",1800)/60}分钟",state.snapshot.optJSONArray("durations")?.let { a -> (0 until a.length()).map { "${a.optInt(it)/60}分钟" } } ?: emptyList(),enabled) { edit("monitor_duration_seconds",it.removeSuffix("分钟").toInt()*60) }
            OutlinedTextField(draft.optString("display_name"),{edit("display_name",it)},label={Text("预约人真实姓名 *")},singleLine=true,readOnly=!enabled,isError=draft.optString("display_name").isBlank(),modifier=Modifier.fillMaxWidth())
            PolicySwitch("允许不同场地",draft.optBoolean("allow_different_courts",true),enabled){edit("allow_different_courts",it)}
            PolicySwitch("允许单时段保底",draft.optBoolean("allow_single_fallback",true),enabled){edit("allow_single_fallback",it)}
            Text("优先预约两个时段；暂时无法同时预约时，可先抢一个并继续寻找另一个。",fontSize=13.sp,color=Muted)
            if(!enabled && state.snapshot.optBoolean("busy")) Info("任务运行中，预约配置已锁定；场地偏好仍可实时调整。")
            if(state.working) Text("正在同步配置…",fontSize=13.sp,color=Teal)
            else if(dirty) {
                TextButton(onClick={editScope.launch { if(model.saveAwait(clone(draft),draftRevision))dirty=false }}){Text("配置尚未保存 · 点击重试")}
                if(draftRevision!=prefs.optInt("revision")) TextButton(onClick={dirty=false;draft=clone(saved);draftRevision=prefs.optInt("revision")}){Text("其他设备已更新 · 恢复最新设置")}
            }
        }
        Row(Modifier.fillMaxWidth().padding(bottom=16.dp),horizontalArrangement=Arrangement.spacedBy(12.dp)) {
            Button(onClick={previewRevision=prefs.optInt("revision");previewData=clone(draft);previewExcluded=prefs.optJSONObject("groups")?.strings("excluded").orEmpty().joinToString();preview=true},enabled=enabled && !dirty && draft.optString("display_name").isNotBlank(),modifier=Modifier.weight(1f).height(54.dp),shape=RoundedCornerShape(14.dp)) { Text(state.snapshot.optString("start_label","开始抢场")) }
            OutlinedButton(onClick={model.stop()},enabled=state.connected && state.paired && !state.working && state.snapshot.optBoolean("busy"),modifier=Modifier.weight(1f).height(54.dp),shape=RoundedCornerShape(14.dp),colors=ButtonDefaults.outlinedButtonColors(contentColor=Color(0xffb43d49))) { Text("停止监测") }
        }
    }
    if(confirmReviewClear) AlertDialog(onDismissRequest={confirmReviewClear=false},title={Text("确认解除待核验状态？")},text={
        Text("仅在您已前往学校“我的预约”确认订单状态后解除。此操作不会取消任何学校订单，解除后可重新发起同日期远控任务。")
    },confirmButton={TextButton(onClick={confirmReviewClear=false;model.acknowledgeReview()}){Text("已核对，确认解除")}},dismissButton={TextButton(onClick={confirmReviewClear=false}){Text("取消")}})
    if(preview) AlertDialog(onDismissRequest={preview=false},title={Text("确认预约方案")},text={Column(verticalArrangement=Arrangement.spacedBy(8.dp)) {
        Text("${previewData.optString("date_choice")} · ${previewData.strings("time_slots").joinToString(" / ")}")
        if(state.snapshot.optString("execution_mode")=="local")Text("确认后将由手机独立提交预约，请自行支付。",fontSize=13.sp,color=Muted)
        Text(if(previewData.strings("time_slots").size==2) "优先同一场地；允许不同场地：${if(previewData.optBoolean("allow_different_courts"))"是" else "否"}" else "预约一个目标时段")
        Text("单时段保底：${if(previewData.optBoolean("allow_single_fallback")) "开启" else "关闭"}")
        Text("禁止预约：${previewExcluded.ifBlank { "无" }}")
        if(state.snapshot.optString("state")=="interrupted" && state.snapshot.optString("local_task_date").isNotBlank())Text("恢复任务将核验 ${state.snapshot.optString("local_task_date")} 的原场次，沿用原截止时间。",fontSize=13.sp,color=Muted)
        if(previewData.optString("operation_mode")=="scavenge") Text("持续监测：${previewData.optInt("monitor_duration_seconds")/60}分钟")
        if(previewRevision!=prefs.optInt("revision")) Text("配置已被另一设备更新，请返回重新预览。",color=Color(0xffa43737))
        Text("开场前30分钟内及开场后的预约不可取消。付款需你本人完成。",fontSize=13.sp,color=Muted)
    }},confirmButton={TextButton(onClick={preview=false;model.start(previewRevision)},enabled=enabled && previewRevision==prefs.optInt("revision")){Text("确认开始")}},dismissButton={TextButton(onClick={preview=false}){Text("返回修改")}})
}

@Composable internal fun CourtsScreen(model:BookingControls,state:ScreenState) {
    val groups=state.snapshot.optJSONObject("preferences")?.optJSONObject("groups") ?: JSONObject()
    val labels=linkedMapOf("high" to "最高优先","normal" to "普通优先","low" to "最低优先","excluded" to "禁止预约")
    var selected by remember { mutableStateOf("") }
    var dragging by remember { mutableStateOf("") }
    val bounds=remember { mutableMapOf<String,Rect>() }
    val groupBounds=remember { mutableMapOf<String,Rect>() }
    var dragPoint by remember { mutableStateOf(Offset.Zero) }
    val enabled=state.connected && state.paired && !state.working
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        Info(if(dragging.isNotBlank()) "正在移动 $dragging，松手放入目标分组" else "长按拖动排序，或点击场地选择分组与位置。修改自动保存并同步电脑。")
        Spacer(Modifier.height(12.dp))
        labels.forEach { (key,label) ->
            Column(Modifier.fillMaxWidth().padding(bottom=12.dp).onGloballyPositioned { groupBounds[key]=it.boundsInRoot() }
                .background(if(key=="excluded")Color(0xfffff4f2)else Color.White,RoundedCornerShape(16.dp))
                .border(1.dp,if(key=="excluded")Color(0xffedc7c1) else Color(0xffdae7e4),RoundedCornerShape(16.dp)).padding(14.dp)) {
                Text("$label · ${groups.strings(key).size}",fontWeight=FontWeight.SemiBold,color=if(key=="excluded")Color(0xff974a42)else Teal)
                val courts=groups.strings(key)
                if(courts.isEmpty()) Text("暂无场地 · 可从其他组移入",fontSize=13.sp,color=Muted,modifier=Modifier.padding(vertical=16.dp))
                courts.chunked(4).forEach { row -> Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(8.dp)) {
                    row.forEach { court ->
                        FilledTonalButton(onClick={selected=court},enabled=enabled,contentPadding=PaddingValues(0.dp),shape=RoundedCornerShape(11.dp),
                            modifier=Modifier.weight(1f).height(48.dp).padding(top=6.dp).onGloballyPositioned { bounds[court]=it.boundsInRoot() }
                                .pointerInput(court,enabled,groups.toString()) {
                                    if(enabled) detectDragGesturesAfterLongPress(onDragStart={offset -> dragging=court;dragPoint=(bounds[court]?.topLeft ?: Offset.Zero)+offset },
                                        onDrag={change,amount -> change.consume();dragPoint+=amount },onDragCancel={dragging=""},onDragEnd={
                                            val target=labels.keys.firstOrNull { groupBounds[it]?.contains(dragPoint)==true }
                                            if(target!=null) { val values=groups.strings(target);val hit=values.firstOrNull { bounds[it]?.contains(dragPoint)==true };model.move(court,target,if(hit==null)values.size else values.indexOf(hit)) }
                                            dragging=""
                                        })
                                },colors=ButtonDefaults.filledTonalButtonColors(containerColor=if(dragging==court)Color(0xff9ad8ca)else Color(0xffeaf5f1),contentColor=Teal)) { Text(court,fontWeight=FontWeight.Bold) }
                    }
                    repeat(4-row.size) { Spacer(Modifier.weight(1f)) }
                } }
            }
        }
    }
    if(selected.isNotBlank()) AlertDialog(onDismissRequest={selected=""},title={Text("移动 $selected")},text={Column {
        labels.forEach { (group,label) -> TextButton(onClick={model.move(selected,group,groups.strings(group).size);selected=""},modifier=Modifier.fillMaxWidth()){Text("移至 $label 末尾")} }
        val current=labels.keys.firstOrNull { selected in groups.strings(it) }
        if(current!=null) Row { TextButton(onClick={model.move(selected,current,0);selected=""}){Text("移到组首")};TextButton(onClick={model.move(selected,current,(groups.strings(current).indexOf(selected)-1).coerceAtLeast(0));selected=""}){Text("前移一位")} }
    }},confirmButton={TextButton(onClick={selected=""}){Text("关闭")}})
}

@Composable internal fun RecordsScreen(model:BookingControls,state:ScreenState,now:Long) {
    val result=state.snapshot.optJSONObject("result") ?: JSONObject()
    val records=result.objects("records")
    var expandedLogs by remember { mutableStateOf(false) }
    val goals=state.snapshot.optJSONObject("preferences")?.optJSONObject("booking")?.strings("time_slots").orEmpty()
        .ifEmpty { (records.map {it.optString("time_slot")}+result.strings("missing")).filter {it.isNotBlank()}.distinct() }
    val confirmedSlots=records.filter {r->(!r.has("confirmed")||r.optBoolean("confirmed")) && listOf("取消","释放","超时","失效","过期").none {it in r.optString("status")}}
        .map {it.optString("time_slot")}.toSet().intersect(goals.toSet())
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        Panel("预约结果") {
            Row(verticalAlignment=Alignment.CenterVertically,horizontalArrangement=Arrangement.spacedBy(10.dp)) {
                Text(state.snapshot.optString("result_heading","尚未开始预约"),Modifier.weight(1f),color=Teal,fontWeight=FontWeight.SemiBold)
                if(goals.isNotEmpty())Text("${confirmedSlots.size}/${goals.size}",Modifier.background(Color(0xffe2f2ed),RoundedCornerShape(10.dp)).padding(horizontal=10.dp,vertical=6.dp),color=Teal,fontWeight=FontWeight.Bold,fontSize=13.sp)
            }
            if(records.isEmpty()) Text(if(state.snapshot.optBoolean("authority_ready",true))"尚无预约订单" else "登录并同步后查看电脑订单",color=Muted)
            records.forEach { r ->
                val status=r.optString("status","等待学校核验")
                val cancelled=listOf("取消","释放","超时","失效","过期").any {it in status}
                val unconfirmed=r.has("confirmed") && !r.optBoolean("confirmed")
                val awaitingPayment=status.contains("未支付")||status.contains("待支付")
                val accent=if(cancelled)Muted else if(unconfirmed||awaitingPayment)Color(0xff9a6016) else Teal
                val tint=if(cancelled||unconfirmed)Color(0xfff5f7f7) else if(awaitingPayment)Color(0xfffffbf4) else Color(0xffedf8f3)
                Column(Modifier.fillMaxWidth().background(tint,RoundedCornerShape(15.dp)).border(1.dp,if(unconfirmed||awaitingPayment)Color(0xffeadfc9) else Color(0xffd7e9e3),RoundedCornerShape(15.dp)).padding(16.dp),verticalArrangement=Arrangement.spacedBy(7.dp)) {
                    Row(Modifier.fillMaxWidth(),verticalAlignment=Alignment.CenterVertically,horizontalArrangement=Arrangement.spacedBy(12.dp)) {
                        Text(Regex("[ABCD][1-8]").findAll(r.optString("court_name")).lastOrNull()?.value ?: r.optString("court_name"),Modifier.weight(1f),fontWeight=FontWeight.Bold,fontSize=28.sp,color=if(cancelled)Muted else Teal)
                        Text(if(unconfirmed)"待学校核验" else status,Modifier.background(Color.White.copy(alpha=.8f),RoundedCornerShape(8.dp)).padding(horizontal=10.dp,vertical=5.dp),color=accent,fontSize=12.sp,fontWeight=FontWeight.SemiBold)
                    }
                    Text(r.optString("time_slot"),fontWeight=FontWeight.SemiBold,fontSize=20.sp)
                    Text("${r.optString("reservation_date")} · 我作为${r.optString("role","待核验")}",fontSize=12.sp,color=Muted)
                    if(unconfirmed)Text("学校回显：$status。核验后更新结果。",fontSize=12.sp,color=Muted)
                }
            }
            result.strings("missing").forEach { slot -> Text("$slot · ${result.optJSONObject("missing_reasons")?.optString(slot)?.takeIf { it.isNotBlank() } ?: if(state.snapshot.optBoolean("busy")) "尚未预约，继续寻找" else "尚未预约，监测已停止"}",color=Muted,fontSize=14.sp) }
            result.objects("participation_records").forEach { r ->
                Text("${r.optString("time_slot")} · ${r.optString("court_name")} · ${r.optString("status")}",fontSize=14.sp,color=Muted)
                Text("我作为同行人 · 不占本人预约额度，不计入抢场进度",fontSize=12.sp,color=Muted)
            }
            val message=result.optString("message");if(message.isNotBlank()) Text(message,fontSize=13.sp,color=Muted)
        }
        val pending=records.filter { (it.has("confirmed")&&!it.optBoolean("confirmed")) || it.optString("status").let { s -> s.contains("未支付")||s.contains("待支付")||s.contains("支付时限已到")||s.contains("支付状态同步中")||s.contains("待学校核验") } }
        if(pending.isNotEmpty()) Panel("支付提醒") {
            val syncMessage=state.snapshot.optString("order_sync_message");if(syncMessage.isNotBlank())Text(syncMessage,fontSize=13.sp,color=Muted)
            pending.forEach { r ->
                Text("${r.optString("time_slot")} · ${r.optString("court_name")}",fontWeight=FontWeight.SemiBold)
                val end=epoch(r.optString("payment_deadline"));val seconds=if(end>0)(end-now)/1000 else 0
                Text(if(end==0L) "支付截止时间待学校核验" else Protocol.paymentText(seconds),fontSize=26.sp,fontWeight=FontWeight.Bold,color=Color(0xffa75610))
                Text("${if(r.optString("payment_deadline_source")=="server") "学校支付截止" else "预计支付截止"}：${Protocol.paymentDeadlineText(r.optString("payment_deadline"))}",fontSize=12.sp,color=Muted)
                if(state.snapshot.optBoolean("payment_verification_available",true)) OutlinedButton(onClick={model.payment(r.optString("order_id"))},enabled=state.connected && !state.working && !state.snapshot.optBoolean("payment_checking"),modifier=Modifier.fillMaxWidth()){Text(if(state.snapshot.optBoolean("payment_checking"))"正在核验学校状态…" else if(r.has("confirmed")&&!r.optBoolean("confirmed"))"核验学校订单" else "我已支付 · 核验学校状态")}
                else Text("电脑会自动同步学校支付状态；需要立即核验时请使用电脑控制台。",fontSize=13.sp,color=Muted)
            }
            Info("请前往企业微信或深大内部网办事大厅 → 体育场馆预约 → 我的预约完成支付。倒计时结束不代表订单已释放，以学校真实状态为准。")
        }
        Panel("运行日志") {
            val logs=state.snapshot.strings("logs")
            if(logs.isEmpty())Text("暂无运行记录",color=Muted)
            else {logs.takeLast(if(expandedLogs)30 else 4).forEach {Text(it,fontSize=12.sp,color=Muted)}
                if(logs.size>4)TextButton(onClick={expandedLogs=!expandedLogs}){Text(if(expandedLogs)"收起日志" else "展开最近记录（${logs.size}）")}}
        }
    }
}

@Composable private fun SettingsScreen(model:RemoteModel,state:ScreenState,now:Long) {
    val context=LocalContext.current
    var address by remember { mutableStateOf(model.address) }
    var code by remember { mutableStateOf("") }
    var trust by remember { mutableStateOf(false) }
    val focus=remember { FocusRequester() }
    val available=state.connected && Protocol.canPair(state.pairing.optBoolean("available"),state.pairing.optLong("expires"),state.cooldownUntil/1000,now/1000)
    val keyboard=androidx.compose.ui.platform.LocalSoftwareKeyboardController.current
    LaunchedEffect(state.clearCode) { code="" }
    LaunchedEffect(available,state.working,state.clearCode,state.paired) { if(available && !state.paired && !state.working) { focus.requestFocus();keyboard?.show() } }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        Panel("连接电脑") {
            OutlinedTextField(address,{address=it},label={Text("电脑展示的固定 HTTPS 地址")},singleLine=true,modifier=Modifier.fillMaxWidth(),keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Uri))
            Button(onClick={model.authorizationUrl(address)?.let { value -> CustomTabsIntent.Builder().build().launchUrl(context,Uri.parse(value)) }},enabled=!state.working,modifier=Modifier.fillMaxWidth()) { Text(if(state.authorized) "重新进行本人认证" else "使用浏览器完成本人认证") }
            Text("使用本人Google账户通过公网入口。学校密码不会保存到手机。",fontSize=13.sp,color=Muted)
        }
        if(state.authorized) Panel("设备配对") {
            if(state.paired) {
                Text(if(model.trusted) "已配对 · 信任此设备3天" else "已配对 · 临时会话（最长12小时）",color=Teal)
                OutlinedButton(onClick={model.logout()},enabled=state.connected && !state.working,modifier=Modifier.fillMaxWidth()){Text("退出并撤销本设备授权")}
            } else {
                Text(if(state.cooldownUntil>now) "请在 ${(state.cooldownUntil-now)/1000+1} 秒后重试" else if(!available) "请先在电脑端生成配对码" else "输入电脑显示的6位配对码",color=Muted)
                BasicTextField(code,onValueChange={ value ->
                    val digits=value.filter(Char::isDigit).filter { it<='9' }.take(6);code=digits
                    if(digits.length==6 && available && !state.working) model.pair(digits,trust)
                },enabled=available && !state.working,keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.NumberPassword),visualTransformation=PasswordVisualTransformation(),modifier=Modifier.testTag("pair-code").focusRequester(focus).fillMaxWidth(),decorationBox={ inner ->
                    Box { Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(6.dp)) { repeat(6) { index ->
                        Box(Modifier.weight(1f).height(54.dp).border(1.dp,if(index==code.length && available)Teal else Color(0xffcadbd6),RoundedCornerShape(10.dp)).background(Color(0xfff6faf8),RoundedCornerShape(10.dp)),contentAlignment=Alignment.Center) { Text(code.getOrNull(index)?.toString().orEmpty(),fontSize=23.sp,fontWeight=FontWeight.Bold) }
                    } };Box(Modifier.size(1.dp)){inner()} }
                })
                Row(verticalAlignment=Alignment.CenterVertically) { Checkbox(trust,{trust=it},enabled=!state.working);Text("信任此设备3天",fontSize=14.sp) }
                Text("默认关闭。电脑可随时撤销授权；未勾选时不会将配对凭据保存到磁盘。",fontSize=12.sp,color=Muted)
            }
        }
        Panel("学校账号") {
            Text("登录状态：${state.snapshot.optString("login_status","未检测")}",color=Teal)
            Button(onClick={model.beginSchool()},enabled=state.connected && state.paired && !state.working,modifier=Modifier.fillMaxWidth()){Text("学校账号登录 / 重新登录")}
            Text("直接操作电脑上的学校原生页面；验证码由你完成，恢复后沿用原任务。",fontSize=13.sp,color=Muted)
        }
        Info("电脑必须保持开机、联网且不休眠。手机退出或锁屏不会停止电脑上的预约任务。本应用不会自动支付。")
        val legacyVersion=remember(context) {
            runCatching { context.packageManager.getPackageInfo(context.packageName,0).versionName }.getOrNull()?.takeIf { it.isNotBlank() } ?: "1.21.1"
        }
        Text("Android 控制端 $legacyVersion（旧版直连）",color=Muted,fontSize=12.sp,modifier=Modifier.padding(vertical=18.dp))
    }
}

@Composable private fun SchoolDialog(model:RemoteModel,frame:JSONObject) {
    val context=LocalContext.current
    var canvas by remember { mutableStateOf<SchoolCanvas?>(null) }
    var error by remember { mutableStateOf("") }
    DisposableEffect(Unit) {
        (context as? ComponentActivity)?.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        onDispose { (context as? ComponentActivity)?.window?.clearFlags(WindowManager.LayoutParams.FLAG_SECURE) }
    }
    LaunchedEffect(frame.toString()) {
        if(frame.optString("state")=="authenticated") { delay(1000);model.closeSchool() }
    }
    LaunchedEffect(Unit) { while(true) { delay(5000);runCatching { model.schoolStatus() } } }
    androidx.compose.ui.window.Dialog(onDismissRequest={model.closeSchool()},properties=androidx.compose.ui.window.DialogProperties(usePlatformDefaultWidth=false,decorFitsSystemWindows=true,securePolicy=androidx.compose.ui.window.SecureFlagPolicy.SecureOn)) {
        Surface(Modifier.fillMaxSize(),color=Background) { Column(Modifier.fillMaxSize().safeDrawingPadding()) {
            Row(Modifier.fillMaxWidth().padding(horizontal=12.dp),verticalAlignment=Alignment.CenterVertically) {
                Text("学校原生登录",Modifier.weight(1f),fontWeight=FontWeight.Bold)
                TextButton(onClick={canvas?.refresh()}){Text("刷新")};TextButton(onClick={model.closeSchool()}){Text("返回")}
            }
            Text(if(error.isNotBlank())error else frame.optString("message"),fontSize=12.sp,color=Muted,modifier=Modifier.padding(10.dp))
            if(frame.optString("state")=="authenticated") Text("主机学校登录已核验，正在返回…",color=Teal,modifier=Modifier.padding(20.dp))
            else AndroidView(factory={ ctx -> SchoolCanvas(ctx,model).also { canvas=it;it.onError={message -> error=message};it.applyFrame(frame) } },modifier=Modifier.weight(1f).fillMaxWidth(),update={})
            Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.SpaceEvenly) { TextButton(onClick={canvas?.scroll(false)}){Text("向上滚动")};TextButton(onClick={canvas?.scroll(true)}){Text("向下滚动")} }
        } }
    }
}
