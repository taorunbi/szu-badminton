package cn.szu.badminton.remote

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalSoftwareKeyboardController
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import cn.szu.badminton.remote.cloud.CloudModel
import cn.szu.badminton.remote.local.LocalModel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private val AppTeal=Color(0xff0f766e)
private val AppMuted=Color(0xff52696b)

@Composable internal fun UnifiedApp(cloud:CloudModel,local:LocalModel,legacy:@Composable ()->Unit) {
    val context=LocalContext.current
    val preferences=remember { context.getSharedPreferences("execution-mode",0) }
    var mode by remember { mutableStateOf(preferences.getString("mode","local").orEmpty()) }
    var tab by remember { mutableIntStateOf(0) }
    var old by remember { mutableStateOf(false) }
    LaunchedEffect(mode,old) { cloud.modeEnabled(mode!="local" && !old) }
    if(old) {
        Column(Modifier.fillMaxSize()) {
            TextButton(onClick={old=false}){Text("‹ 返回统一平台")}
            Box(Modifier.weight(1f)){legacy()}
        };return
    }
    val cloudState by cloud.state.collectAsState();val localState by local.state.collectAsState()
    val localMode=mode=="local"
    val state=if(localMode)localState else cloudState.copy(snapshot=org.json.JSONObject(cloudState.snapshot.toString()).put("payment_verification_available",false))
    var waitingPermission by remember {mutableStateOf<Int?>(null)}
    val notificationPermission=rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()){granted->
        val rev=waitingPermission;waitingPermission=null;if(granted && rev!=null)local.start(rev)
    }
    val controls:BookingControls=if(localMode)object:BookingControls by local {
        override fun start(expectedRevision:Int) {
            if(android.os.Build.VERSION.SDK_INT>=33 && context.checkSelfPermission(android.Manifest.permission.POST_NOTIFICATIONS)!=android.content.pm.PackageManager.PERMISSION_GRANTED){waitingPermission=expectedRevision;notificationPermission.launch(android.Manifest.permission.POST_NOTIFICATIONS)} else local.start(expectedRevision)
        }
    } else cloud
    var now by remember { mutableLongStateOf(System.currentTimeMillis()) }
    val snackbar=remember { SnackbarHostState() }
    LaunchedEffect(mode) { while(true){now=System.currentTimeMillis()+if(localMode)local.serverOffset else cloud.serverOffset;delay(1000)} }
    LaunchedEffect(mode) {
        var shown:kotlinx.coroutines.Job?=null
        for(notice in if(localMode)local.notices else cloud.notices) {
            shown?.cancel();snackbar.currentSnackbarData?.dismiss()
            shown=launch { kotlinx.coroutines.withTimeoutOrNull(5000){snackbar.showSnackbar(notice.message,"关闭",withDismissAction=true,duration=SnackbarDuration.Indefinite)} }
        }
    }
    Scaffold(modifier=Modifier.imePadding(),containerColor=Color(0xfff2f7f6),snackbarHost={SnackbarHost(snackbar){ data ->
        Snackbar(data,containerColor=Color(0xffe1f3ee),contentColor=Color(0xff183f3b),actionColor=AppTeal)
    }},bottomBar={NavigationBar(containerColor=Color.White){
        listOf("预约" to "◷","场地" to "▦","记录" to "✓","设置" to "⚙").forEachIndexed { index,item ->
            NavigationBarItem(selected=tab==index,onClick={tab=index},icon={Text(item.second,fontSize=22.sp)},label={Text(item.first)})
        }
    }}) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).padding(horizontal=16.dp)) {
            Row(Modifier.fillMaxWidth().padding(vertical=12.dp),verticalAlignment=Alignment.CenterVertically) {
                Image(painterResource(R.drawable.brand_foreground),contentDescription="深羽有约 · szu羽毛球标志",modifier=Modifier.size(42.dp).background(AppTeal,RoundedCornerShape(12.dp)))
                Spacer(Modifier.width(10.dp))
                Column(Modifier.weight(1f)){Text(stringResource(R.string.app_name),fontSize=24.sp,fontWeight=FontWeight.Bold,color=AppTeal)
                    Text(stringResource(R.string.brand_subtitle),fontSize=12.sp,color=AppMuted)}
                TextButton(onClick={tab=3}){Text(if(localMode)"本机模式" else if(state.connected)"已连接平台" else "连接设置")}
            }
            if(localMode) Text(if(state.snapshot.optBoolean("host_active"))"本机后台服务正在运行" else "好场不再错过 · 手机独立执行",color=AppMuted,fontSize=13.sp,modifier=Modifier.padding(bottom=8.dp))
            else if(!state.connected) Text(if(cloud.trusted)"正在恢复连接，本机信任授权已保留" else if(state.authorized)"手机连接暂未同步，电脑任务状态待核验" else "请到设置登录平台，选择本人电脑并配对",color=AppMuted,fontSize=13.sp,modifier=Modifier.padding(bottom=8.dp))
            if(state.error.isNotBlank())Text(state.error,color=Color(0xffa43737),fontSize=13.sp,modifier=Modifier.padding(bottom=8.dp))
            Box(Modifier.weight(1f)) { when(tab) {
                0->BookingScreen(controls,state,now)
                1->CourtsScreen(controls,state)
                2->RecordsScreen(controls,state,now)
                else->Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                    AppPanel("执行模式") {
                        listOf("windows" to "远程控制 Windows","local" to "手机本机抢场").forEach { (key,label) ->
                            Row(Modifier.fillMaxWidth().clickable(enabled=!state.snapshot.optBoolean("busy")){mode=key;preferences.edit().putString("mode",key).apply()},verticalAlignment=Alignment.CenterVertically) {
                                RadioButton(selected=mode==key,onClick={mode=key;preferences.edit().putString("mode",key).apply()},enabled=!state.snapshot.optBoolean("busy"))
                                Text(label)
                            }
                        }
                        Text("本机抢场由手机前台服务执行，退出页面不停止；系统强行停止、休眠限制或断网可能中断。远控任务仍由电脑执行。",fontSize=13.sp,color=AppMuted)
                    }
                    if(localMode) AppPanel("学校正常登录") {
                        Text("学校登录：${state.snapshot.optString("login_status","未检测")}",color=AppTeal)
                        Button(onClick={local.openSchool()},modifier=Modifier.fillMaxWidth()){Text("打开学校原生登录页面")}
                        Text("在学校原生页面完成登录和验证码，会话只留在本机。后台运行需允许通知；强杀后不会假装仍在抢场。",color=AppMuted,fontSize=13.sp)
                        if(state.snapshot.optBoolean("host_active"))OutlinedButton(onClick={local.endBackground()},modifier=Modifier.fillMaxWidth()){Text("结束本机后台与订单核验")}
                        Text("此操作会停止本机抢场和支付状态同步，学校订单仍保留。",fontSize=12.sp,color=AppMuted)
                    } else CloudSettings(cloud,state,now)
                    if(localMode) AppPanel("后台运行帮助") {
                        Text("锁屏监测受手机电池策略影响，请允许本应用后台运行并保留通知。清理或强行停止应用会中断任务。",fontSize=13.sp,color=AppMuted)
                        val brand=("${android.os.Build.MANUFACTURER} ${android.os.Build.BRAND}").lowercase()
                        val guide=when {
                            brand.contains("vivo") || brand.contains("iqoo") -> "vivo / iQOO：应用信息 → 电量 → 后台耗电管理 → 允许后台高耗电。"
                            brand.contains("xiaomi") || brand.contains("redmi") || brand.contains("poco") -> "小米 / 红米：应用信息 → 省电策略 → 选择“无限制”，并允许自启动。"
                            brand.contains("huawei") || brand.contains("honor") -> "华为 / 荣耀：应用信息 → 耗电详情 → 应用启动管理 → 关闭自动管理并允许后台活动。"
                            brand.contains("oppo") || brand.contains("oneplus") || brand.contains("realme") -> "OPPO / 一加 / 真我：应用信息 → 耗电管理 → 允许完全后台行为 / 允许后台运行。"
                            brand.contains("samsung") -> "三星：应用信息 → 电池 → 选择“不受限制”。"
                            else -> "不同机型的电池设置名称不同，请在本应用系统设置中关闭省电限制。"
                        }
                        Text("$guide 设置后请先做短时锁屏测试，观察“查询健康”计数是否持续增长。",fontSize=13.sp,color=AppMuted)
                        OutlinedButton(onClick={context.startActivity(android.content.Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,android.net.Uri.parse("package:${context.packageName}")))},modifier=Modifier.fillMaxWidth()){Text("打开本应用系统设置")}
                    }
                    AppPanel("关于深羽有约") {
                        val versionName=remember(context) {
                            runCatching { context.packageManager.getPackageInfo(context.packageName,0).versionName }.getOrNull()?.takeIf { it.isNotBlank() } ?: "1.21.1"
                        }
                        Text(stringResource(R.string.brand_subtitle),color=AppTeal)
                        Text(stringResource(R.string.brand_slogan),fontSize=19.sp,fontWeight=FontWeight.SemiBold,color=AppTeal)
                        Text("$versionName · 手机本机 / Windows远控",fontSize=12.sp,color=AppMuted)
                    }
                    TextButton(onClick={old=true}){Text("兼容旧版：HTTPS 直连电脑")}
                }
            } }
        }
    }
}

