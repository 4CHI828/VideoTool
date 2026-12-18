package tw.chi828.videotool

import android.Manifest
import android.content.ClipData
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.Density
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import kotlin.concurrent.thread

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            val dens = LocalDensity.current
            CompositionLocalProvider(LocalDensity provides Density(dens.density, dens.fontScale * UiPrefs.fontScale)) {
                MaterialTheme(colorScheme = appColors()) { MainScreen() }
            }
        }
        if (savedInstanceState == null) handleShare(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleShare(intent)
    }

    private fun handleShare(i: Intent?) {
        if (i?.action != Intent.ACTION_SEND) return
        val text = i.getStringExtra(Intent.EXTRA_TEXT) ?: return
        i.action = Intent.ACTION_MAIN
        Actions.submit(this, text)
    }
}

private fun openFiles(ctx: Context, j: Job) {
    val f = j.files.firstOrNull() ?: return
    if (f.uri.startsWith("http")) {
        try {
            ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(f.uri)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (_: Throwable) {
        }
        return
    }
    try {
        ctx.startActivity(
            Intent(Intent.ACTION_VIEW).setDataAndType(Uri.parse(f.uri), f.mime)
                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        )
    } catch (_: Throwable) {
        Actions.toast(ctx, "找不到可以開啟的 App：${f.name}")
    }
}

private fun shareFiles(ctx: Context, j: Job) {
    if (j.files.isEmpty()) return
    if (j.files.all { it.uri.startsWith("http") }) {
        val t = Intent(Intent.ACTION_SEND).setType("text/plain")
            .putExtra(Intent.EXTRA_TEXT, j.files.joinToString("\n") { it.name })
        ctx.startActivity(Intent.createChooser(t, "分享").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return
    }
    val uris = ArrayList(j.files.map { Uri.parse(it.uri) })
    val i = if (uris.size == 1) Intent(Intent.ACTION_SEND).putExtra(Intent.EXTRA_STREAM, uris[0])
    else Intent(Intent.ACTION_SEND_MULTIPLE).putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris)
    i.type = if (j.files.map { it.mime.substringBefore('/') }.distinct().size == 1) j.files[0].mime.substringBefore('/') + "/*" else "*/*"
    i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    ctx.startActivity(Intent.createChooser(i, "分享").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MainScreen() {
    val ctx = LocalContext.current
    val clipboard = LocalClipboardManager.current
    val jobs by Jobs.list.collectAsState()
    val ready by Engine.ready.collectAsState()
    val msg by Engine.message.collectAsState()
    val sp = remember { Actions.prefs(ctx) }
    var input by rememberSaveable { mutableStateOf("") }
    var fmt by remember { mutableStateOf(sp.getString("fmt", "mp4") ?: "mp4") }
    var vq by remember { mutableStateOf(sp.getString("vq", "1080") ?: "1080") }
    var aq by remember { mutableStateOf(sp.getString("aq", "192") ?: "192") }
    var menu by remember { mutableStateOf(false) }
    var showLogin by remember { mutableStateOf(false) }
    var showAbout by remember { mutableStateOf(false) }
    var showImport by remember { mutableStateOf(false) }
    var showNas by remember { mutableStateOf(false) }
    var showSubs by remember { mutableStateOf(false) }
    var showAuto by remember { mutableStateOf(false) }
    var showHistory by remember { mutableStateOf(false) }
    var showTheme by remember { mutableStateOf(false) }
    var showLang by remember { mutableStateOf(false) }
    var showSelfTest by remember { mutableStateOf(false) }
    var dmode by rememberSaveable { mutableStateOf("post") }          // post＝一般貼文；stories／highlights／avatar＝IG 帳號
    var preview by remember { mutableStateOf<PreviewData?>(null) }
    var previewing by remember { mutableStateOf(false) }
    var hint by remember { mutableStateOf("") }
    // 貼上網址時先辨識網站、登入狀態、短網址（停下來 0.7 秒才查）
    LaunchedEffect(input, ready, dmode) {
        if (dmode != "post") {
            hint = when (dmode) {
                "stories" -> "輸入 IG 帳號名稱或個人頁網址，下載目前的限時動態。要先在「登入網站」登入 Instagram。"
                "highlights" -> "輸入 IG 帳號名稱或個人頁網址，下載所有精選動態。要先在「登入網站」登入 Instagram。"
                else -> "輸入 IG 帳號名稱或個人頁網址，下載最高解析度的大頭貼。"
            }
            return@LaunchedEffect
        }
        val urls = Urls.extract(input).take(5)
        if (urls.isEmpty() || !ready) { hint = ""; return@LaunchedEffect }
        kotlinx.coroutines.delay(700)
        hint = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) {
            val sb = StringBuilder()
            try {
                Engine.run(ctx.applicationContext, listOf("siteinfo") + urls) { ev ->
                    if (ev.optString("ev") == "siteinfo") {
                        val arr = ev.optJSONArray("items")
                        if (arr != null) for (i in 0 until arr.length()) {
                            val o = arr.getJSONObject(i)
                            val note = o.optString("note")
                            val short = o.optBoolean("short")
                            if (note.isNotEmpty() || short) {
                                if (sb.isNotEmpty()) sb.append('\n')
                                sb.append(o.optString("site"))
                                if (short) sb.append("・短網址，下載時會自動還原")
                                if (note.isNotEmpty()) sb.append("：").append(note.replace('\n', ' '))
                            }
                        }
                    }
                }
            } catch (_: Throwable) {
            }
            sb.toString()
        }
    }
    LaunchedEffect(Unit) { Subs.checkDue(ctx.applicationContext) }      // 有沒有訂閱的新影片
    LaunchedEffect(Unit) {                                              // 監看資料夾有沒有要自動上傳的新影片
        val app = ctx.applicationContext
        kotlin.concurrent.thread { try { AutoUpload.scan(app) } catch (_: Exception) {} }
        AutoUpload.schedule(app)
    }
    var detail by remember { mutableStateOf<Job?>(null) }
    val startTool = rememberToolStarter()

    var newVer by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(Unit) { thread { Updater.check()?.let { newVer = it.second } } }
    var updPct by remember { mutableStateOf(-1) }       // -1 沒在更新，0~100 下載中

    val perm = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) {}
    LaunchedEffect(Unit) {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(ctx, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) perm.launch(Manifest.permission.POST_NOTIFICATIONS)
    }

    Scaffold(topBar = {
        TopAppBar(
            title = { Text("奇奇828 影片工具") },
            actions = {
                TextButton(onClick = { UiPrefs.setFont(ctx, UiPrefs.fontScale - 0.1f) }) { Text("A−") }
                TextButton(onClick = { UiPrefs.setFont(ctx, 1f) }) { Text("${Math.round(UiPrefs.fontScale * 100)}%") }
                TextButton(onClick = { UiPrefs.setFont(ctx, UiPrefs.fontScale + 0.1f) }) { Text("A+") }
                IconButton(onClick = { menu = true }) { Icon(Icons.Filled.MoreVert, contentDescription = "選單") }
                DropdownMenu(expanded = menu, onDismissRequest = { menu = false }) {
                    DropdownMenuItem(text = { Text("登入網站") }, onClick = { menu = false; showLogin = true })
                    DropdownMenuItem(text = { Text("交給 NAS 下載（設定）") }, onClick = { menu = false; showNas = true })
                    DropdownMenuItem(text = { Text("更新下載引擎") }, onClick = { menu = false; Actions.update(ctx) })
                    DropdownMenuItem(text = { Text("測試各網站") }, onClick = { menu = false; showSelfTest = true })
                    val paused by Jobs.paused.collectAsState()
                    DropdownMenuItem(text = { Text(if (paused) "繼續佇列" else "暫停佇列") }, onClick = {
                        menu = false
                        Jobs.paused.value = !paused
                        if (paused) ContextCompat.startForegroundService(ctx, Intent(ctx, DownloadService::class.java))
                    })
                    DropdownMenuItem(text = { Text("清除已完成") }, onClick = { menu = false; Jobs.clearFinished() })
                    DropdownMenuItem(text = { Text("下載紀錄") }, onClick = { menu = false; showHistory = true })
                    DropdownMenuItem(text = { Text("訂閱頻道") }, onClick = { menu = false; showSubs = true })
                    DropdownMenuItem(text = { Text("自動上傳 YouTube") }, onClick = { menu = false; showAuto = true })
                    DropdownMenuItem(text = { Text("深色模式") }, onClick = { menu = false; showTheme = true })
                    DropdownMenuItem(text = { Text("語言 Language") }, onClick = { menu = false; showLang = true })
                    DropdownMenuItem(text = { Text("關於／設定說明") }, onClick = { menu = false; showAbout = true })
                }
            }
        )
    }) { pad ->
        LazyColumn(
            modifier = Modifier.padding(pad).fillMaxSize(),
            contentPadding = PaddingValues(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            if (!ready) item {
                Card(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(12.dp)) {
                        Text(msg, style = MaterialTheme.typography.bodyMedium)
                        if (!msg.contains("失敗")) LinearProgressIndicator(Modifier.fillMaxWidth().padding(top = 8.dp))
                    }
                }
            }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.horizontalScroll(rememberScrollState())) {
                    for ((k, label) in listOf("post" to "影片・照片・Reels", "stories" to "IG 限時動態", "highlights" to "IG 精選", "avatar" to "IG 頭像")) {
                        FilterChip(selected = dmode == k, onClick = { dmode = k }, label = { Text(label) })
                    }
                }
            }
            item {
                OutlinedTextField(
                    value = input, onValueChange = { input = it },
                    modifier = Modifier.fillMaxWidth(),
                    label = { Text(if (dmode == "post") "影片網址" else "Instagram 帳號") },
                    placeholder = { Text(if (dmode == "post") "貼上網址，可以一次貼很多個" else "例如 natgeo，可以用空白隔開好幾個") },
                    minLines = 2, maxLines = 6
                )
            }
            if (hint.isNotEmpty()) item {
                Text(hint, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier.horizontalScroll(rememberScrollState())) {
                    OutlinedButton(onClick = { clipboard.getText()?.text?.let { input = it } }) { Text("貼上") }
                    Button(onClick = {
                        if (dmode == "post") Actions.submit(ctx, input) else Actions.submitIg(ctx, input, dmode)
                        input = ""
                    }, enabled = input.isNotBlank()) { Text("下載") }
                    if (dmode == "post") OutlinedButton(enabled = input.isNotBlank() && ready && !previewing, onClick = {
                        val u = Urls.extract(input).firstOrNull()
                        if (u == null) Actions.toast(ctx, "沒有找到網址") else {
                            previewing = true
                            val app = ctx.applicationContext
                            thread {
                                val (d, err) = Preview.load(app, u)
                                android.os.Handler(android.os.Looper.getMainLooper()).post {
                                    previewing = false
                                    if (d != null) { preview = d; input = "" } else Actions.toast(app, err)
                                }
                            }
                        }
                    }) { Text(if (previewing) "讀取中…" else "預覽挑選") }
                    if (Nas.configured(ctx) && dmode == "post") OutlinedButton(onClick = {
                        val urls = Urls.extract(input)
                        if (urls.isEmpty()) Actions.toast(ctx, "沒有找到網址")
                        else { Nas.send(ctx, urls, fmt, vq, aq); input = "" }
                    }, enabled = input.isNotBlank()) { Text("交給 NAS") }
                }
            }
            item {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("格式", style = MaterialTheme.typography.labelLarge)
                    for ((k, label) in listOf("mp4" to "MP4 影片", "mp3" to "MP3 音樂", "both" to "兩者")) {
                        FilterChip(selected = fmt == k, onClick = { fmt = k; sp.edit().putString("fmt", k).apply() },
                            label = { Text(label) })
                    }
                }
            }
            if (fmt != "mp3") item {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("畫質", style = MaterialTheme.typography.labelLarge)
                    for (q in listOf("最高", "1080", "720", "480")) {
                        FilterChip(selected = vq == q, onClick = { vq = q; sp.edit().putString("vq", q).apply() },
                            label = { Text(if (q == "最高") q else "${q}p") })
                    }
                }
            }
            if (fmt != "mp4") item {
                Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text("音質", style = MaterialTheme.typography.labelLarge)
                    for (q in listOf("320", "192", "128")) {
                        FilterChip(selected = aq == q, onClick = { aq = q; sp.edit().putString("aq", q).apply() },
                            label = { Text("${q}k") })
                    }
                }
            }
            item {
                Text(
                    "也可以在 YouTube、IG、抖音、小紅書等 App 按「分享」→「用影片工具下載」。" +
                        "影片存在「影片/VideoTool」，音樂在「音樂/VideoTool」，照片在「圖片/VideoTool」。",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant
                )
            }
            item { ToolButtons(onPick = startTool) }
            items(jobs.reversed(), key = { it.id }) { j ->
                JobCard(j,
                    onCancel = { DownloadService.cancel(ctx, j.id) },
                    onRetry = { Jobs.retry(j.id); DownloadService.kick(ctx) },
                    onRemove = { Jobs.remove(j.id) },
                    onDetail = { detail = j },
                    onOpen = { openFiles(ctx, j) },
                    onShare = { shareFiles(ctx, j) })
            }
        }
    }

    detail?.let { d0 ->
        val d = jobs.firstOrNull { it.id == d0.id } ?: d0
        val all = buildString {
            if (d.detail.isNotEmpty()) append(d.detail).append("\n\n")
            if (d.raw.isNotEmpty()) append("原始訊息：\n").append(d.raw).append("\n\n")
            if (d.tool.isEmpty()) append("網址：").append(d.url).append("\n")
            else append("檔案：").append(d.names.joinToString("、")).append("\n")
            if (d.logs.isNotEmpty()) append("\n").append(d.logs.joinToString("\n"))
        }
        AlertDialog(
            onDismissRequest = { detail = null },
            title = { Text(d.short.ifEmpty { if (d.tool.isEmpty()) "下載紀錄" else "處理紀錄" }) },
            text = {
                SelectionContainer {
                    Text(all, modifier = Modifier.verticalScroll(rememberScrollState()),
                        style = MaterialTheme.typography.bodySmall)
                }
            },
            confirmButton = {
                TextButton(onClick = { clipboard.setText(AnnotatedString(all)); Actions.toast(ctx, "已複製") }) { Text("複製") }
            },
            dismissButton = { TextButton(onClick = { detail = null }) { Text("關閉") } }
        )
    }

    if (showLogin) {
        AlertDialog(
            onDismissRequest = { showLogin = false },
            title = { Text("登入網站") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Text("需要登入才能看的影片（會員、年齡限制、私人帳號）或被要求「確認不是機器人」時，先在這裡登入。",
                        style = MaterialTheme.typography.bodySmall)
                    Spacer(Modifier.height(8.dp))
                    for (s in Cookies.sites) {
                        TextButton(onClick = {
                            showLogin = false
                            ctx.startActivity(Intent(ctx, LoginActivity::class.java).putExtra("url", s.url).putExtra("name", s.name))
                        }) { Text(s.name + if (Cookies.loggedIn(ctx, s)) "　✔ 已登入" else "") }
                    }
                    Spacer(Modifier.height(4.dp))
                    OutlinedButton(onClick = { showLogin = false; showImport = true }) { Text("登入視窗打不開？貼上電腦的 cookies") }
                }
            },
            confirmButton = { TextButton(onClick = { showLogin = false }) { Text("關閉") } },
            dismissButton = {
                TextButton(onClick = { Cookies.clear(ctx); showLogin = false; Actions.toast(ctx, "已登出全部網站") }) { Text("全部登出") }
            }
        )
    }

    if (showImport) CookieImportDialog(ctx) { showImport = false }
    if (showNas) NasDialog(ctx) { showNas = false }
    if (showSelfTest) SelfTestDialog(ctx) { showSelfTest = false }
    preview?.let { d -> PreviewDialog(ctx, d) { preview = null } }
    if (showSubs) SubscriptionDialog(ctx) { showSubs = false }
    if (showAuto) AutoUploadDialog(ctx) { showAuto = false }
    if (showHistory) HistoryDialog { showHistory = false }
    if (showTheme) {
        PickDialog("深色模式", listOf("system" to "跟隨手機", "light" to "淺色", "dark" to "深色"), UiPrefs.theme,
            onPick = { UiPrefs.setTheme(ctx, it); showTheme = false }, onClose = { showTheme = false })
    }
    if (showLang) {
        PickDialog("語言 Language", listOf("system" to "跟隨手機", "zh" to "中文", "en" to "English"), UiPrefs.lang,
            onPick = { UiPrefs.setLang(ctx, it); showLang = false }, onClose = { showLang = false })
    }

    if (showAbout) {
        var ver by remember { mutableStateOf("讀取中…") }
        LaunchedEffect(Unit) { thread { ver = Engine.version(ctx) } }
        AlertDialog(
            onDismissRequest = { showAbout = false },
            title = { Text("奇奇828 影片工具") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Text("App 版本：${BuildConfig.VERSION_NAME}\n下載引擎（yt-dlp）：$ver\n")
                    TextButton(onClick = {
                        thread {
                            val n = Updater.check()
                            if (n != null) newVer = n.second else Actions.toast(ctx, "已經是最新版 ${BuildConfig.VERSION_NAME}")
                        }
                    }) { Text("檢查 App 更新") }
                    Text("小米／HyperOS 設定（長時間下載不被中斷）：", style = MaterialTheme.typography.titleSmall)
                    Text("1. 設定 → 應用程式 → 影片工具 → 省電策略 → 選「無限制」\n" +
                        "2. 同一頁開啟「自啟動」\n" +
                        "3. 在最近使用的 App 畫面，把影片工具往下拉鎖住",
                        style = MaterialTheme.typography.bodySmall)
                }
            },
            confirmButton = { TextButton(onClick = { showAbout = false }) { Text("關閉") } },
            dismissButton = {
                TextButton(onClick = {
                    try {
                        ctx.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:" + ctx.packageName))
                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    } catch (_: Throwable) {
                    }
                }) { Text("開啟 App 設定") }
            }
        )
    }

    newVer?.let { v ->
        AlertDialog(
            onDismissRequest = { if (updPct < 0) newVer = null },
            title = { Text("有新版 $v") },
            text = {
                Text(if (updPct >= 0) "下載中… $updPct%\n下載完會自動跳出安裝畫面，按「安裝」就會直接覆蓋更新。"
                     else "目前是 ${BuildConfig.VERSION_NAME}。按「立即更新」在 App 裡下載並安裝（直接覆蓋，不用先移除）。第一次要先允許「安裝未知的應用程式」。")
            },
            confirmButton = {
                TextButton(enabled = updPct < 0, onClick = {
                    updPct = 0
                    thread {
                        val f = Updater.download(ctx, v) { updPct = it }
                        updPct = -1
                        if (f == null) {
                            Actions.toast(ctx, "下載失敗，請檢查網路後再試")
                        } else {
                            newVer = null
                            try {
                                if (!Updater.install(ctx, f)) Actions.toast(ctx, "請先允許安裝，回到 App 後再按一次「檢查 App 更新」")
                            } catch (_: Throwable) {
                                Actions.toast(ctx, "無法開啟安裝畫面")
                            }
                        }
                    }
                }) { Text("立即更新") }
            },
            dismissButton = { TextButton(enabled = updPct < 0, onClick = { newVer = null }) { Text("以後再說") } }
        )
    }

    Actions.asks.firstOrNull()?.let { a ->
        when (a) {
            is Ask.Playlist -> AlertDialog(
                onDismissRequest = { Actions.asks.remove(a) },
                title = { Text("播放清單") },
                text = { Text("這個網址在播放清單裡，要下載整個清單，還是只下載這一部？\n\n${a.url}") },
                confirmButton = {
                    TextButton(onClick = { Actions.asks.remove(a); Actions.expand(ctx, a.url) }) { Text("整個清單") }
                },
                dismissButton = {
                    TextButton(onClick = {
                        Actions.asks.remove(a)
                        if (Actions.addJob(ctx, "https://www.youtube.com/watch?v=${a.videoId}")) {
                            DownloadService.kick(ctx)
                            Actions.toast(ctx, "已加入下載")
                        }
                    }) { Text("只下載這一部") }
                }
            )
            is Ask.Channel -> AlertDialog(
                onDismissRequest = { Actions.asks.remove(a) },
                title = { Text("YouTube 頻道") },
                text = { Text("要把這個頻道的影片全部加入下載嗎？（最多 500 部）\n\n${a.url}") },
                confirmButton = {
                    TextButton(onClick = { Actions.asks.remove(a); Actions.expand(ctx, Urls.channelVideos(a.url)) }) { Text("加入") }
                },
                dismissButton = { TextButton(onClick = { Actions.asks.remove(a) }) { Text("取消") } }
            )
        }
    }
}

