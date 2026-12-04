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
import androidx.compose.material3.OutlinedTextField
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
import androidx.work.Data
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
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

    /** 這個資料夾自己的標題／說明範本（空白＝用「上傳影片」最後一次的設定） */
    fun tplOf(ctx: Context, tree: String): Pair<String, String> =
        (prefs(ctx).getString("tpl_title_$tree", "") ?: "") to (prefs(ctx).getString("tpl_desc_$tree", "") ?: "")

    fun setTpl(ctx: Context, tree: String, title: String, desc: String) {
        prefs(ctx).edit().putString("tpl_title_$tree", title.trim()).putString("tpl_desc_$tree", desc).apply()
    }

    /** 這個資料夾自己的隱私／標籤／播放清單（空白＝用「上傳影片」最後一次的設定） */
    fun extraOf(ctx: Context, tree: String): Triple<String, String, String> = Triple(
        prefs(ctx).getString("priv_$tree", "") ?: "", prefs(ctx).getString("tags_$tree", "") ?: "",
        prefs(ctx).getString("list_$tree", "") ?: "")

    fun setExtra(ctx: Context, tree: String, priv: String, tags: String, list: String) {
        prefs(ctx).edit().putString("priv_$tree", priv).putString("tags_$tree", tags.trim()).putString("list_$tree", list.trim()).apply()
    }

    /** 太短的錄影不上傳（分鐘，0＝都上傳） */
    fun minLen(ctx: Context): Int = prefs(ctx).getInt("minlen", 3)
    fun setMinLen(ctx: Context, v: Int) = prefs(ctx).edit().putInt("minlen", v).apply()

    /** 監看資料夾的影片上傳成功後，保留幾天再自動刪除原檔（0＝不刪） */
    fun keepDays(ctx: Context): Int = prefs(ctx).getInt("keep_days", 0)
    fun setKeepDays(ctx: Context, v: Int) = prefs(ctx).edit().putInt("keep_days", v).apply()

    private fun durationMs(ctx: Context, uri: String): Long {
        val r = android.media.MediaMetadataRetriever()
        return try {
            r.setDataSource(ctx, Uri.parse(uri))
            r.extractMetadata(android.media.MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0L
        } catch (_: Exception) {
            0L
        } finally {
            try { r.release() } catch (_: Exception) { }
        }
    }

    /** 上傳成功：記下時間，超過保留天數再刪原檔 */
    fun onUploaded(ctx: Context, job: Job) {
        try {
            val o = JSONObject(job.opts)
            if (!o.optBoolean("auto") || o.optString("tree").isEmpty()) return
            val m = JSONObject(prefs(ctx).getString("uploaded", "{}"))
            for (u in job.inputs) {
                val moved = moveToDone(ctx, o.optString("tree"), u)        // 和電腦版一樣：成功後移到「已上傳」資料夾
                m.put(moved ?: u, System.currentTimeMillis())
            }
            prefs(ctx).edit().putString("uploaded", m.toString()).apply()
        } catch (_: Exception) {
        }
    }

    /** 把影片移到監看資料夾裡的「已上傳」；成功回傳新位置，沒有權限等失敗就回傳 null（檔案留在原地） */
    private fun moveToDone(ctx: Context, tree: String, fileUri: String): String? {
        return try {
            val t = Uri.parse(tree)
            val rootId = DocumentsContract.getTreeDocumentId(t)
            val rootUri = DocumentsContract.buildDocumentUriUsingTree(t, rootId)
            var doneUri: Uri? = null
            val kids = DocumentsContract.buildChildDocumentsUriUsingTree(t, rootId)
            ctx.contentResolver.query(kids, arrayOf(DocumentsContract.Document.COLUMN_DOCUMENT_ID,
                DocumentsContract.Document.COLUMN_DISPLAY_NAME, DocumentsContract.Document.COLUMN_MIME_TYPE),
                null, null, null)?.use { c ->
                while (c.moveToNext()) {
                    if (c.getString(1) == "已上傳" && c.getString(2) == DocumentsContract.Document.MIME_TYPE_DIR) {
                        doneUri = DocumentsContract.buildDocumentUriUsingTree(t, c.getString(0))
                        break
                    }
                }
            }
            val target = doneUri ?: DocumentsContract.createDocument(
                ctx.contentResolver, rootUri, DocumentsContract.Document.MIME_TYPE_DIR, "已上傳") ?: return null
            val src = Uri.parse(fileUri)
            val parentId = DocumentsContract.getDocumentId(src).substringBeforeLast('/')
            val parentUri = DocumentsContract.buildDocumentUriUsingTree(t, parentId)
            DocumentsContract.moveDocument(ctx.contentResolver, src, parentUri, target)?.toString()
        } catch (_: Exception) {
            null
        }
    }

    private fun purgeUploaded(ctx: Context) {
        val days = keepDays(ctx)
        if (days <= 0) return
        try {
            val m = JSONObject(prefs(ctx).getString("uploaded", "{}"))
            val limit = System.currentTimeMillis() - days * 86400000L
            var changed = false
            for (k in m.keys().asSequence().toList()) {
                if (m.optLong(k) >= limit) continue
                try {
                    DocumentsContract.deleteDocument(ctx.contentResolver, Uri.parse(k))
                    m.remove(k)
                    changed = true
                } catch (_: java.io.FileNotFoundException) {
                    m.remove(k)
                    changed = true
                } catch (_: Exception) {
                    // 沒有刪除權限（舊的資料夾只授權讀取）：把資料夾移除再重新加入就會有權限
                }
            }
            if (changed) prefs(ctx).edit().putString("uploaded", m.toString()).apply()
        } catch (_: Exception) {
        }
    }

    /** 上傳失敗（非登入問題）：10、20、30 分鐘後自動重試，最多 3 次；額度用完則 6 小時後 */
    fun onFailed(ctx: Context, job: Job, short: String) {
        try {
            val o = JSONObject(job.opts)
            if (!o.optBoolean("auto") || short.contains("登入") || job.inputs.isEmpty()) return
            val n = o.optInt("retries", 0)
            if (n >= 3) return
            val delay = if (short.contains("額度")) 360L else 10L * (n + 1)
            val data = Data.Builder().putStringArray("uris", job.inputs.toTypedArray())
                .putStringArray("names", job.names.toTypedArray())
                .putString("tree", o.optString("tree")).putInt("n", n + 1).build()
            val req = OneTimeWorkRequestBuilder<AutoRetryWorker>().setInitialDelay(delay, TimeUnit.MINUTES).setInputData(data).build()
            WorkManager.getInstance(ctx).enqueue(req)
            Jobs.update(job.id) { it.copy(status = "⏳ 失敗，$delay 分鐘後自動重試（第 ${n + 1}/3 次）") }
        } catch (_: Exception) {
        }
    }

    private fun done(ctx: Context): MutableSet<String> =
        (prefs(ctx).getStringSet("done", emptySet()) ?: emptySet()).toMutableSet()

    private fun saveDone(ctx: Context, s: Set<String>) =
        prefs(ctx).edit().putStringSet("done", s.toList().takeLast(5000).toSet()).apply()

    /** 加資料夾：資料夾裡現有的影片當作已處理，只上傳之後新增的。回傳略過幾個 */
    fun addDir(ctx: Context, tree: Uri): Int {
        try {
            ctx.contentResolver.takePersistableUriPermission(
                tree, Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION)
        } catch (_: Exception) {
            try {
                ctx.contentResolver.takePersistableUriPermission(tree, Intent.FLAG_GRANT_READ_URI_PERMISSION)
            } catch (_: Exception) {
            }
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

    /** 直播錄影檔名 [日期][主播][標題] 的主播；不是這種檔名就回傳空字串 */
    private fun hostOf(name: String): String {
        val tags = Regex("\\[([^\\]]+)\\]").findAll(name.substringBeforeLast('.')).map { it.groupValues[1] }.toList()
        return if (tags.size >= 3) tags[1] else ""
    }

    /** 直播結束判定（分鐘）：同一個主播超過這麼久沒有新錄影，才把同一場的片段合併上傳 */
    fun gapMin(ctx: Context): Int = prefs(ctx).getInt("gap_min", 30)
    fun setGapMin(ctx: Context, v: Int) = prefs(ctx).edit().putInt("gap_min", v.coerceIn(1, 720)).apply()

    /** 檢查監看資料夾：同一個主播的片段都錄完、又過了「直播結束判定」分鐘沒有新檔，就合併成一支上傳。回傳加入幾個上傳工作 */
    fun scan(ctx: Context, background: Boolean = false): Int {
        purgeUploaded(ctx)
        val dirs = dirs(ctx)
        if (dirs.isEmpty()) return 0
        val d = done(ctx)
        val seen = JSONObject(prefs(ctx).getString("seen", "{}"))
        val now = System.currentTimeMillis()
        val gapMs = gapMin(ctx) * 60_000L
        var added = 0
        for ((tree, _) in dirs) {
            val ready = LinkedHashMap<String, MutableList<Doc>>()   // 主播（沒有主播名稱的檔案各自一組）→ 已錄完的片段
            val busy = HashSet<String>()                            // 還有片段在錄
            val lastT = HashMap<String, Long>()
            for (f in listVideos(ctx, Uri.parse(tree))) {
                if (f.uri in d) continue
                val host = hostOf(f.name)
                val key = host.ifEmpty { f.uri }
                val prev = seen.optJSONObject(f.uri)
                if (prev == null || prev.optLong("size") != f.size) {
                    seen.put(f.uri, JSONObject().put("size", f.size).put("t", now))
                    busy.add(key)
                    continue
                }
                if (!(now - prev.optLong("t") >= STABLE_MS && (f.modified == 0L || now - f.modified >= STABLE_MS) && f.size > 0)) {
                    busy.add(key)
                    continue
                }
                ready.getOrPut(key) { mutableListOf() }.add(f)
                val t = if (f.modified > 0) f.modified else prev.optLong("t")
                if (t > (lastT[key] ?: 0L)) lastT[key] = t
            }
            for ((key, files) in ready) {
                if (key in busy) continue
                val isLive = !key.startsWith("content:")
                if (isLive && now - (lastT[key] ?: now) < gapMs) continue        // 直播可能還沒結束，再等
                val sorted = files.sortedBy { it.name }
                val minMs = minLen(ctx) * 60_000L
                if (minMs > 0) {
                    val total = sorted.sumOf { durationMs(ctx, it.uri) }
                    if (total in 1 until minMs) {          // 太短（開播又馬上斷線的小片段）：不上傳，檔案不動
                        for (f in sorted) { d.add(f.uri); seen.remove(f.uri) }
                        continue
                    }
                }
                if (background) {
                    // 背景：系統可能不讓 App 開始上傳 → 先試；不行就通知，等打開 App 再上傳（不標記已處理）
                    val ok = try { DownloadService.kick(ctx); true } catch (_: Exception) { false }
                    if (!ok) {
                        Notify.subscription(ctx, 7301, "自動上傳 YouTube", "有新影片要上傳　點一下打開 App 開始")
                        continue
                    }
                }
                for (f in sorted) { d.add(f.uri); seen.remove(f.uri) }
                if (sorted.size == 1) enqueue(ctx, sorted[0].uri, sorted[0].name, tree)
                else enqueue(ctx, sorted.map { it.uri }, sorted.map { it.name }, tree)
                added++
            }
        }
        prefs(ctx).edit().putString("seen", seen.toString()).apply()
        saveDone(ctx, d)
        return added
    }

    /** 用「上傳影片」最後一次的設定，加一個只傳 YouTube 的上傳工作 */
    fun enqueue(ctx: Context, uri: String, name: String, tree: String? = null, retries: Int = 0) =
        enqueue(ctx, listOf(uri), listOf(name), tree, retries)

    /** 多個片段（同一場直播）：引擎先合併成一支再上傳 */
    fun enqueue(ctx: Context, uris: List<String>, names: List<String>, tree: String? = null, retries: Int = 0) {
        val sp = Actions.prefs(ctx)
        val own = if (tree != null) tplOf(ctx, tree) else ("" to "")
        val ex = if (tree != null) extraOf(ctx, tree) else Triple("", "", "")
        val opts = JSONObject()
            .put("dests", JSONArray(listOf("yt")))
            .put("title", own.first.ifBlank { sp.getString("up_title", "{檔名}") })
            .put("desc", own.second.ifBlank { sp.getString("up_desc", "") })
            .put("tags", ex.second.ifBlank { sp.getString("up_tags", "") }).put("priv", ex.first.ifBlank { sp.getString("up_priv", "unlisted") })
            .put("cat", sp.getString("up_cat", "22")).put("lang", sp.getString("up_lang", "zh-TW"))
            .put("folder", sp.getString("up_folder", "VideoTool")).put("share", false)
            .put("tid", sp.getString("up_tid", "21")).put("copy", "1").put("src", "")
            .put("playlist", ex.third.ifBlank { sp.getString("up_list", "") }).put("auto", true)
            .put("tree", tree ?: "").put("retries", retries).put("merge", uris.size > 1).put("parts", uris.size)
            .put("extra", JSONObject()).put("extraNames", JSONObject())
        Jobs.addTool("upload", uris, names, opts.toString())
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

class AutoRetryWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        try {
            val d = inputData
            val uris = d.getStringArray("uris")?.toList() ?: return Result.success()
            AutoUpload.enqueue(applicationContext, uris, d.getStringArray("names")?.toList() ?: uris.map { "video.mp4" },
                d.getString("tree")?.ifEmpty { null }, d.getInt("n", 1))
        } catch (_: Exception) {
        }
        return Result.success()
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
    var editTree by remember { mutableStateOf("") }
    var minLen by remember { mutableStateOf(AutoUpload.minLen(ctx).toString()) }
    var keepDays by remember { mutableStateOf(AutoUpload.keepDays(ctx).toString()) }
    var gapMin by remember { mutableStateOf(AutoUpload.gapMin(ctx).toString()) }
    var tplTitle by remember { mutableStateOf("") }
    var tplDesc by remember { mutableStateOf("") }
    var tplPriv by remember { mutableStateOf("") }
    var tplTags by remember { mutableStateOf("") }
    var tplList by remember { mutableStateOf("") }
    if (editTree.isNotEmpty()) {
        AlertDialog(
            onDismissRequest = { editTree = "" },
            title = { Text("這個資料夾的上傳設定") },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    Text("留空＝用「上傳影片」最後一次的標題／說明。可用 {檔名} {主播} {標題} {日期} {時間}。",
                        style = MaterialTheme.typography.bodySmall)
                    OutlinedTextField(value = tplTitle, onValueChange = { tplTitle = it }, label = { Text("標題範本") })
                    OutlinedTextField(value = tplDesc, onValueChange = { tplDesc = it }, label = { Text("說明範本") }, minLines = 3)
                    Text("隱私（留空＝用上傳影片的設定）", style = MaterialTheme.typography.bodySmall)
                    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        for ((k, v) in listOf("" to "預設", "public" to "公開", "unlisted" to "不公開", "private" to "私人"))
                            TextButton(onClick = { tplPriv = k }) { Text(if (tplPriv == k) "● $v" else v) }
                    }
                    OutlinedTextField(value = tplTags, onValueChange = { tplTags = it }, label = { Text("標籤（逗號分隔，留空＝預設）") })
                    OutlinedTextField(value = tplList, onValueChange = { tplList = it }, label = { Text("播放清單（名稱，留空＝預設）") })
                }
            },
            confirmButton = {
                TextButton(onClick = { AutoUpload.setTpl(ctx, editTree, tplTitle, tplDesc)
                    AutoUpload.setExtra(ctx, editTree, tplPriv, tplTags, tplList); editTree = "" }) { Text("儲存") }
            },
            dismissButton = { TextButton(onClick = { editTree = "" }) { Text("取消") } }
        )
    }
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
                        Text(name + if (AutoUpload.tplOf(ctx, u).let { it.first.isNotBlank() || it.second.isNotBlank() } || AutoUpload.extraOf(ctx, u).toList().any { it.isNotBlank() }) "（已自訂）" else "",
                            Modifier.weight(1f))
                        TextButton(onClick = {
                            AutoUpload.tplOf(ctx, u).let { tplTitle = it.first; tplDesc = it.second }
                            AutoUpload.extraOf(ctx, u).let { tplPriv = it.first; tplTags = it.second; tplList = it.third }
                            editTree = u
                        }) { Text("設定") }
                        TextButton(onClick = { AutoUpload.removeDir(ctx, u); dirs = AutoUpload.dirs(ctx) }) { Text("移除") }
                    }
                }
                TextButton(onClick = { pickTree.launch(null) }) { Text("＋ 新增資料夾") }
                OutlinedTextField(value = gapMin, label = { Text("直播結束判定（分鐘沒有新錄影＝這場結束，片段合併後上傳）") }, singleLine = true,
                    onValueChange = { v -> gapMin = v.filter { it.isDigit() }.take(3); AutoUpload.setGapMin(ctx, gapMin.toIntOrNull() ?: 30) })
                OutlinedTextField(value = minLen, label = { Text("短於幾分鐘的錄影不上傳（0＝都上傳）") }, singleLine = true,
                    onValueChange = { v -> minLen = v.filter { it.isDigit() }.take(3); AutoUpload.setMinLen(ctx, minLen.toIntOrNull() ?: 0) })
                OutlinedTextField(value = keepDays, label = { Text("上傳成功後保留幾天再刪除原檔（0＝不刪）") }, singleLine = true,
                    onValueChange = { v -> keepDays = v.filter { it.isDigit() }.take(4); AutoUpload.setKeepDays(ctx, keepDays.toIntOrNull() ?: 0) })
                Text("上傳成功後影片會移到資料夾裡的「已上傳」（需要寫入權限；舊的資料夾請移除後重新加入，否則會留在原地）。自動刪除只會刪「已上傳」裡超過天數的影片。上傳失敗（不是登入問題）會自動重試 3 次。",
                    style = MaterialTheme.typography.bodySmall)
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
