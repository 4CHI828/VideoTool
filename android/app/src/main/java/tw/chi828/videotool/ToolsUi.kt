package tw.chi828.videotool

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.graphics.Color
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import org.json.JSONObject

/** 影片工具與字幕功能：代號 → 名稱 */
private val VIDEO_TOOLS = linkedMapOf(
    "compress" to "壓縮", "mp3" to "轉 MP3", "cut" to "剪輯", "merge" to "合併",
    "orient" to "直橫轉換", "chroma" to "綠幕去背", "silence" to "剪靜音", "brand" to "片頭片尾",
)
private val SUB_TOOLS = linkedMapOf(
    "transcribe" to "轉字幕", "burn" to "燒字幕", "translate" to "翻譯字幕", "summary" to "摘要章節",
    "edit" to "編輯字幕",
)
private val UPLOAD_TOOLS = linkedMapOf("upload" to "上傳影片", "account" to "上傳帳號")
val TOOL_NAMES: Map<String, String> = VIDEO_TOOLS + SUB_TOOLS + UPLOAD_TOOLS + ("model" to "下載模型") +
    ("glogin" to "登入 Google")

/** 檔名自然排序：2 排在 10 前面 */
private fun naturalCompare(a: String, b: String): Int {
    val re = Regex("\\d+|\\D+")
    val pa = re.findAll(a.lowercase()).map { it.value }.toList()
    val pb = re.findAll(b.lowercase()).map { it.value }.toList()
    for (i in 0 until minOf(pa.size, pb.size)) {
        val x = pa[i]
        val y = pb[i]
        val c = if (x[0].isDigit() && y[0].isDigit()) {
            val nx = x.trimStart('0')
            val ny = y.trimStart('0')
            if (nx.length != ny.length) nx.length - ny.length else nx.compareTo(ny)
        } else x.compareTo(y)
        if (c != 0) return c
    }
    return pa.size - pb.size
}

private fun displayName(ctx: Context, uri: Uri): String {
    try {
        ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
            if (c.moveToFirst()) c.getString(0)?.let { return it }
        }
    } catch (_: Exception) {
    }
    return uri.lastPathSegment?.substringAfterLast('/') ?: "video.mp4"
}

@Composable
fun ToolButtons(onPick: (String) -> Unit) {
    Column {
        for ((title, group) in listOf("影片工具（手機裡的檔案）" to VIDEO_TOOLS, "字幕" to SUB_TOOLS,
                "上傳到 YouTube、雲端硬碟、B 站" to UPLOAD_TOOLS)) {
            Text(title, style = MaterialTheme.typography.labelLarge)
            for (row in group.entries.chunked(4)) {
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    for ((key, label) in row) {
                        OutlinedButton(onClick = { onPick(key) }, modifier = Modifier.weight(1f),
                            contentPadding = PaddingValues(horizontal = 4.dp)) { Text(label, maxLines = 1) }
                    }
                    // 補空位，讓最後一排的按鈕和上面一樣寬
                    for (i in row.size until 4) Spacer(Modifier.weight(1f))
                }
            }
        }
    }
}

/** 一排單選鈕（放不下可以左右滑） */
@Composable
private fun Choices(label: String, options: List<Pair<String, String>>, selected: String, onSelect: (String) -> Unit) {
    Text(label, style = MaterialTheme.typography.labelMedium)
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        for ((key, text) in options) {
            FilterChip(selected = selected == key, onClick = { onSelect(key) }, label = { Text(text) })
        }
    }
}

/** 選一個附加檔案（背景、片頭、片尾、浮水印），可以清掉 */
@Composable
private fun ExtraFile(ctx: Context, label: String, uri: String, onChoose: () -> Unit, onClear: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        TextButton(onClick = onChoose) { Text(label) }
        Text(if (uri.isEmpty()) "（未選）" else displayName(ctx, Uri.parse(uri)), modifier = Modifier.weight(1f),
            maxLines = 1, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall)
        if (uri.isNotEmpty()) TextButton(onClick = onClear) { Text("✕") }
    }
}

