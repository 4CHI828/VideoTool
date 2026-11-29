package tw.chi828.videotool

import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import androidx.core.content.ContextCompat
import org.json.JSONObject
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicInteger

/** 在背景下載（通知列顯示進度），同時最多 3 個、同一個網站最多 2 個 */
class DownloadService : Service() {
    companion object {
        private val procs = ConcurrentHashMap<Int, Process>()
        private const val MAX_ALL = 3
        private const val MAX_SITE = 2

        fun kick(ctx: Context) {
            ContextCompat.startForegroundService(ctx, Intent(ctx, DownloadService::class.java))
        }

        fun cancelFile(ctx: Context, id: Int) = File(ctx.cacheDir, "jobs/$id.cancel")

        fun cancel(ctx: Context, id: Int) {
            val j = Jobs.get(id) ?: return
            if (j.state == JobState.WAIT) {
                Jobs.update(id) { it.copy(state = JobState.CANCEL, status = "已取消") }
                return
            }
            if (j.state != JobState.RUN) return
            val f = cancelFile(ctx, id)
            f.parentFile?.mkdirs()
            f.writeText("1")
            Jobs.update(id) { it.copy(status = "取消中…") }
            Handler(Looper.getMainLooper()).postDelayed({ procs[id]?.destroy() }, 5000)
        }

        fun siteOf(url: String): String {
            val h = (Uri.parse(url).host ?: "").lowercase().removePrefix("www.").removePrefix("m.")
            return when {
                h.contains("youtu") -> "youtube"
                h.contains("douyin") -> "douyin"
                h.contains("xiaohongshu") || h.contains("xhslink") || h.contains("rednote") -> "xhs"
                h.contains("bilibili") || h.contains("b23.tv") -> "bilibili"
                h.contains("threads") -> "threads"
                h.contains("instagram") -> "instagram"
                h.contains("facebook") || h.contains("fb.watch") -> "facebook"
                h.contains("tiktok") -> "tiktok"
                h == "x.com" || h.contains("twitter") -> "x"
                else -> h
            }
        }
    }

