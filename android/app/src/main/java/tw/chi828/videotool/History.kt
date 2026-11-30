package tw.chi828.videotool

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors

/** 一筆下載紀錄（App 關掉再開也會保留） */
data class HistEntry(
    val time: Long, val title: String, val url: String, val fmt: String,
    val ok: Boolean, val note: String, val files: List<SavedFile>,
)

object History {
    val list = MutableStateFlow<List<HistEntry>>(emptyList())
    private var loaded = false
    private val io = Executors.newSingleThreadExecutor()
    private const val MAX = 2000

    private fun file(ctx: Context) = File(ctx.filesDir, "history.json")

    @Synchronized
    fun load(ctx: Context) {
        if (loaded) return
        loaded = true
        try {
            val arr = JSONArray(file(ctx).readText())
            list.value = (0 until arr.length()).map { i ->
                val o = arr.getJSONObject(i)
                val fs = o.optJSONArray("files") ?: JSONArray()
                HistEntry(o.optLong("time"), o.optString("title"), o.optString("url"), o.optString("fmt"),
                    o.optBoolean("ok"), o.optString("note"),
                    (0 until fs.length()).map { k ->
                        val f = fs.getJSONObject(k)
                        SavedFile(f.optString("uri"), f.optString("name"), f.optString("mime"))
                    })
            }
        } catch (_: Exception) {
        }
    }

    private fun save(ctx: Context) {
        val snap = list.value
        io.execute {
            val arr = JSONArray()
            for (e in snap) {
                val fs = JSONArray()
                for (f in e.files) fs.put(JSONObject().put("uri", f.uri).put("name", f.name).put("mime", f.mime))
                arr.put(JSONObject().put("time", e.time).put("title", e.title).put("url", e.url).put("fmt", e.fmt)
                    .put("ok", e.ok).put("note", e.note).put("files", fs))
            }
            try {
                val tmp = File(ctx.filesDir, "history.tmp")
                tmp.writeText(arr.toString())
                tmp.renameTo(file(ctx))
            } catch (_: Exception) {
            }
        }
    }

    @Synchronized
    fun add(ctx: Context, e: HistEntry) {
        load(ctx)
        list.value = (listOf(e) + list.value).take(MAX)
        save(ctx)
    }

    @Synchronized
    fun remove(ctx: Context, e: HistEntry) {
        list.value = list.value.filter { it !== e }
        save(ctx)
    }

    @Synchronized
    fun clear(ctx: Context) {
        list.value = emptyList()
        save(ctx)
    }

    /** 之前成功下載過的同一個網址 */
    fun downloaded(ctx: Context, url: String): HistEntry? {
        load(ctx)
        return list.value.firstOrNull { it.ok && it.url == url }
    }
}

private val DATE = SimpleDateFormat("yyyy/MM/dd HH:mm", Locale.getDefault())