private val PCT_COLOR = Color(0xFF1E88E5)      // 百分比：藍
private val SPEED_COLOR = Color(0xFF2E9E4F)    // 速度：綠
private val USED_COLOR = Color(0xFFEF6C00)     // 已用時間：橘
private val LEFT_COLOR = Color(0xFF9C27B0)     // 剩餘時間：紫

@Composable
fun JobCard(
    j: Job, onCancel: () -> Unit, onRetry: () -> Unit, onRemove: () -> Unit,
    onDetail: () -> Unit, onOpen: () -> Unit, onShare: () -> Unit
) {
    val color = when (j.state) {
        JobState.DONE -> Color(0xFF2E7D32)
        JobState.FAIL -> Color(0xFFC62828)
        JobState.RUN -> MaterialTheme.colorScheme.primary
        else -> MaterialTheme.colorScheme.onSurfaceVariant
    }
    // 下載中每秒更新一次「已用時間」（進度沒回報時時間也要走）
    var now by remember { mutableStateOf(System.currentTimeMillis()) }
    LaunchedEffect(j.id, j.state) {
        while (j.state == JobState.RUN) {
            now = System.currentTimeMillis()
            kotlinx.coroutines.delay(1000)
        }
    }
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(12.dp)) {
            Text(j.title, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.titleSmall)
            if (j.title != j.url && j.tool.isEmpty()) {
                Text(j.url, maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Spacer(Modifier.height(6.dp))
            if (j.state == JobState.RUN) {
                LinearProgressIndicator(progress = { j.pct }, modifier = Modifier.fillMaxWidth())
                Spacer(Modifier.height(4.dp))
            }
            Row(verticalAlignment = Alignment.CenterVertically) {
                val pct = if (j.state == JobState.RUN && j.pct > 0f) "${(j.pct * 100).toInt()}%" else ""
                // 速度和剩餘時間分開上色：百分比藍、速度綠、剩餘紫（已用時間在下一行，橘色）
                val sp = j.speed.substringBefore("剩").trim()
                val left = if ("剩" in j.speed) j.speed.substringAfter("剩").trim() else ""
                val en = UiPrefs.english
                androidx.compose.material3.Text(
                    androidx.compose.ui.text.buildAnnotatedString {
                        withStyle(androidx.compose.ui.text.SpanStyle(color = color)) { append(tr(j.status)) }
                        if (pct.isNotEmpty()) withStyle(androidx.compose.ui.text.SpanStyle(color = PCT_COLOR,
                            fontWeight = androidx.compose.ui.text.font.FontWeight.Bold)) { append("  $pct") }
                        if (sp.isNotEmpty()) withStyle(androidx.compose.ui.text.SpanStyle(color = SPEED_COLOR)) {
                            append(if (en) "  ${tr(sp)}" else "  速度 ${tr(sp)}")
                        }
                        if (left.isNotEmpty()) withStyle(androidx.compose.ui.text.SpanStyle(color = LEFT_COLOR)) {
                            append(if (en) "  $left left" else "  剩餘 $left")
                        }
                    },
                    style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f),
                    maxLines = 2, overflow = TextOverflow.Ellipsis)
                Text(TOOL_NAMES[j.tool] ?: when (j.fmt) { "mp3" -> "MP3"; "both" -> "MP3+MP4"; else -> "MP4" },
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (j.state == JobState.RUN && j.startedAt > 0) {
                Text("已用 ${clock(now - j.startedAt)}", style = MaterialTheme.typography.bodySmall,
                    color = USED_COLOR)
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                when (j.state) {
                    JobState.WAIT, JobState.RUN -> TextButton(onClick = onCancel) { Text("取消") }
                    JobState.DONE -> {
                        if (j.files.isNotEmpty()) {
                            TextButton(onClick = onOpen) { Text("開啟") }
                            TextButton(onClick = onShare) { Text("分享") }
                        }
                        TextButton(onClick = onDetail) { Text("紀錄") }
                        TextButton(onClick = onRemove) { Text("移除") }
                    }
                    JobState.FAIL, JobState.CANCEL -> {
                        TextButton(onClick = onRetry) { Text("重試") }
                        if (j.state == JobState.FAIL) TextButton(onClick = onDetail) { Text("原因") }
                        TextButton(onClick = onRemove) { Text("移除") }
                    }
                }
            }
        }
    }
}

/** 單選對話框（深色模式、語言） */
@Composable
private fun PickDialog(title: String, options: List<Pair<String, String>>, selected: String,
                       onPick: (String) -> Unit, onClose: () -> Unit) {
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(title) },
        text = {
            Column {
                for ((key, label) in options) {
                    TextButton(onClick = { onPick(key) }) { Text((if (key == selected) "● " else "○ ") + tr(label)) }
                }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("關閉") } }
    )
}
