package tw.chi828.videotool

import android.content.Context
import android.os.Handler
import android.os.Looper
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

data class Sub(
    val url: String,
    val name: String,
    val fmt: String,
    val vq: String,
    val aq: String,
    val seen: List<String> = emptyList(),
    val last: Long = 0L,
    val note: String = "尚未檢查",
    val init: Boolean = true,       // 剛訂閱：只記下現有影片
    val recent: Int = 0,            // 剛訂閱時順便下載最近幾部
)

/** 訂閱頻道：開 App 時檢查有沒有新影片，有就加入下載（做法和電腦版相同） */
object Subs {
    val list = mutableStateListOf<Sub>()
    private val main = Handler(Looper.getMainLooper())
    private val busy = HashSet<String>()
    private const val EVERY = 6L * 3600 * 1000
    private var loaded = false

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("subscriptions", Context.MODE_PRIVATE)

    fun load(ctx: Context) {
        if (loaded) return
        loaded = true
        try {
            val arr = JSONArray(prefs(ctx).getString("list", "[]"))
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val s = o.optJSONArray("seen") ?: JSONArray()
                list.add(Sub(o.getString("url"), o.optString("name"), o.optString("fmt", "mp4"), o.optString("vq", "1080"),
                    o.optString("aq", "192"), List(s.length()) { s.getString(it) }, o.optLong("last"),
                    o.optString("note"), o.optBoolean("init"), o.optInt("recent")))
            }
        } catch (_: Exception) {
        }
    }

    private fun save(ctx: Context) {
        val arr = JSONArray()
        for (s in list) {
            arr.put(JSONObject().put("url", s.url).put("name", s.name).put("fmt", s.fmt).put("vq", s.vq).put("aq", s.aq)
                .put("seen", JSONArray(s.seen)).put("last", s.last).put("note", s.note).put("init", s.init)
                .put("recent", s.recent))
        }
        prefs(ctx).edit().putString("list", arr.toString()).apply()
    }

    /** 背景檢查："wifi"（預設）、"any"（任何網路）、"off" */
    fun mode(ctx: Context): String = prefs(ctx).getString("background", "wifi") ?: "wifi"

    fun setMode(ctx: Context, value: String) {
        prefs(ctx).edit().putString("background", value).apply()
        schedule(ctx)
    }

    /** 依設定排定（或取消）每 6 小時一次的背景檢查；實際時間由系統決定 */
    fun schedule(context: Context) {
        val ctx = context.applicationContext
        load(ctx)
        val wm = WorkManager.getInstance(ctx)
        val mode = mode(ctx)
        if (mode == "off" || list.isEmpty()) {
            wm.cancelUniqueWork("subscriptions")
            return
        }
        val net = if (mode == "any") NetworkType.CONNECTED else NetworkType.UNMETERED
        val work = PeriodicWorkRequestBuilder<SubWorker>(6, TimeUnit.HOURS)
            .setInitialDelay(1, TimeUnit.HOURS)
            .setConstraints(Constraints.Builder().setRequiredNetworkType(net).build())
            .build()
        wm.enqueueUniquePeriodicWork("subscriptions", ExistingPeriodicWorkPolicy.UPDATE, work)
    }

    /** 背景排程呼叫（主執行緒）；全部檢查完呼叫 done */
    fun backgroundCheck(ctx: Context, done: () -> Unit) {
        load(ctx)
        val urls = list.map { it.url }
        if (urls.isEmpty()) {
            done()
            return
        }
        var left = urls.size
        for (u in urls) check(ctx, u, background = true) { if (--left == 0) done() }
    }

    fun add(ctx: Context, url: String, recent: Int): Boolean {
        load(ctx)
        if (list.any { it.url == url }) return false
        val sp = Actions.prefs(ctx)
        val s = Sub(url, "", sp.getString("fmt", "mp4") ?: "mp4", sp.getString("vq", "1080") ?: "1080",
            sp.getString("aq", "192") ?: "192", recent = recent)
        list.add(s)
        save(ctx)
        schedule(ctx)
        check(ctx, s.url)
        return true
    }

    fun remove(ctx: Context, url: String) {
        list.removeAll { it.url == url }
        save(ctx)
        schedule(ctx)
    }

    fun checkDue(ctx: Context) {
        load(ctx)
        val now = System.currentTimeMillis()
        // 背景發現新影片但沒辦法自己開始下載時，打開 App 就全部再檢查一次
        val pending = prefs(ctx).getBoolean("pending", false)
        if (pending) prefs(ctx).edit().putBoolean("pending", false).apply()
        for (s in list.toList()) if (pending || now - s.last >= EVERY) check(ctx, s.url)
    }

    fun checkAll(ctx: Context) {
        for (s in list.toList()) check(ctx, s.url)
    }

    private fun set(ctx: Context, url: String, f: (Sub) -> Sub) {
        val i = list.indexOfFirst { it.url == url }
        if (i >= 0) {
            list[i] = f(list[i])
            save(ctx)
        }
    }

    /** 要在主執行緒呼叫 */
    fun check(context: Context, url: String, background: Boolean = false, done: () -> Unit = {}) {
        val ctx = context.applicationContext
        if (!busy.add(url)) {
            done()
            return
        }
        set(ctx, url) { it.copy(note = "檢查中…") }
        thread {
            var name = ""
            var error = ""
            val items = ArrayList<Triple<String, String, String>>()
            try {
                var waited = 0
                while (!Engine.ready.value) {
                    if (Engine.message.value.contains("失敗") || waited++ > 600) throw IllegalStateException("下載引擎還沒準備好")
                    Thread.sleep(500)
                }
                Engine.run(ctx, listOf("channel", url)) { ev ->
                    when (ev.optString("ev")) {
                        "channel" -> {
                            name = ev.optString("name")
                            val arr = ev.optJSONArray("items")
                            if (arr != null) for (i in 0 until arr.length()) {
                                val o = arr.getJSONObject(i)
                                items.add(Triple(o.optString("id"), o.optString("url"), o.optString("title")))
                            }
                        }
                        "error" -> error = ev.optString("short")
                    }
                }
            } catch (e: Throwable) {
                error = e.message ?: e.toString()
            }
            main.post {
                busy.remove(url)
                apply(ctx, url, name, items, error, background)
                done()
            }
        }
    }

    private fun apply(ctx: Context, url: String, name: String, items: List<Triple<String, String, String>>, error: String,
                      background: Boolean) {
        val s = list.firstOrNull { it.url == url } ?: return
        val now = System.currentTimeMillis()
        if (items.isEmpty()) {
            set(ctx, url) { it.copy(last = now, note = "失敗：" + error.ifEmpty { "讀不到影片清單" }) }
            return
        }
        val seen = s.seen.toHashSet()
        var fresh = items.filter { it.first !in seen }
        if (s.init) {
            fresh = items.take(s.recent)
            seen.addAll(items.drop(s.recent).map { it.first })
        }
        val jobs = fresh.reversed().mapNotNull { (_, link, title) -> Jobs.add(link, s.fmt, s.vq, s.aq, title) }  // 舊的先下載
        var started = true
        if (jobs.isNotEmpty()) {
            try {
                DownloadService.kick(ctx)
            } catch (_: Throwable) {        // Android 不准 App 在背景開始下載（沒有關掉省電限制時）
                started = false
            }
        }
        val label = s.name.ifEmpty { name }.ifEmpty { url }
        if (!started) {
            // 不記成看過：打開 App 時會重新檢查並下載
            for (j in jobs) Jobs.remove(j.id)
            prefs(ctx).edit().putBoolean("pending", true).apply()
            set(ctx, url) { it.copy(name = it.name.ifEmpty { name }, note = "新影片 ${fresh.size} 部") }
            Notify.subscription(ctx, url.hashCode(), label, tr("新影片 ${fresh.size} 部") + "　" + tr("點一下開始下載"))
            return
        }
        val all = (items.map { it.first } + seen).distinct().take(500)
        set(ctx, url) {
            it.copy(name = it.name.ifEmpty { name }, seen = all, last = now, init = false,
                note = if (fresh.isEmpty()) "沒有新影片" else "新影片 ${fresh.size} 部")
        }
        if (jobs.isNotEmpty()) {
            if (background) Notify.subscription(ctx, url.hashCode(), label, tr("新影片 ${jobs.size} 部") + "　" + tr("開始下載"))
            else Actions.toast(ctx, "$label：${tr("新影片 ${jobs.size} 部")}")
        }
    }
}