@Composable private fun AppPanel(title:String,content:@Composable ColumnScope.()->Unit) {
    Card(Modifier.fillMaxWidth().padding(bottom=12.dp),shape=RoundedCornerShape(18.dp),colors=CardDefaults.cardColors(containerColor=Color.White)) {
        Column(Modifier.padding(16.dp),verticalArrangement=Arrangement.spacedBy(10.dp)){Text(title,fontWeight=FontWeight.SemiBold,fontSize=17.sp);content()}
    }
}

@Composable private fun CloudSettings(model:CloudModel,state:ScreenState,now:Long) {
    var email by remember { mutableStateOf("") };var password by remember { mutableStateOf("") }
    var code by remember { mutableStateOf("") };var trust by remember { mutableStateOf(false) }
    val focus=remember { FocusRequester() };val keyboard=LocalSoftwareKeyboardController.current
    val available=state.connected && state.pairing.optBoolean("available") && now<state.pairing.optLong("expires")*1000 && System.currentTimeMillis()>=state.cooldownUntil
    LaunchedEffect(state.clearCode){code=""}
    LaunchedEffect(available,state.working,state.clearCode,state.paired){if(available && !state.working && !state.paired){focus.requestFocus();keyboard?.show()}}
    AppPanel("平台账号") {
        TextButton(onClick={model.refreshNow()},enabled=!state.working){Text("刷新连接状态")}
        if(state.authorized || model.trusted) {
            Text(model.email.ifBlank { "已登录本人平台账号" },color=AppTeal)
            OutlinedButton(onClick={model.logout()},enabled=!state.working,modifier=Modifier.fillMaxWidth()){Text("退出并撤销本机配对")}
        } else {
            OutlinedTextField(email,{email=it},label={Text("平台邮箱")},singleLine=true,keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Email),modifier=Modifier.fillMaxWidth())
            OutlinedTextField(password,{password=it},label={Text("平台密码")},singleLine=true,visualTransformation=PasswordVisualTransformation(),keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Password),modifier=Modifier.fillMaxWidth())
            Button(onClick={val secret=password;password="";model.login(email,secret)},enabled=!state.working && email.isNotBlank() && password.length>=8,modifier=Modifier.fillMaxWidth()){Text(if(state.working)"正在登录…" else "登录统一平台")}
            TextButton(onClick={val secret=password;password="";model.register(email,secret)},enabled=!state.working && email.isNotBlank() && password.length>=8){Text("首次使用：注册账号并验证邮箱")}
            Text("与 Windows 绑定时使用相同平台账号。这里不是学校账号。",fontSize=13.sp,color=AppMuted)
        }
    }
    if(state.authorized) AppPanel("本人电脑与配对") {
        if(model.devices.isEmpty())Text("尚无绑定电脑。请先在 Windows 控制台的“平台账号”登录并绑定。",color=AppMuted,fontSize=14.sp)
        model.devices.forEach { device ->
            Row(Modifier.fillMaxWidth().clickable(enabled=!state.working){model.selectDevice(device.getString("id"))},verticalAlignment=Alignment.CenterVertically) {
                RadioButton(selected=model.deviceId==device.optString("id"),onClick={model.selectDevice(device.getString("id"))},enabled=!state.working)
                Column { Text(device.optString("label","Windows"));if(model.deviceId==device.optString("id"))Text(if(model.deviceOnline)"电脑在线" else "电脑离线或心跳待确认",color=AppMuted,fontSize=12.sp) }
            }
        }
        if(model.deviceId.isNotBlank()) {
            if(state.paired)Text(if(model.trusted)"已配对 · 信任此设备3天" else "已配对 · 临时会话（最长12小时）",color=AppTeal)
            else {
                Text(if(System.currentTimeMillis()<state.cooldownUntil)"操作过于频繁，请在 ${(state.cooldownUntil-System.currentTimeMillis()+999)/1000} 秒后重试" else if(!available)state.pairing.optString("message","请先在电脑端生成配对码") else "输入电脑显示的6位配对码",fontSize=14.sp,color=AppMuted)
                BasicTextField(code,{ value -> code=value.filter { it in '0'..'9' }.take(6);if(code.length==6 && available && !state.working)model.pair(code,trust) },enabled=available && !state.working,
                    keyboardOptions=KeyboardOptions(keyboardType=KeyboardType.Number),modifier=Modifier.testTag("platform-pair-code").fillMaxWidth().height(56.dp).focusRequester(focus),decorationBox={ inner ->
                        Box { Row(Modifier.fillMaxWidth(),horizontalArrangement=Arrangement.spacedBy(6.dp)) { repeat(6){i ->
                            Box(Modifier.weight(1f).height(52.dp).border(1.dp,if(available && i==code.length)AppTeal else Color(0xffcadbd6),RoundedCornerShape(10.dp)),contentAlignment=Alignment.Center){Text(code.getOrNull(i)?.toString().orEmpty(),fontSize=22.sp,fontWeight=FontWeight.Bold)}
                        } };Box(Modifier.matchParentSize().alpha(0.01f)){inner()} }
                    })
                Row(verticalAlignment=Alignment.CenterVertically){Checkbox(trust,{trust=it},enabled=!state.working);Text("信任此设备3天",fontSize=14.sp)}
                Text("默认不勾选。勾选后使用 Android Keystore 加密保存临时平台凭据，电脑可撤销。",color=AppMuted,fontSize=12.sp)
            }
        }
    }
    AppPanel("学校登录与订单") {
        Text("学校状态：${state.snapshot.optString("login_status","未检测")}",color=AppTeal)
        Text("Windows 模式继续使用电脑上已有学校会话；需要验证码时在电脑正常完成。手机本机模式可直接操作本机学校页面。",fontSize=13.sp,color=AppMuted)
        Text("订单状态来自本人电脑最近的学校核验，手机断线时显示的可能是旧状态。",fontSize=13.sp,color=AppMuted)
    }
}
