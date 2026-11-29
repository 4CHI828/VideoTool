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
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import org.json.JSONObject

/** 影片工具：代號 → 名稱 */
val TOOL_NAMES = linkedMapOf(
    "compress" to "壓縮", "mp3" to "轉 MP3", "cut" to "剪輯", "merge" to "合併",
    "orient" to "直橫轉換", "chroma" to "綠幕去背", "silence" to "剪靜音", "brand" to "片頭片尾",
)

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
        Text("影片工具（手機裡的檔案）", style = MaterialTheme.typography.labelLarge)
        for (row in TOOL_NAMES.entries.chunked(4)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                for ((key, label) in row) {
                    OutlinedButton(onClick = { onPick(key) }, modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(horizontal = 4.dp)) { Text(label, maxLines = 1) }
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
            else -> emptyMap()
        }.filterValues { it.isNotEmpty() }
        val ready = when (tool) {
            "chroma" -> !(bg == "image" || bg == "video") || bgFile.isNotEmpty()
            "brand" -> extras.isNotEmpty()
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
        tool = key
        uris = emptyList()
        start = ""
        end = ""
        bgFile = ""
        when (key) {
            "merge", "brand" -> many.launch(arrayOf("video/*"))
            "mp3", "cut", "silence" -> one.launch(arrayOf("video/*", "audio/*"))
            else -> one.launch(arrayOf("video/*"))
        }
    }
}
