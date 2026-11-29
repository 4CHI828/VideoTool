package tw.chi828.videotool

import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
val TOOL_NAMES = linkedMapOf("compress" to "壓縮", "mp3" to "轉 MP3", "cut" to "剪輯", "merge" to "合併")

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
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            for ((key, label) in TOOL_NAMES) {
                OutlinedButton(onClick = { onPick(key) }, modifier = Modifier.weight(1f),
                    contentPadding = PaddingValues(horizontal = 4.dp)) { Text(label, maxLines = 1) }
            }
        }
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

    val one = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { u ->
        if (u != null) uris = listOf(u.toString())
    }
    val many = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { list ->
        if (list.size == 1) Actions.toast(ctx, "合併至少要選兩個影片（長按可以多選）")
        if (list.size > 1) uris = list.map { it.toString() }
    }

    if (tool.isNotEmpty() && uris.isNotEmpty()) {
        val names = uris.map { displayName(ctx, Uri.parse(it)) }
        val close = { tool = ""; uris = emptyList() }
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
                        "compress" -> Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            for ((k, label) in listOf("high" to "畫質好", "mid" to "一般", "small" to "省空間")) {
                                FilterChip(selected = level == k, onClick = { level = k }, label = { Text(label) })
                            }
                        }
                        "mp3" -> Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            for (q in listOf("320", "192", "128")) {
                                FilterChip(selected = aq == q, onClick = { aq = q }, label = { Text("${q}k") })
                            }
                        }
                        "cut" -> {
                            OutlinedTextField(value = start, onValueChange = { start = it }, singleLine = true,
                                label = { Text("開始（例 1:30，空白＝從頭）") })
                            OutlinedTextField(value = end, onValueChange = { end = it }, singleLine = true,
                                label = { Text("結束（空白＝到最後）") })
                            FilterChip(selected = exact, onClick = { exact = !exact }, label = { Text("精準切割（較慢）") })
                            Text("不勾選時很快、畫質不變，但起點可能早一兩秒。", style = MaterialTheme.typography.bodySmall)
                        }
                        "merge" -> Text("由上到下依序合併，按 ↑ 調整順序。", style = MaterialTheme.typography.bodySmall)
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    val opts = JSONObject().put("level", level).put("aq", aq)
                        .put("start", start).put("end", end).put("exact", exact)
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
        when (key) {
            "merge" -> many.launch(arrayOf("video/*"))
            "compress" -> one.launch(arrayOf("video/*"))
            else -> one.launch(arrayOf("video/*", "audio/*"))
        }
    }
}