/** 選檔案 → 設定 → 加入工作清單。回傳「開始某個工具」的函式 */
@Composable
fun rememberToolStarter(): (String) -> Unit {
    val ctx = LocalContext.current
    var tool by rememberSaveable { mutableStateOf("") }
    var uris by rememberSaveable { mutableStateOf(listOf<String>()) }
    var level by rememberSaveable { mutableStateOf("mid") }
    var aq by rememberSaveable { mutableStateOf("192") }
    var start by rememberSaveable { mutableStateOf("") }
    var end by rememberSaveable { mutableStateOf("") }
    var exact by rememberSaveable { mutableStateOf(false) }
    var target by rememberSaveable { mutableStateOf("wide") }
    var style by rememberSaveable { mutableStateOf("blur") }
    var keyColor by rememberSaveable { mutableStateOf("green") }
    var strength by rememberSaveable { mutableStateOf("mid") }
    var bg by rememberSaveable { mutableStateOf("black") }
    var noise by rememberSaveable { mutableStateOf("normal") }
    var minlen by rememberSaveable { mutableStateOf("0.8") }
    var position by rememberSaveable { mutableStateOf("br") }
    var bgFile by rememberSaveable { mutableStateOf("") }
    var intro by rememberSaveable { mutableStateOf("") }
    var outro by rememberSaveable { mutableStateOf("") }
    var logo by rememberSaveable { mutableStateOf("") }
    var picking by rememberSaveable { mutableStateOf("") }
    var subFile by rememberSaveable { mutableStateOf("") }
    var speech by rememberSaveable { mutableStateOf("auto") }
    var model by rememberSaveable { mutableStateOf(Actions.prefs(ctx).getString("model", "sensevoice") ?: "sensevoice") }
    var prompt by rememberSaveable { mutableStateOf("") }
    var toEnglish by rememberSaveable { mutableStateOf(false) }
    var deleted by remember { mutableStateOf(0) }      // 刪除模型後讓畫面重新檢查
    var showMgr by remember { mutableStateOf(false) }

    if (showMgr) ModelManagerDialog(ctx, deleted, { deleted++ }) { showMgr = false }
    var traditional by rememberSaveable { mutableStateOf("yes") }
    var size by rememberSaveable { mutableStateOf("mid") }
    var color by rememberSaveable { mutableStateOf("white") }
    var look by rememberSaveable { mutableStateOf("box") }
    var subPos by rememberSaveable { mutableStateOf("bottom") }
    var lang by rememberSaveable { mutableStateOf("zh-TW") }
    var layout by rememberSaveable { mutableStateOf("only") }
    var every by rememberSaveable { mutableStateOf("3") }
    val editSubtitle = rememberSubEditor()
    val sp = Actions.prefs(ctx)
    var upDests by rememberSaveable { mutableStateOf(sp.getString("up_dests", "yt") ?: "yt") }
    var upTitle by rememberSaveable { mutableStateOf(sp.getString("up_title", "{檔名}") ?: "{檔名}") }
    var upDesc by rememberSaveable { mutableStateOf(sp.getString("up_desc", "{章節}") ?: "{章節}") }
    var upTags by rememberSaveable { mutableStateOf(sp.getString("up_tags", "") ?: "") }
    var upPriv by rememberSaveable { mutableStateOf(sp.getString("up_priv", "unlisted") ?: "unlisted") }
    var upCat by rememberSaveable { mutableStateOf(sp.getString("up_cat", "22") ?: "22") }
    var upLang by rememberSaveable { mutableStateOf(sp.getString("up_lang", "zh-TW") ?: "zh-TW") }
    var upFolder by rememberSaveable { mutableStateOf(sp.getString("up_folder", "VideoTool") ?: "VideoTool") }
    var upShare by rememberSaveable { mutableStateOf(sp.getBoolean("up_share", false)) }
    var upTid by rememberSaveable { mutableStateOf(sp.getString("up_tid", "21") ?: "21") }
    var upCopy by rememberSaveable { mutableStateOf(sp.getString("up_copy", "1") ?: "1") }
    var upSrc by rememberSaveable { mutableStateOf("") }
    var upList by rememberSaveable { mutableStateOf(sp.getString("up_list", "") ?: "") }
    var lists by remember { mutableStateOf<List<String>?>(null) }
    var listMsg by remember { mutableStateOf("") }
    var upSub by rememberSaveable { mutableStateOf("") }
    var upThumb by rememberSaveable { mutableStateOf("") }
    var upDescFile by rememberSaveable { mutableStateOf("") }
    var showAccount by remember { mutableStateOf(false) }
    if (showAccount) AccountDialog { showAccount = false }

    val one = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { u ->
        if (u != null) uris = listOf(u.toString())
    }
    val many = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { list ->
        if (tool == "merge" && list.size == 1) Actions.toast(ctx, "合併至少要選兩個影片（長按可以多選）")
        else if (list.isNotEmpty()) uris = list.map { it.toString() }
    }
    val extraPick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { u ->
        val s = u?.toString() ?: return@rememberLauncherForActivityResult
        when (picking) {
            "bg" -> bgFile = s
            "intro" -> intro = s
            "outro" -> outro = s
            "logo" -> logo = s
            "sub" -> subFile = s
            "upsub" -> upSub = s
            "upthumb" -> upThumb = s
            "updesc" -> upDescFile = s
        }
    }
    fun choose(key: String, mime: String) {
        picking = key
        extraPick.launch(arrayOf(mime))
    }

    if (tool.isNotEmpty() && uris.isNotEmpty()) {
        val names = uris.map { displayName(ctx, Uri.parse(it)) }
        val close = { tool = ""; uris = emptyList() }
        val extras = when (tool) {
            "chroma" -> if (bg == "image" || bg == "video") mapOf("bg" to bgFile) else emptyMap()
            "brand" -> mapOf("intro" to intro, "outro" to outro, "logo" to logo)
            "burn" -> mapOf("sub" to subFile)
            "upload" -> mapOf("sub" to upSub, "thumb" to upThumb, "desc" to upDescFile)
            else -> emptyMap()
        }.filterValues { it.isNotEmpty() }
        val chosen = SPEECH_MODELS.firstOrNull { it.key == model } ?: SPEECH_MODELS[0]
        val downloaded = remember(chosen.key, deleted, tool) { chosen.ready(ctx) }
        val ready = when (tool) {
            "transcribe" -> downloaded              // 和電腦版一樣：辨識時不會自動下載，要先按「下載模型」
            "chroma" -> !(bg == "image" || bg == "video") || bgFile.isNotEmpty()
            "brand" -> extras.isNotEmpty()
            "burn" -> subFile.isNotEmpty()
            "upload" -> upDests.isNotEmpty() && !("bili" in upDests && upCopy == "2" && upSrc.isBlank())
            else -> true
        }
        AlertDialog(
            onDismissRequest = close,
            title = { Text(TOOL_NAMES[tool] ?: "") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    names.forEachIndexed { i, name ->
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text((if (names.size > 1) "${i + 1}. " else "") + name, modifier = Modifier.weight(1f),
                                maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall)
                            if (tool == "merge") {
                                TextButton(enabled = i > 0, contentPadding = PaddingValues(horizontal = 6.dp), onClick = {
                                    uris = uris.toMutableList().also { it[i - 1] = uris[i]; it[i] = uris[i - 1] }
                                }) { Text("↑") }
                                TextButton(enabled = i < uris.size - 1, contentPadding = PaddingValues(horizontal = 6.dp), onClick = {
                                    uris = uris.toMutableList().also { it[i + 1] = uris[i]; it[i] = uris[i + 1] }
                                }) { Text("↓") }
                                TextButton(contentPadding = PaddingValues(horizontal = 6.dp), onClick = {
                                    uris = uris.toMutableList().also { it.removeAt(i) }
                                }) { Text("✕") }
                            }
                        }
                    }
                    Spacer(Modifier.height(8.dp))
                    when (tool) {
                        "compress" -> Choices("程度", listOf("high" to "畫質好", "mid" to "一般", "small" to "省空間"),
                            level) { level = it }
                        "mp3" -> Choices("音質", listOf("320" to "320k", "192" to "192k", "128" to "128k"), aq) { aq = it }
                        "cut" -> {
                            OutlinedTextField(value = start, onValueChange = { start = it }, singleLine = true,
                                label = { Text("開始（例 1:30，空白＝從頭）") })
                            OutlinedTextField(value = end, onValueChange = { end = it }, singleLine = true,
                                label = { Text("結束（空白＝到最後）") })
                            FilterChip(selected = exact, onClick = { exact = !exact }, label = { Text("精準切割（較慢）") })
                            Text("不勾選時很快、畫質不變，但起點可能早一兩秒。", style = MaterialTheme.typography.bodySmall)
                        }
                        "merge" -> {
                            Text("由上到下依序合併（上面編號就是合併順序），可用 ↑ ↓ 調整、✕ 移除。", style = MaterialTheme.typography.bodySmall)
                            Row {
                                TextButton(onClick = {
                                    uris = uris.sortedWith(Comparator { a, b -> naturalCompare(displayName(ctx, Uri.parse(a)), displayName(ctx, Uri.parse(b))) })
                                }) { Text("檔名排序") }
                                TextButton(onClick = { uris = uris.reversed() }) { Text("反轉順序") }
                            }
                        }
                        "orient" -> {
                            Choices("轉成", listOf("wide" to "橫式 16:9", "tall" to "直式 9:16", "square" to "正方形"),
                                target) { target = it }
                            Choices("空白處", listOf("blur" to "模糊畫面", "black" to "黑色", "white" to "白色"),
                                style) { style = it }
                        }
                        "chroma" -> {
                            Choices("要去掉的顏色", listOf("green" to "綠幕", "blue" to "藍幕"), keyColor) { keyColor = it }
                            Choices("強度", listOf("low" to "弱", "mid" to "中", "high" to "強"), strength) { strength = it }
                            Choices("換成", listOf("black" to "黑色", "white" to "白色", "image" to "圖片", "video" to "影片"),
                                bg) { if (it != bg) bgFile = ""; bg = it }
                            if (bg == "image") ExtraFile(ctx, "選背景圖片", bgFile, { choose("bg", "image/*") }) { bgFile = "" }
                            if (bg == "video") ExtraFile(ctx, "選背景影片", bgFile, { choose("bg", "video/*") }) { bgFile = "" }
                            Text("還有綠邊就調強；人物被吃掉就調弱。", style = MaterialTheme.typography.bodySmall)
                        }
                        "silence" -> {
                            Choices("判斷標準", listOf("normal" to "一般", "loose" to "寬鬆（較吵）", "strict" to "嚴格"),
                                noise) { noise = it }
                            Choices("超過幾秒沒聲音才剪", listOf("0.5" to "0.5 秒", "0.8" to "0.8 秒", "1.5" to "1.5 秒"),
                                minlen) { minlen = it }
                        }
                        "brand" -> {
                            ExtraFile(ctx, "選片頭", intro, { choose("intro", "video/*") }) { intro = "" }
                            ExtraFile(ctx, "選片尾", outro, { choose("outro", "video/*") }) { outro = "" }
                            ExtraFile(ctx, "選浮水印圖", logo, { choose("logo", "image/*") }) { logo = "" }
                            if (logo.isNotEmpty()) Choices("浮水印位置",
                                listOf("tl" to "左上", "tr" to "右上", "bl" to "左下", "br" to "右下"), position) { position = it }
                            Text("至少選一項。每個影片各輸出一個成品，浮水印只加在正片上。",
                                style = MaterialTheme.typography.bodySmall)
                        }
                        "transcribe" -> {
                            Choices("辨識模型", SPEECH_MODELS.map { it.key to it.name }, model) {
                                model = it
                                Actions.prefs(ctx).edit().putString("model", it).apply()
                            }
                            Text("${tr(chosen.note)}　${chosen.size}", style = MaterialTheme.typography.bodySmall)
                            TextButton(onClick = { showMgr = true }) { Text("管理全部模型（大小、下載、刪除）") }
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text(if (downloaded) "● 已下載" else "● 未下載",
                                    color = if (downloaded) Color(0xFF2E7D32) else Color(0xFFE65100),
                                    modifier = Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                                if (downloaded) {
                                    TextButton(onClick = { chosen.delete(ctx); deleted++ }) { Text("刪除模型") }
                                } else {
                                    TextButton(onClick = {
                                        Jobs.addTool("model", emptyList(), listOf("${tr("下載模型")}：${chosen.name}"),
                                            JSONObject().put("model", chosen.key).toString())
                                        DownloadService.kick(ctx)
                                        Actions.toast(ctx, "開始下載模型，完成後再按一次「轉字幕」")
                                        close()
                                    }) { Text("下載模型") }
                                }
                            }
                            if (chosen.mb >= 1000) Text("大模型很吃記憶體，手機上可能很慢或跑到一半被系統關掉。",
                                style = MaterialTheme.typography.bodySmall)
                            Choices("說話的語言", listOf("auto" to "自動", "zh" to "國語", "yue" to "粵語", "en" to "英文",
                                "ja" to "日文", "ko" to "韓文"), speech) { speech = it }
                            Choices("中文字幕", listOf("yes" to "轉成台灣繁體", "no" to "不轉換"), traditional) { traditional = it }
                            if (chosen.whisper && chosen.key != "breeze") {
                                FilterChip(selected = toEnglish, onClick = { toEnglish = !toEnglish },
                                    label = { Text("翻譯成英文字幕") })
                            }
                            if (chosen.whisper || chosen.key == "qwen3") {
                                OutlinedTextField(value = prompt, onValueChange = { prompt = it }, singleLine = true,
                                    label = { Text("提示詞（人名、專有名詞，用逗號分開）") })
                            }
                            Text("在手機上辨識，聲音不會上傳。下載模型建議用 Wi-Fi；長影片會跑很久、手機會發熱，建議邊充電邊跑。",
                                style = MaterialTheme.typography.bodySmall)
                        }
                        "burn" -> {
                            ExtraFile(ctx, "選字幕檔", subFile, { choose("sub", "*/*") }) { subFile = "" }
                            Choices("字的大小", listOf("small" to "小", "mid" to "中", "large" to "大"), size) { size = it }
                            Choices("顏色", listOf("white" to "白色", "yellow" to "黃色"), color) { color = it }
                            Choices("樣式", listOf("box" to "半透明底", "outline" to "黑色外框"), look) { look = it }
                            Choices("位置", listOf("bottom" to "下方", "top" to "上方"), subPos) { subPos = it }
                        }
                        "translate" -> {
                            Choices("翻譯成", listOf("zh-TW" to "繁體中文", "en" to "英文", "ja" to "日文", "ko" to "韓文",
                                "zh-CN" to "簡體中文"), lang) { lang = it }
                            Choices("排版", listOf("only" to "只有譯文", "top" to "雙語（譯文在上）",
                                "bottom" to "雙語（譯文在下）"), layout) { layout = it }
                            Text("使用 Google 翻譯，需要網路；字幕文字會傳到 Google。", style = MaterialTheme.typography.bodySmall)
                        }
                        "upload" -> {
                            val ds = upDests.split(",").filter { it.isNotEmpty() }.toSet()
                            Text("上傳到", style = MaterialTheme.typography.labelMedium)
                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                for ((k, t) in listOf("yt" to "YouTube", "drive" to "雲端硬碟", "bili" to "B 站")) {
                                    FilterChip(selected = k in ds, onClick = {
                                        val n = if (k in ds) ds - k else ds + k
                                        upDests = listOf("yt", "drive", "bili").filter { it in n }.joinToString(",")
                                    }, label = { Text(t) })
                                }
                            }
                            TextButton(onClick = { showAccount = true }) { Text("帳號登入狀態…") }
                            OutlinedTextField(value = upTitle, onValueChange = { upTitle = it }, singleLine = true,
                                label = { Text("標題（{檔名} 會換成檔名）") })
                            OutlinedTextField(value = upDesc, onValueChange = { upDesc = it }, minLines = 2, maxLines = 5,
                                label = { Text("說明（{章節} 會換成下面選的文字檔）") })
                            ExtraFile(ctx, "選章節／說明文字檔", upDescFile, { choose("updesc", "text/*") }) { upDescFile = "" }
                            OutlinedTextField(value = upTags, onValueChange = { upTags = it }, singleLine = true,
                                label = { Text("標籤（用逗號分開）") })
                            if ("yt" in ds) {
                                Choices("YouTube 隱私", listOf("public" to "公開", "unlisted" to "不公開", "private" to "私人"),
                                    upPriv) { upPriv = it }
                                Choices("分類", listOf("22" to "人物與網誌", "20" to "遊戲", "24" to "娛樂", "10" to "音樂",
                                    "27" to "教育", "28" to "科學與技術", "17" to "運動", "19" to "旅遊"), upCat) { upCat = it }
                                Choices("影片語言", listOf("zh-TW" to "中文（台灣）", "zh-HK" to "中文（香港）",
                                    "zh-CN" to "中文（中國）", "en" to "英文", "ja" to "日文", "ko" to "韓文"), upLang) { upLang = it }
                                ExtraFile(ctx, "選字幕檔（.srt）", upSub, { choose("upsub", "*/*") }) { upSub = "" }
                                OutlinedTextField(value = upList, onValueChange = { upList = it }, singleLine = true,
                                    label = { Text("播放清單（空白＝不加入；打新名稱會自動建立）") })
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    TextButton(onClick = {
                                        listMsg = "讀取中…"
                                        kotlin.concurrent.thread {
                                            var got: List<String>? = null
                                            var err = ""
                                            while (!Engine.ready.value) Thread.sleep(300)
                                            Engine.run(ctx.applicationContext, listOf("account", "playlists")) { ev ->
                                                when (ev.optString("ev")) {
                                                    "playlists" -> {
                                                        val a = ev.optJSONArray("items")
                                                        got = if (a == null) emptyList()
                                                        else (0 until a.length()).map { a.getString(it) }
                                                    }
                                                    "error" -> err = ev.optString("detail")
                                                }
                                            }
                                            lists = got
                                            listMsg = when {
                                                got == null -> "✘ " + err.ifEmpty { "讀不到播放清單" }
                                                got!!.isEmpty() -> "頻道還沒有播放清單，直接打名稱就會建立"
                                                else -> ""
                                            }
                                        }
                                    }) { Text("選擇現有清單…") }
                                    if (upList.isNotEmpty()) TextButton(onClick = { upList = "" }) { Text("✕") }
                                }
                                if (listMsg.isNotEmpty()) Text(listMsg, style = MaterialTheme.typography.bodySmall)
                                lists?.takeIf { it.isNotEmpty() }?.let { ls ->
                                    Choices("點一下選擇", ls.map { it to it }, upList) { upList = it }
                                }
                            }
                            if ("yt" in ds || "bili" in ds) {
                                ExtraFile(ctx, "選縮圖／封面", upThumb, { choose("upthumb", "image/*") }) { upThumb = "" }
                            }
                            if ("drive" in ds) {
                                OutlinedTextField(value = upFolder, onValueChange = { upFolder = it }, singleLine = true,
                                    label = { Text("雲端硬碟資料夾") })
                                FilterChip(selected = upShare, onClick = { upShare = !upShare },
                                    label = { Text("建立分享連結") })
                            }
                            if ("bili" in ds) {
                                Choices("B 站分區", listOf("21" to "日常", "17" to "單機遊戲", "65" to "網路遊戲",
                                    "172" to "手機遊戲", "171" to "電子競技", "138" to "搞笑", "76" to "美食",
                                    "201" to "科學科普", "122" to "野生技能", "31" to "翻唱"), upTid) { upTid = it }
                                Choices("類型", listOf("1" to "自製", "2" to "轉載"), upCopy) { upCopy = it }
                                if (upCopy == "2") OutlinedTextField(value = upSrc, onValueChange = { upSrc = it },
                                    singleLine = true, label = { Text("轉載來源（原影片網址）") })
                                if (upThumb.isEmpty()) Text("沒選封面時會自動從影片截一張。",
                                    style = MaterialTheme.typography.bodySmall)
                            }
                            Text("影片會先複製一份到 App 暫存區再上傳，長影片請確認手機空間足夠；上傳時可以切到其他 App。",
                                style = MaterialTheme.typography.bodySmall)
                        }
                        "summary" -> {
                            Choices("章節間隔", listOf("2" to "2 分鐘", "3" to "3 分鐘", "5" to "5 分鐘"), every) { every = it }
                            Text("在手機上挑出重點句，並產生可貼到 YouTube 的章節。", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(enabled = ready, onClick = {
                    val files = JSONObject()
                    val fileNames = JSONObject()
                    for ((k, u) in extras) {
                        files.put(k, u)
                        fileNames.put(k, displayName(ctx, Uri.parse(u)))
                    }
                    val opts = JSONObject().put("level", level).put("aq", aq)
                        .put("start", start).put("end", end).put("exact", exact)
                        .put("target", target).put("style", style)
                        .put("key", keyColor).put("strength", strength).put("bg", bg)
                        .put("noise", noise).put("minlen", minlen).put("position", position)
                        .put("extra", files).put("extraNames", fileNames)
                        .put("speech", speech).put("traditional", traditional == "yes")
                        .put("model", model).put("prompt", prompt).put("translate", toEnglish)
                        .put("size", size).put("color", color).put("pos", subPos)
                        .put("lang", lang).put("layout", layout).put("every", every)
                    if (tool == "burn") opts.put("style", look)
                    if (tool == "upload") {
                        opts.put("dests", JSONArray(upDests.split(",").filter { it.isNotEmpty() }))
                            .put("title", upTitle).put("desc", upDesc).put("tags", upTags).put("priv", upPriv)
                            .put("cat", upCat).put("lang", upLang).put("folder", upFolder).put("share", upShare)
                            .put("tid", upTid).put("copy", upCopy).put("src", upSrc).put("playlist", upList.trim())
                        sp.edit().putString("up_dests", upDests).putString("up_title", upTitle)
                            .putString("up_desc", upDesc).putString("up_tags", upTags).putString("up_priv", upPriv)
                            .putString("up_cat", upCat).putString("up_lang", upLang).putString("up_folder", upFolder)
                            .putBoolean("up_share", upShare).putString("up_tid", upTid).putString("up_copy", upCopy)
                            .putString("up_list", upList.trim()).apply()
                    }
                    Jobs.addTool(tool, uris, names, opts.toString())
                    DownloadService.kick(ctx)
                    Actions.toast(ctx, "已加入工作清單")
                    close()
                }) { Text("開始") }
            },
            dismissButton = { TextButton(onClick = close) { Text("取消") } }
        )
    }

    return { key ->
        if (key == "edit") {
            editSubtitle()
        } else if (key == "account") {
            showAccount = true
        } else {
            tool = key
            uris = emptyList()
            start = ""
            end = ""
            bgFile = ""
            subFile = ""
            when (key) {
                "merge", "brand" -> many.launch(arrayOf("video/*"))
                "mp3", "cut", "silence", "transcribe" -> one.launch(arrayOf("video/*", "audio/*"))
                "translate", "summary" -> one.launch(arrayOf("*/*"))
                "upload" -> {
                    upSub = ""
                    upThumb = ""
                    upDescFile = ""
                    upSrc = ""
                    one.launch(arrayOf("video/*", "audio/*"))
                }
                else -> one.launch(arrayOf("video/*"))
            }
        }
    }
}