private fun openSaved(ctx: Context, f: SavedFile) {
    try {
        val i = if (f.uri.startsWith("http")) Intent(Intent.ACTION_VIEW, Uri.parse(f.uri))
        else Intent(Intent.ACTION_VIEW).setDataAndType(Uri.parse(f.uri), f.mime)
        ctx.startActivity(i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (_: Throwable) {
        Actions.toast(ctx, "打不開：檔案可能已經被刪除或移走")
    }
}

private fun shareSaved(ctx: Context, e: HistEntry) {
    val i = if (e.files.isEmpty() || e.files.all { it.uri.startsWith("http") }) {
        Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, e.url)
    } else {
        val uris = ArrayList(e.files.map { Uri.parse(it.uri) })
        (if (uris.size == 1) Intent(Intent.ACTION_SEND).putExtra(Intent.EXTRA_STREAM, uris[0])
        else Intent(Intent.ACTION_SEND_MULTIPLE).putParcelableArrayListExtra(Intent.EXTRA_STREAM, uris))
            .setType(if (e.files.map { it.mime.substringBefore('/') }.distinct().size == 1)
                e.files[0].mime.substringBefore('/') + "/*" else "*/*")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    }
    try {
        ctx.startActivity(Intent.createChooser(i, "分享").addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    } catch (_: Throwable) {
    }
}

/** 下載紀錄畫面：搜尋、開啟、分享、重新下載、刪除 */
@Composable
fun HistoryDialog(onClose: () -> Unit) {
    val ctx = LocalContext.current
    LaunchedEffect(Unit) { kotlin.concurrent.thread { History.load(ctx) } }
    val all by History.list.collectAsState()
    var q by remember { mutableStateOf("") }
    var askClear by remember { mutableStateOf(false) }
    Dialog(onDismissRequest = onClose, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
            Column(Modifier.padding(12.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("下載紀錄", style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
                    if (all.isNotEmpty()) TextButton(onClick = { askClear = true }) { Text("清除全部") }
                    TextButton(onClick = onClose) { Text("關閉") }
                }
                OutlinedTextField(value = q, onValueChange = { q = it }, singleLine = true,
                    modifier = Modifier.fillMaxWidth(), label = { Text("搜尋標題或網址") })
                val shown = if (q.isBlank()) all else all.filter {
                    it.title.contains(q, true) || it.url.contains(q, true) || it.files.any { f -> f.name.contains(q, true) }
                }
                Text(if (all.isEmpty()) "還沒有紀錄。下載完成或失敗的影片會記在這裡。" else "共 ${shown.size} 筆",
                    style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(vertical = 6.dp))
                LazyColumn(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    itemsIndexed(shown, key = { i, e -> "${e.time}_${i}_${e.url.hashCode()}" }) { _, e -> HistCard(ctx, e) }
                }
            }
        }
    }
    if (askClear) AlertDialog(
        onDismissRequest = { askClear = false },
        title = { Text("清除全部紀錄") },
        text = { Text("只會清掉紀錄，已經下載的檔案不會被刪除。") },
        confirmButton = { TextButton(onClick = { History.clear(ctx); askClear = false }) { Text("清除") } },
        dismissButton = { TextButton(onClick = { askClear = false }) { Text("取消") } }
    )
}

@Composable
private fun HistCard(ctx: Context, e: HistEntry) {
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(horizontal = 12.dp, vertical = 8.dp)) {
            Text(e.title.ifBlank { e.url }, maxLines = 2, overflow = TextOverflow.Ellipsis,
                style = MaterialTheme.typography.titleSmall)
            val fmt = when (e.fmt) { "mp3" -> "MP3"; "both" -> "MP3+MP4"; "" -> ""; else -> "MP4" }
            val state = if (e.ok) "✔ ${e.files.size} 個檔案" else "✘ ${e.note}"
            Text(listOf(DATE.format(Date(e.time)), fmt, state).filter { it.isNotEmpty() }.joinToString("　"),
                color = if (e.ok) Color(0xFF2E7D32) else Color(0xFFC62828), style = MaterialTheme.typography.bodySmall)
            if (e.title != e.url) Text(e.url, maxLines = 1, overflow = TextOverflow.Ellipsis,
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                if (e.files.isNotEmpty()) TextButton(onClick = { openSaved(ctx, e.files[0]) }) { Text("開啟") }
                TextButton(onClick = { shareSaved(ctx, e) }) { Text("分享") }
                TextButton(onClick = {
                    if (Actions.addJob(ctx, e.url)) {
                        DownloadService.kick(ctx)
                        Actions.toast(ctx, "已加入下載")
                    } else Actions.toast(ctx, "這個網址已經在下載清單裡")
                }) { Text("再下載") }
                TextButton(onClick = {
                    (ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager)
                        .setPrimaryClip(ClipData.newPlainText("url", e.url))
                    Actions.toast(ctx, "已複製網址")
                }) { Text("複製") }
                TextButton(onClick = { History.remove(ctx, e) }) { Text("刪除") }
            }
        }
    }
}
