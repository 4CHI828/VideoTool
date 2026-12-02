package tw.chi828.videotool

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.DocumentsContract
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * 自動上傳 YouTube（手機版）
 * - 下載完成後自動上傳
 * - 監看資料夾：資料夾裡新增的影片，3 分鐘沒再變大就上傳（打開 App 時和背景約每 15 分鐘檢查）
 * 上傳設定用「上傳影片」最後一次用的設定（隱私、播放清單、標題範本…），只傳 YouTube。
 */
object AutoUpload {
    private const val STABLE_MS = 3 * 60 * 1000L
    private val VIDEO_MIME = listOf("video/")

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("auto_upload", Context.MODE_PRIVATE)

    fun afterDownload(ctx: Context): Boolean = prefs(ctx).getBoolean("after_download", false)
    fun setAfterDownload(ctx: Context, v: Boolean) = prefs(ctx).edit().putBoolean("after_download", v).apply()

    /** 監看的資料夾：[(tree uri, 顯示名稱)] */
    fun dirs(ctx: Context): List<Pair<String, String>> {
        val a = JSONArray(prefs(ctx).getString("dirs", "[]"))
        return (0 until a.length()).map { a.getJSONObject(it).let { o -> o.getString("uri") to o.optString("name") } }
    }

    private fun saveDirs(ctx: Context, list: List<Pair<String, String>>) {
        val a = JSONArray()
        list.forEach { (u, n) -> a.put(JSONObject().put("uri", u).put("name", n)) }
        prefs(ctx).edit().putString("dirs", a.toString()).apply()
    }

    private fun done(ctx: Context): MutableSet<String> =
        (prefs(ctx).getStringSet("done", emptySet()) ?: emptySet()).toMutableSet()

    private fun saveDone(ctx: Context, s: Set<String>) =
        prefs(ctx).edit().putStringSet("done", s.toList().takeLast(5000).toSet()).apply()

    /** 加資料夾：資料夾裡現有的影片當作已處理，只上傳之後新增的。回傳略過幾個 */
    fun addDir(ctx: Context, tree: Uri): Int {
        try {
            ctx.contentResolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION)
        } catch (_: Exception) {
        }
        val name = tree.lastPathSegment?.substringAfterLast(':')?.ifEmpty { null } ?: tree.toString()
        val list = dirs(ctx).filter { it.first != tree.toString() } + (tree.toString() to name)
        saveDirs(ctx, list)
        val d = done(ctx)
        var n = 0
        for (f in listVideos(ctx, tree)) if (d.add(f.uri)) n++
        saveDone(ctx, d)
        schedule(ctx)
        return n
    }

    fun removeDir(ctx: Context, uri: String) {
        saveDirs(ctx, dirs(ctx).filter { it.first != uri })
        try {
            ctx.contentResolver.releasePersistableUriPermission(Uri.parse(uri), Intent.FLAG_GRANT_READ_URI_PERMISSION)
        } catch (_: Exception) {
        }
        schedule(ctx)
    }

    data class Doc(val uri: String, val name: String, val size: Long, val modified: Long)

    /** 列出資料夾（含子資料夾）裡的影片；略過「已上傳」資料夾 */
    private fun listVideos(ctx: Context, tree: Uri): List<Doc> {
        val out = mutableListOf<Doc>()
        val rootId = try { DocumentsContract.getTreeDocumentId(tree) } catch (_: Exception) { return out }
        val stack = ArrayDeque(listOf(rootId))
        var guard = 0
        while (stack.isNotEmpty() && guard++ < 500) {
            val id = stack.removeLast()
            val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, id)
            val cols = arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID, DocumentsContract.Document.COLUMN_DISPLAY_NAME,
                DocumentsContract.Document.COLUMN_MIME_TYPE, DocumentsContract.Document.COLUMN_SIZE,
                DocumentsContract.Document.COLUMN_LAST_MODIFIED)
            try {
                ctx.contentResolver.query(children, cols, null, null, null)?.use { c ->
                    while (c.moveToNext()) {
                        val docId = c.getString(0)
                        val name = c.getString(1) ?: ""
                        val mime = c.getString(2) ?: ""
                        if (mime == DocumentsContract.Document.MIME_TYPE_DIR) {
                            if (name != "已上傳") stack.add(docId)
                        } else if (VIDEO_MIME.any { mime.startsWith(it) } && !name.endsWith("_合併.mp4")) {
                            out += Doc(DocumentsContract.buildDocumentUriUsingTree(tree, docId).toString(), name,
                                c.getLong(3), c.getLong(4))
                        }
                    }
                }
            } catch (_: Exception) {
            }
        }
        return out
    }

    /** 檢查監看資料夾；錄完（3 分鐘沒變大）的新影片加入上傳。回傳加入幾個 */
    fun scan(ctx: Context, background: Boolean = false): Int {
        val dirs = dirs(ctx)
        if (dirs.isEmpty()) return 0
        val d = done(ctx)
        val seen = JSONObject(prefs(ctx).getString("seen", "{}"))
        val now = System.currentTimeMillis()
        var added = 0
        for ((tree, _) in dirs) {
            for (f in listVideos(ctx, Uri.parse(tree))) {
                if (f.uri in d) continue
                val prev = seen.optJSONObject(f.uri)
                if (prev == null || prev.optLong("size") != f.size) {
                    seen.put(f.uri, JSONObject().put("size", f.size).put("t", now))
                    continue
                }
                if (now - prev.optLong("t") >= STABLE_MS && (f.modified == 0L || now - f.modified >= STABLE_MS) && f.size > 0) {
                    if (background) {
                        // 背景：系統可能不讓 App 開始上傳 → 先試；不行就通知，等打開 App 再上傳（不標記已處理）
                        val ok = try { DownloadService.kick(ctx); true } catch (_: Exception) { false }
                        if (!ok) {
                            Notify.subscription(ctx, 7301, "自動上傳 YouTube", "有新影片要上傳　點一下打開 App 開始")
                            continue
                        }
                    }
                    d.add(f.uri)
                    seen.remove(f.uri)
                    enqueue(ctx, f.uri, f.name)
                    added++
                }
            }
        }
        prefs(ctx).edit().putString("seen", seen.toString()).apply()
        saveDone(ctx, d)
        return added
    }

    /** 用「上傳影片」最後一次的設定，加一個只傳 YouTube 的上傳工作 */
    fun enqueue(ctx: Context, uri: String, name: String) {
        val sp = Actions.prefs(ctx)
        val opts = JSONObject()
            .put("dests", JSONArray(listOf("yt")))
            .put("title", sp.getString("up_title", "{檔名}")).put("desc", sp.getString("up_desc", ""))
            .put("tags", sp.getString("up_tags", "")).put("priv", sp.getString("up_priv", "unlisted"))
            .put("cat", sp.getString("up_cat", "22")).put("lang", sp.getString("up_lang", "zh-TW"))
            .put("folder", sp.getString("up_folder", "VideoTool")).put("share", false)
            .put("tid", sp.getString("up_tid", "21")).put("copy", "1").put("src", "")
            .put("playlist", sp.getString("up_list", "")).put("auto", true)
            .put("extra", JSONObject()).put("extraNames", JSONObject())
        Jobs.addTool("upload", listOf(uri), listOf(name), opts.toString())
        DownloadService.kick(ctx)
    }

    /** 下載完成時呼叫（DownloadService） */
    fun onDownloaded(ctx: Context, files: List<SavedFile>) {
        if (!afterDownload(ctx)) return
        for (f in files) if (f.mime.startsWith("video/")) enqueue(ctx, f.uri, f.name.substringAfterLast('/'))
    }

    fun schedule(context: Context) {
        val ctx = context.applicationContext
        val wm = WorkManager.getInstance(ctx)
        if (dirs(ctx).isEmpty()) {
            wm.cancelUniqueWork("auto_upload")
            return
        }
        val work = PeriodicWorkRequestBuilder<AutoUploadWorker>(15, TimeUnit.MINUTES).build()
        wm.enqueueUniquePeriodicWork("auto_upload", ExistingPeriodicWorkPolicy.KEEP, work)
    }
}

class AutoUploadWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        try {
            AutoUpload.scan(applicationContext, background = true)
        } catch (_: Exception) {
        }
        return Result.success()
    }
}

@Composable
fun AutoUploadDialog(ctx: Context, onClose: () -> Unit) {
    var afterDl by remember { mutableStateOf(AutoUpload.afterDownload(ctx)) }
    var dirs by remember { mutableStateOf(AutoUpload.dirs(ctx)) }
    val pickTree = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { u ->
        if (u != null) {
            val n = AutoUpload.addDir(ctx.applicationContext, u)
            dirs = AutoUpload.dirs(ctx)
            Actions.toast(ctx, "已加入。資料夾裡現有的 $n 個影片不會上傳，只上傳之後新增的")
        }
    }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("自動上傳 YouTube") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text("上傳時用「工具 → 上傳影片」最後一次的設定（標題、說明、隱私、播放清單、語言），只傳 YouTube。要先在「上傳帳號」登入 YouTube。",
                    style = MaterialTheme.typography.bodySmall)
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                    Text("下載完成後自動上傳", Modifier.weight(1f))
                    Switch(checked = afterDl, onCheckedChange = { afterDl = it; AutoUpload.setAfterDownload(ctx, it) })
                }
                Text("監看資料夾", style = MaterialTheme.typography.titleSmall)
                Text("資料夾裡新增的影片，3 分鐘沒再變大就上傳（打開 App 時和背景約每 15 分鐘檢查一次）。新加資料夾時，裡面現有的影片不會上傳。",
                    style = MaterialTheme.typography.bodySmall)
                if (dirs.isEmpty()) Text("（還沒有設定）", style = MaterialTheme.typography.bodySmall)
                for ((u, name) in dirs) {
                    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(name, Modifier.weight(1f))
                        TextButton(onClick = { AutoUpload.removeDir(ctx, u); dirs = AutoUpload.dirs(ctx) }) { Text("移除") }
                    }
                }
                TextButton(onClick = { pickTree.launch(null) }) { Text("＋ 新增資料夾") }
                Text("背景檢查需要把本 App 的省電策略設成「無限制」。", style = MaterialTheme.typography.bodySmall)
            }
        },
        confirmButton = {
            TextButton(onClick = {
                val n = AutoUpload.scan(ctx.applicationContext)
                Actions.toast(ctx, if (n > 0) "已加入 $n 個上傳工作" else "目前沒有要上傳的新影片")
            }) { Text("立即檢查") }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("關閉") } }
    )
}