/** 呼叫引擎查詢／設定上傳帳號；回傳 (帳號狀態, 訊息) */
private fun accountCall(ctx: Context, args: List<String>): Pair<JSONObject?, String> {
    while (!Engine.ready.value) Thread.sleep(300)
    var info: JSONObject? = null
    var msg = ""
    try {
        Engine.run(ctx.applicationContext, listOf("account") + args) { ev ->
            when (ev.optString("ev")) {
                "account" -> info = ev
                "ok" -> msg = ev.optString("v")
                "error" -> msg = "✘ " + ev.optString("detail")
            }
        }
    } catch (e: Throwable) {
        msg = "✘ ${e.message}"
    }
    return info to msg
}

/** 上傳帳號：Google 憑證檔、登入 YouTube／雲端硬碟、登入 B 站 */
@Composable
private fun AccountDialog(onClose: () -> Unit) {
    val ctx = LocalContext.current
    var info by remember { mutableStateOf<JSONObject?>(null) }
    var refresh by remember { mutableStateOf(0) }
    androidx.compose.runtime.LaunchedEffect(refresh) {
        info = null
        kotlin.concurrent.thread { info = accountCall(ctx, listOf("status")).first ?: JSONObject() }
    }
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { u ->
        if (u != null) kotlin.concurrent.thread {
            val f = java.io.File(ctx.cacheDir, "google_client.json")
            try {
                ctx.contentResolver.openInputStream(u)?.use { input -> f.outputStream().use { input.copyTo(it) } }
                val (_, msg) = accountCall(ctx, listOf("set_client", f.absolutePath))
                Actions.toast(ctx, msg.ifEmpty { "已設定" })
            } catch (e: Exception) {
                Actions.toast(ctx, "讀不到檔案：${e.message}")
            } finally {
                f.delete()
            }
            refresh++
        }
    }
    fun login(part: String, name: String) {
        Jobs.addTool("glogin", emptyList(), listOf("登入 Google（$name）"), JSONObject().put("part", part).toString())
        DownloadService.kick(ctx)
        Actions.toast(ctx, "瀏覽器會打開 Google 登入，完成後回到這裡")
        onClose()
    }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("上傳帳號") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                val i = info
                val g = i?.optJSONObject("google")
                Text("Google（YouTube、雲端硬碟）", style = MaterialTheme.typography.titleSmall)
                if (i == null) {
                    Text("讀取中…", style = MaterialTheme.typography.bodySmall)
                } else {
                    val ok = Color(0xFF2E7D32)
                    val no = Color(0xFFE65100)
                    val client = g?.optBoolean("client") == true
                    Text(if (client) "● 憑證檔：已設定" else "● 憑證檔：未設定", color = if (client) ok else no,
                        style = MaterialTheme.typography.bodySmall)
                    val yt = g?.optBoolean("yt") == true
                    Text("● YouTube：" + if (yt) g?.optString("channel")?.ifEmpty { "已登入" } else "未登入",
                        color = if (yt) ok else no, style = MaterialTheme.typography.bodySmall)
                    val dr = g?.optBoolean("drive") == true
                    Text("● 雲端硬碟：" + if (dr) "已登入" else "未登入", color = if (dr) ok else no,
                        style = MaterialTheme.typography.bodySmall)
                }
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    TextButton(onClick = { pick.launch(arrayOf("application/json", "text/*", "*/*")) }) { Text("選擇憑證檔") }
                    TextButton(onClick = { login("yt", "YouTube") }) { Text("登入 YouTube") }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    TextButton(onClick = { login("drive", "雲端硬碟") }) { Text("登入雲端硬碟") }
                    TextButton(onClick = {
                        kotlin.concurrent.thread { Actions.toast(ctx, accountCall(ctx, listOf("google_logout")).second); refresh++ }
                    }) { Text("Google 登出") }
                }
                Text("憑證檔要先在 Google Cloud 建立（電腦版「上傳」分頁按「設定 Google…」有完整步驟），" +
                    "可以和電腦版用同一個 JSON 檔：傳到手機後在這裡選擇。",
                    style = MaterialTheme.typography.bodySmall)
                Spacer(Modifier.height(12.dp))
                Text("B 站", style = MaterialTheme.typography.titleSmall)
                val b = i?.optString("bili") ?: ""
                Text(if (i == null) "讀取中…" else if (b.isNotEmpty()) "● $b" else "● 未登入",
                    color = if (b.isNotEmpty()) Color(0xFF2E7D32) else Color(0xFFE65100),
                    style = MaterialTheme.typography.bodySmall)
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    TextButton(onClick = {
                        val site = Cookies.sites.firstOrNull { it.name == "Bilibili" }
                        if (site != null) ctx.startActivity(android.content.Intent(ctx, LoginActivity::class.java)
                            .putExtra("url", site.url).putExtra("name", site.name))
                    }) { Text("登入 B 站") }
                    TextButton(onClick = { refresh++ }) { Text("重新整理") }
                }
                Text("在 App 裡登入 B 站後按右上角「完成」，再按「重新整理」確認。", style = MaterialTheme.typography.bodySmall)
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("關閉") } }
    )
}