    private val pool = Executors.newCachedThreadPool()
    private val running = ConcurrentHashMap<Int, String>()
    private val main = Handler(Looper.getMainLooper())
    private var lastNotify = 0L
    private val okCount = AtomicInteger(0)
    private val failCount = AtomicInteger(0)
    private var wake: PowerManager.WakeLock? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        wake = (getSystemService(Context.POWER_SERVICE) as PowerManager)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "VideoTool:download").apply {
                setReferenceCounted(false)
                acquire(6 * 3600 * 1000L)
            }
    }

    override fun onDestroy() {
        wake?.release()
        super.onDestroy()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val n = Notify.progress(this, "奇奇828 影片工具", "準備下載…", -1)
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(Notify.ID_PROGRESS, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(Notify.ID_PROGRESS, n)
        }
        pump()
        return START_NOT_STICKY
    }

    @Synchronized
    private fun pump() {
        if (!Engine.ready.value) {
            main.postDelayed({ pump() }, 1000)
            updateNotification(true)
            return
        }
        for (j in Jobs.list.value.filter { it.state == JobState.WAIT }) {
            if (running.size >= MAX_ALL) break
            val site = siteOf(j.url)
            if (running.values.count { it == site } >= MAX_SITE) continue
            running[j.id] = site
            Jobs.update(j.id) { it.copy(state = JobState.RUN, status = "準備中…", pct = 0f) }
            pool.execute {
                try {
                    runJob(j.id)
                } finally {
                    running.remove(j.id)
                    main.post { pump() }
                }
            }
        }
        if (running.isEmpty() && Jobs.list.value.none { it.state == JobState.WAIT }) {
            stopForeground(STOP_FOREGROUND_REMOVE)
            Notify.done(this, okCount.getAndSet(0), failCount.getAndSet(0))
            stopSelf()
        } else {
            updateNotification(true)
        }
    }

    private fun updateNotification(force: Boolean = false) {
        val now = System.currentTimeMillis()
        if (!force && now - lastNotify < 1000) return
        lastNotify = now
        val run = Jobs.list.value.filter { it.state == JobState.RUN }
        val wait = Jobs.list.value.count { it.state == JobState.WAIT }
        val title = if (run.size == 1) run[0].title else "下載中 ${run.size} 個" + if (wait > 0) "，等待 $wait 個" else ""
        val text = if (run.size == 1) "${run[0].status}  ${run[0].speed}" else run.joinToString("、") { it.title.take(12) }
        val pct = if (run.isEmpty()) -1 else (run.map { it.pct }.average() * 100).toInt()
        try {
            getSystemService(NotificationManager::class.java)
                .notify(Notify.ID_PROGRESS, Notify.progress(this, title, text, pct))
        } catch (_: SecurityException) {
        }
    }

    private fun runJob(id: Int) {
        val job = Jobs.get(id) ?: return
        val dir = File(cacheDir, "jobs/$id")
        dir.deleteRecursively()
        val out = File(dir, "out")
        out.mkdirs()
        val cancel = cancelFile(this, id)
        cancel.delete()
        val spec = JSONObject()
            .put("url", job.url).put("fmt", job.fmt).put("vq", job.vq).put("aq", job.aq)
            .put("out", out.absolutePath)
        val specFile = File(dir, "job.json")
        specFile.writeText(spec.toString())
        var done = false
        var cancelled = false
        var errShort = ""
        var errDetail = ""
        var errRaw = ""
        val (code, stderr) = try {
            Engine.run(this, listOf("download", specFile.absolutePath), cancel, onStart = { procs[id] = it }) { ev ->
                when (ev.optString("ev")) {
                    "title" -> Jobs.update(id) { it.copy(title = ev.optString("v").ifBlank { it.title }) }
                    "status" -> Jobs.update(id) { it.copy(status = ev.optString("v")) }
                    "progress" -> {
                        Jobs.update(id) {
                            it.copy(pct = ev.optDouble("pct", 0.0).toFloat().coerceIn(0f, 1f), speed = ev.optString("speed"))
                        }
                        updateNotification()
                    }
                    "log" -> Jobs.update(id) { it.copy(logs = (it.logs + ev.optString("v")).takeLast(200)) }
                    "file" -> {
                        val f = File(ev.optString("path"))
                        try {
                            val saved = Saver.save(this, f)
                            Jobs.update(id) { it.copy(files = it.files + saved, logs = it.logs + "✔ 已存到 ${saved.name}") }
                        } catch (e: Throwable) {
                            Jobs.update(id) { it.copy(logs = it.logs + "✘ 存檔失敗：${e.message}") }
                        }
                    }
                    "done" -> done = true
                    "cancelled" -> cancelled = true
                    "error" -> {
                        errShort = ev.optString("short")
                        errDetail = ev.optString("detail")
                        errRaw = ev.optString("raw")
                    }
                }
            }
        } catch (e: Throwable) {
            -1 to (e.message ?: e.toString())
        }
        procs.remove(id)
        dir.deleteRecursively()
        val wasCancel = cancelled || cancel.exists()
        cancel.delete()
        when {
            wasCancel -> Jobs.update(id) { it.copy(state = JobState.CANCEL, status = "已取消", speed = "") }
            done -> {
                okCount.incrementAndGet()
                Jobs.update(id) {
                    it.copy(state = JobState.DONE, pct = 1f, speed = "",
                        status = if (it.files.isEmpty()) "完成（沒有新檔案）" else "✔ 完成 ${it.files.size} 個檔案")
                }
            }
            errShort.isNotEmpty() -> {
                failCount.incrementAndGet()
                Jobs.update(id) {
                    it.copy(state = JobState.FAIL, status = "✘ $errShort", speed = "", short = errShort,
                        detail = errDetail, raw = errRaw)
                }
            }
            else -> {
                failCount.incrementAndGet()
                Jobs.update(id) {
                    it.copy(state = JobState.FAIL, status = "✘ 引擎異常結束", speed = "", short = "引擎異常結束",
                        detail = "下載引擎意外停止（代碼 $code）。請把下面的訊息貼給開發者。", raw = stderr)
                }
            }
        }
    }
}
