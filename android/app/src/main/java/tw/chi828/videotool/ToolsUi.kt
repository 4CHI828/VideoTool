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
val TOOL_NAMES: Map<String, String> = VIDEO_TOOLS + SUB_TOOLS + ("model" to "下載模型")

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
        for ((title, group) in listOf("影片工具（手機裡的檔案）" to VIDEO_TOOLS, "字幕" to SUB_TOOLS)) {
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
    var traditional by rememberSaveable { mutableStateOf("yes") }
    var size by rememberSaveable { mutableStateOf("mid") }
    var color by rememberSaveable { mutableStateOf("white") }
    var look by rememberSaveable { mutableStateOf("box") }
    var subPos by rememberSaveable { mutableStateOf("bottom") }
    var lang by rememberSaveable { mutableStateOf("zh-TW") }
    var layout by rememberSaveable { mutableStateOf("only") }
    var every by rememberSaveable { mutableStateOf("3") }
    val editSubtitle = rememberSubEditor()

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
            else -> emptyMap()
        }.filterValues { it.isNotEmpty() }
        val chosen = SPEECH_MODELS.firstOrNull { it.key == model } ?: SPEECH_MODELS[0]
        val downloaded = remember(chosen.key, deleted, tool) { chosen.ready(ctx) }
        val ready = when (tool) {
            "transcribe" -> downloaded              // 和電腦版一樣：辨識時不會自動下載，要先按「下載模型」
            "chroma" -> !(bg == "image" || bg == "video") || bgFile.isNotEmpty()
            "brand" -> extras.isNotEmpty()
            "burn" -> subFile.isNotEmpty()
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
                            if (tool == "merge" && i > 0) TextButton(onClick = {
                                uris = uris.toMutableList().also { it[i - 1] = uris[i]; it[i] = uris[i - 1] }
                            }) { Text("↑") }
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
                        "merge" -> Text("由上到下依序合併，按 ↑ 調整順序。", style = MaterialTheme.typography.bodySmall)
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
                else -> one.launch(arrayOf("video/*"))
            }
        }
    }
}