private fun dirSize(f: java.io.File): Long = if (f.isFile) f.length() else f.walkTopDown().filter { it.isFile }.sumOf { it.length() }

private fun modelBytes(ctx: Context, m: SpeechModel): Long =
    if (!m.ready(ctx)) 0L else if (m.whisper) m.file(ctx).length() else dirSize(m.file(ctx).parentFile ?: m.file(ctx))

/** 所有語音模型：狀態、實際佔用、下載／刪除、總佔用 */
@Composable
fun ModelManagerDialog(ctx: Context, version: Int, onChange: () -> Unit, onClose: () -> Unit) {
    var tick by remember { mutableStateOf(0) }
    val rows = SPEECH_MODELS.map { it to modelBytes(ctx, it) }
    val total = rows.sumOf { it.second }
    fun fmt(b: Long) = if (b >= 1_000_000_000) "%.2f GB".format(b / 1e9) else "%.0f MB".format(b / 1e6)
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("語音模型管理") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text("共佔用 ${fmt(total)}（${rows.count { it.second > 0 }} 個模型）　刷新 $tick", style = MaterialTheme.typography.bodySmall)
                for ((m, b) in rows) {
                    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 4.dp)) {
                        Column(Modifier.weight(1f)) {
                            Text(m.name, style = MaterialTheme.typography.bodyMedium)
                            Text(if (b > 0) "● 已下載　${fmt(b)}" else "○ 未下載　約 ${m.size}",
                                color = if (b > 0) Color(0xFF2E7D32) else Color(0xFFE65100), style = MaterialTheme.typography.bodySmall)
                        }
                        if (b > 0) TextButton(onClick = { m.delete(ctx); tick++; onChange() }) { Text("刪除") }
                        else TextButton(onClick = {
                            Jobs.addTool("model", emptyList(), listOf("下載模型：${m.name}"), JSONObject().put("model", m.key).toString())
                            DownloadService.kick(ctx)
                            Actions.toast(ctx, "開始下載：${m.name}")
                        }) { Text("下載") }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("關閉") } }
    )
}
