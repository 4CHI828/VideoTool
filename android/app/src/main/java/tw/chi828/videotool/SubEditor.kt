package tw.chi828.videotool

import android.content.Context
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import java.nio.ByteBuffer
import java.nio.charset.Charset
import java.nio.charset.CodingErrorAction

/** 一句字幕；時間保留成文字讓使用者直接改 */
data class Cue(val id: Int, val start: String, val end: String, val text: String)

private val TIME = Regex("(?:(\\d+):)?(\\d{1,2}):(\\d{1,2})(?:[,.](\\d{1,3}))?")

fun parseTime(s: String): Long? {
    val m = TIME.matchEntire(s.trim()) ?: return null
    val (h, min, sec, frac) = m.destructured
    return (h.toLongOrNull() ?: 0L) * 3600000 + min.toLong() * 60000 + sec.toLong() * 1000 +
        frac.padEnd(3, '0').toLong()
}

fun formatTime(ms: Long): String {
    val t = ms.coerceAtLeast(0)
    return "%02d:%02d:%02d,%03d".format(t / 3600000, t / 60000 % 60, t / 1000 % 60, t % 1000)
}

fun parseSrt(text: String): List<Cue> {
    val out = ArrayList<Cue>()
    for (block in text.removePrefix("﻿").replace("\r\n", "\n").replace('\r', '\n').split(Regex("\n\\s*\n"))) {
        val lines = block.trim('\n').split('\n')
        val i = lines.indexOfFirst { it.contains("-->") }
        if (i < 0) continue
        val a = parseTime(lines[i].substringBefore("-->")) ?: continue
        val b = parseTime(lines[i].substringAfter("-->").trim().substringBefore(' ')) ?: continue
        out.add(Cue(out.size, formatTime(a), formatTime(b), lines.drop(i + 1).joinToString("\n").trim()))
    }
    return out
}

fun toSrt(cues: List<Cue>): String = cues.mapIndexed { i, c ->
    "${i + 1}\n${formatTime(parseTime(c.start) ?: 0)} --> ${formatTime(parseTime(c.end) ?: 0)}\n${c.text.trim()}\n"
}.joinToString("\n")

/** UTF-8 讀不了就當成 Big5（舊字幕常見） */
private fun decode(bytes: ByteArray): String = try {
    Charsets.UTF_8.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(bytes)).toString()
} catch (_: Exception) {
    String(bytes, Charset.forName("Big5"))
}

private fun read(ctx: Context, uri: Uri): List<Cue> = try {
    ctx.contentResolver.openInputStream(uri)?.use { parseSrt(decode(it.readBytes())) } ?: emptyList()
} catch (_: Exception) {
    emptyList()
}

/** 字幕編輯器。回傳「選一個字幕檔來編輯」的函式 */
@Composable
fun rememberSubEditor(): () -> Unit {
    val ctx = LocalContext.current
    val cues = remember { mutableStateListOf<Cue>() }
    var open by remember { mutableStateOf(false) }
    var dirty by remember { mutableStateOf(false) }
    var confirmClose by remember { mutableStateOf(false) }
    var shift by remember { mutableStateOf("") }

    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { u ->
        if (u != null) {
            val list = read(ctx, u)
            if (list.isEmpty()) Actions.toast(ctx, "這個檔案沒有讀到字幕（支援 .srt／.vtt）")
            else {
                cues.clear()
                cues.addAll(list)
                dirty = false
                open = true
            }
        }
    }
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/x-subrip")) { u ->
        if (u != null) {
            try {
                ctx.contentResolver.openOutputStream(u, "wt")?.use { it.write(toSrt(cues).toByteArray()) }
                dirty = false
                Actions.toast(ctx, "已儲存")
            } catch (e: Exception) {
                Actions.toast(ctx, "儲存失敗：${e.message}")
            }
        }
    }

    if (open) {
        Dialog(
            onDismissRequest = { if (dirty) confirmClose = true else open = false },
            properties = DialogProperties(usePlatformDefaultWidth = false)
        ) {
            Surface(Modifier.fillMaxSize()) {
                Column(Modifier.padding(12.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text("字幕編輯（${cues.size} 句）", style = MaterialTheme.typography.titleMedium,
                            modifier = Modifier.weight(1f))
                        TextButton(onClick = {
                            if (cues.any { parseTime(it.start) == null || parseTime(it.end) == null })
                                Actions.toast(ctx, "有時間格式不對（例 00:01:23,500），請先改好")
                            else save.launch("字幕.srt")
                        }) { Text("另存") }
                        TextButton(onClick = { if (dirty) confirmClose = true else open = false }) { Text("關閉") }
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        OutlinedTextField(value = shift, onValueChange = { shift = it }, singleLine = true,
                            label = { Text("整體位移秒數（可負）") }, modifier = Modifier.weight(1f))
                        TextButton(onClick = {
                            val ms = shift.trim().toDoubleOrNull()?.let { (it * 1000).toLong() }
                            if (ms == null) Actions.toast(ctx, "請輸入數字，例如 1.5 或 -2")
                            else {
                                for (i in cues.indices) {
                                    val c = cues[i]
                                    val a = parseTime(c.start) ?: continue
                                    val b = parseTime(c.end) ?: continue
                                    cues[i] = c.copy(start = formatTime(a + ms), end = formatTime(b + ms))
                                }
                                dirty = true
                                shift = ""
                            }
                        }) { Text("套用") }
                    }
                    LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        itemsIndexed(cues, key = { _, c -> c.id }) { i, c ->
                            Column {
                                Row(verticalAlignment = Alignment.CenterVertically) {
                                    Text("${i + 1}", modifier = Modifier.width(32.dp))
                                    OutlinedTextField(value = c.start, singleLine = true, modifier = Modifier.weight(1f),
                                        isError = parseTime(c.start) == null,
                                        onValueChange = { cues[i] = c.copy(start = it); dirty = true })
                                    OutlinedTextField(value = c.end, singleLine = true, modifier = Modifier.weight(1f),
                                        isError = parseTime(c.end) == null,
                                        onValueChange = { cues[i] = c.copy(end = it); dirty = true })
                                    TextButton(onClick = { cues.removeAt(i); dirty = true }) { Text("✕") }
                                }
                                OutlinedTextField(value = c.text, modifier = Modifier.fillMaxWidth(),
                                    onValueChange = { cues[i] = c.copy(text = it); dirty = true })
                            }
                        }
                    }
                }
            }
        }
    }

    if (confirmClose) {
        AlertDialog(
            onDismissRequest = { confirmClose = false },
            title = { Text("尚未儲存") },
            text = { Text("字幕改過但還沒儲存，確定要關閉嗎？") },
            confirmButton = { TextButton(onClick = { confirmClose = false; open = false }) { Text("不儲存，關閉") } },
            dismissButton = { TextButton(onClick = { confirmClose = false }) { Text("繼續編輯") } }
        )
    }

    return { pick.launch(arrayOf("*/*")) }
}