/** 系統排程叫起來的背景檢查（App 沒開著也會執行） */
class SubWorker(context: Context, params: WorkerParameters) : Worker(context, params) {
    override fun doWork(): Result {
        val latch = CountDownLatch(1)
        Handler(Looper.getMainLooper()).post { Subs.backgroundCheck(applicationContext) { latch.countDown() } }
        latch.await(9, TimeUnit.MINUTES)
        return Result.success()
    }
}

@Composable
fun SubscriptionDialog(ctx: Context, onClose: () -> Unit) {
    var background by remember { mutableStateOf(Subs.mode(ctx)) }
    var url by remember { mutableStateOf("") }
    var recent by remember { mutableStateOf(0) }
    remember { Subs.load(ctx) }
    val time = remember { SimpleDateFormat("MM/dd HH:mm", Locale.US) }

    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("訂閱頻道") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text("打開 App 和背景定時（約每 6 小時）會檢查有沒有新影片，有的話自動下載並通知。剛訂閱時只記下現有的影片。下載格式用訂閱當時主畫面選的格式。",
                    style = MaterialTheme.typography.bodySmall)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("背景檢查", style = MaterialTheme.typography.labelMedium)
                    for ((k, label) in listOf("wifi" to "僅 Wi-Fi", "any" to "任何網路", "off" to "不檢查")) {
                        FilterChip(selected = background == k, onClick = { background = k; Subs.setMode(ctx, k) },
                            label = { Text(label) })
                    }
                }
                Text("要在背景自動下載，請把本 App 的省電策略設成「無限制」並允許自啟動；否則只會通知，點通知後才下載。",
                    style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(value = url, onValueChange = { url = it }, singleLine = true,
                    label = { Text("頻道或播放清單網址") }, modifier = Modifier.fillMaxWidth())
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("也下載最近", style = MaterialTheme.typography.labelMedium)
                    for ((n, label) in listOf(0 to "不下載", 1 to "1 部", 3 to "3 部")) {
                        FilterChip(selected = recent == n, onClick = { recent = n }, label = { Text(label) })
                    }
                }
                TextButton(onClick = {
                    val u = Urls.extract(url).firstOrNull()
                    if (u == null) Actions.toast(ctx, "請貼上頻道或播放清單的網址")
                    else if (!Subs.add(ctx.applicationContext, u, recent)) Actions.toast(ctx, "已經訂閱過了")
                    else url = ""
                }) { Text("訂閱") }
                if (Subs.list.isEmpty()) Text("還沒有訂閱任何頻道。", style = MaterialTheme.typography.bodySmall)
                for (s in Subs.list) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(s.name.ifEmpty { s.url }, maxLines = 1, style = MaterialTheme.typography.titleSmall)
                            val last = if (s.last > 0) time.format(Date(s.last)) + "　" else ""
                            Text(last + tr(s.note), style = MaterialTheme.typography.bodySmall)
                        }
                        TextButton(onClick = { Subs.remove(ctx.applicationContext, s.url) }) { Text("移除") }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = onClose) { Text("關閉") } },
        dismissButton = { TextButton(onClick = { Subs.checkAll(ctx) }) { Text("立即檢查") } }
    )
}
