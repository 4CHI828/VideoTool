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
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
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
    @Volatile private var offlineWaiting = false
    private val recheck = Runnable { pump() }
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
        val n = Notify.progress(this, tr("奇奇828 影片工具"), tr("準備下載…"), -1)
        if (Build.VERSION.SDK_INT >= 29) {
            startForeground(Notify.ID_PROGRESS, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(Notify.ID_PROGRESS, n)
        }
        pump()
        return START_NOT_STICKY
    }

    private fun online(): Boolean = try {
        val cm = getSystemService(android.net.ConnectivityManager::class.java)
        val c = cm.getNetworkCapabilities(cm.activeNetwork)
        c != null && c.hasCapability(android.net.NetworkCapabilities.NET_CAPABILITY_INTERNET)
    } catch (e: Exception) { true }          // 查不到就當作有網路，照常下載

    @Synchronized
    private fun pump() {
        if (!Engine.ready.value) {
            main.postDelayed({ pump() }, 1000)
            updateNotification(true)
            return
        }
        offlineWaiting = false
        for (j in Jobs.list.value.filter { it.state == JobState.WAIT && !Jobs.paused.value }) {
            if (running.size >= MAX_ALL) break
            val site = if (j.tool.isNotEmpty()) "tool" else siteOf(j.url)
            if (j.tool.isEmpty() && !online()) {              // 沒網路：先留在佇列，連上網路後自動開始
                if (j.status != "等待網路連線…") Jobs.update(j.id) { it.copy(status = "等待網路連線…") }
                offlineWaiting = true
                continue
            }
            // 影片工具很吃 CPU 和記憶體（語音辨識尤其是），一次只做一個
            if (running.values.count { it == site } >= if (site == "tool") 1 else MAX_SITE) continue
            running[j.id] = site
            Jobs.update(j.id) {
                it.copy(state = JobState.RUN, status = "準備中…", pct = 0f, startedAt = System.currentTimeMillis())
            }
            pool.execute {
                try {
                    runJob(j.id)
                } finally {
                    running.remove(j.id)
                    main.post { pump() }
                }
            }
        }
        main.removeCallbacks(recheck)
        if (offlineWaiting) main.postDelayed(recheck, 5000)     // 每 5 秒看一次網路回來沒
        if (running.isEmpty() && !offlineWaiting && (Jobs.paused.value || Jobs.list.value.none { it.state == JobState.WAIT })) {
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
        val title = if (run.size == 1) run[0].title else tr("處理中 ${run.size} 個" + if (wait > 0) "，等待 $wait 個" else "")
        val text = if (run.size == 1) "${tr(run[0].status)}  ${run[0].speed}  ${tr("已用 " + clock(now - run[0].startedAt))}"
            else run.joinToString("、") { it.title.take(12) }
        val pct = if (run.isEmpty()) -1 else (run.map { it.pct }.average() * 100).toInt()
        try {
            getSystemService(NotificationManager::class.java)
                .notify(Notify.ID_PROGRESS, Notify.progress(this, title, text, pct))
        } catch (_: SecurityException) {
        }
    }

    private class Outcome(
        val done: Boolean, val cancelled: Boolean, val short: String, val detail: String,
        val raw: String, val code: Int, val stderr: String,
    )

    private val browserSites = setOf("instagram", "facebook", "threads", "x", "douyin", "xhs", "tiktok")

    private fun runEngine(id: Int, spec: JSONObject, dir: File, cancel: File): Outcome {
        val out = File(dir, "out")
        out.deleteRecursively()
        out.mkdirs()
        spec.put("out", out.absolutePath)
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
                    "link" -> {
                        // 上傳完成的網址：清單上的「開啟」「分享」用這個網址
                        val url = ev.optString("url")
                        val saved = SavedFile(url, "${ev.optString("dest")}：$url", "text/uri-list")
                        Jobs.update(id) { it.copy(files = it.files + saved) }
                    }
                    "open_url" -> {
                        // Google 登入：用手機的瀏覽器打開登入頁
                        val url = ev.optString("url")
                        main.post {
                            try {
                                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                            } catch (e: Throwable) {
                                Jobs.update(id) { it.copy(logs = it.logs + "✘ 打不開瀏覽器：${e.message}") }
                            }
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
        return Outcome(done, cancelled || cancel.exists(), errShort, errDetail, errRaw, code, stderr)
    }

    private fun runJob(id: Int) {
        val job = Jobs.get(id) ?: return
        val dir = File(cacheDir, "jobs/$id")
        dir.deleteRecursively()
        dir.mkdirs()
        val cancel = cancelFile(this, id)
        cancel.delete()
        val spec = JSONObject()
            .put("url", job.url).put("fmt", job.fmt).put("vq", job.vq).put("aq", job.aq)
        if (job.tool.isEmpty()) try {                  // 預覽挑選時勾選的項目
            JSONObject(job.opts).optJSONArray("pick")?.let { spec.put("pick", it) }
        } catch (_: Exception) {
        }
        if (job.tool.isNotEmpty()) {
            // 引擎只能讀一般檔案：先把選到的檔案複製到暫存區（做完會一起刪掉）
            Jobs.update(id) { it.copy(status = "讀取檔案…") }
            val copies = JSONArray()
            val extras = JSONObject()
            try {
                val inDir = File(dir, "in").apply { mkdirs() }
                fun copy(uri: String, name: String, base: String): String {
                    val f = File(inDir, "$base.${name.substringAfterLast('.', "mp4")}")
                    contentResolver.openInputStream(Uri.parse(uri))?.use { input ->
                        f.outputStream().use { input.copyTo(it, 1 shl 20) }
                    } ?: throw IOException("打不開檔案")
                    return f.absolutePath
                }
                job.inputs.forEachIndexed { i, s -> copies.put(copy(s, job.names.getOrElse(i) { "" }, "$i")) }
                // 背景、片頭片尾、浮水印圖片等附加檔案
                val opts = JSONObject(job.opts)
                val files = opts.optJSONObject("extra") ?: JSONObject()
                for (k in files.keys()) {
                    val name = opts.optJSONObject("extraNames")?.optString(k) ?: ""
                    extras.put(k, copy(files.getString(k), name, "x_$k"))
                }
            } catch (e: Exception) {
                failCount.incrementAndGet()
                Jobs.update(id) {
                    it.copy(state = JobState.FAIL, status = "✘ 讀不到檔案", short = "讀不到檔案",
                        detail = "請重新選一次檔案；也確認手機剩餘空間夠大。", raw = e.message ?: e.toString())
                }
                dir.deleteRecursively()
                return
            }
            spec.put("tool", job.tool).put("inputs", copies).put("names", JSONArray(job.names))
                .put("opts", JSONObject(job.opts)).put("extra", extras)
        }
        // 限時動態一定要登入：還沒登入就先告訴你，不用等下載失敗、再跑一輪內建瀏覽器
        if (job.tool.isEmpty()) {
            val need = Cookies.sites.firstOrNull { it.name == "Instagram" }
            if (need != null && Regex("instagram\\.com/stories/", RegexOption.IGNORE_CASE).containsMatchIn(job.url)
                && !Cookies.fileHas(this, need)) {
                failCount.incrementAndGet()
                Jobs.update(id) {
                    it.copy(state = JobState.FAIL, status = "✘ 需要登入 Instagram", short = "需要登入",
                        detail = "Instagram 的限時動態一定要登入才能下載。請到選單「登入網站」登入 Instagram；" +
                            "登入視窗打不開的話，用「貼上電腦的 cookies」。完成後按這則的「重試」。")
                }
                dir.deleteRecursively()
                return
            }
        }
        // 抖音分享頁已經沒有影片資料：直接走網頁介面，不用先跑一輪會失敗的舊流程
        var direct: Outcome? = null
        val douyinFirst = job.tool.isEmpty() && siteOf(job.url) == "douyin"
        if (douyinFirst) {
            Jobs.update(id) { it.copy(status = "讀取抖音…") }
            val why = StringBuilder()
            val g = try {
                BrowserGrab.grabDouyin(this, job.url, why)
            } catch (e: Throwable) {
                why.append("抖音網頁介面出錯：${e.message}。")
                null
            }
            if (g != null) {
                Jobs.update(id) { it.copy(logs = it.logs + g.diag) }
                val r2 = runEngine(id, JSONObject(spec.toString()).put("browser", g.json), dir, cancel)
                if (r2.done || r2.cancelled) direct = r2
                else Jobs.update(id) { it.copy(logs = it.logs + "✘ ${r2.short}　${r2.raw.take(200)}，改用一般方式再試") }
            } else {
                Jobs.update(id) { it.copy(logs = it.logs + "$why 改用一般方式再試") }
            }
        }
        var r = direct ?: if (cancel.exists()) Outcome(false, true, "", "", "", 0, "") else runEngine(id, spec, dir, cancel)
        // 網路中斷：自動重試最多 3 次（同一個暫存資料夾，已下載的部分會續傳）
        var tries = 0
        while (direct == null && !r.done && !r.cancelled && r.short == "網路問題" && tries < 3 && !cancel.exists()) {
            tries++
            Jobs.update(id) { it.copy(status = "網路中斷，${tries * 5} 秒後第 $tries 次重試…", speed = "",
                logs = it.logs + "（網路中斷，第 $tries 次重試）") }
            try { Thread.sleep(tries * 5000L) } catch (_: InterruptedException) {}
            if (cancel.exists()) break
            r = runEngine(id, spec, dir, cancel)
        }
        if (!r.done && !r.cancelled && siteOf(job.url) in browserSites && (Jobs.get(id)?.files?.isEmpty() != false)) {
            // 一般方式失敗 → 用內建瀏覽器打開頁面找影片（不用登入也看得到的內容）
            Jobs.update(id) {
                it.copy(status = "改用內建瀏覽器讀取…", pct = 0f, speed = "",
                    logs = it.logs + "（${r.short.ifEmpty { "一般方式失敗" }}，改用內建瀏覽器再試）")
            }
            val g = try {
                BrowserGrab.grab(this, job.url, skipDouyin = douyinFirst)      // 抖音介面剛試過就不重複
            } catch (e: Throwable) {
                null
            }
            if (g != null) Jobs.update(id) { it.copy(logs = it.logs + "內建瀏覽器：${g.diag}") }
            if (cancel.exists()) {
                r = Outcome(false, true, "", "", "", 0, "")
            } else if (g != null && g.hasMedia) {
                val r2 = runEngine(id, JSONObject(spec.toString()).put("browser", g.json), dir, cancel)
                if (r2.done || r2.cancelled) r = r2
                else Jobs.update(id) { it.copy(logs = it.logs + "✘ 內建瀏覽器：${r2.short}　${r2.raw.take(200)}") }
            } else {
                Jobs.update(id) {
                    it.copy(logs = it.logs + if (g?.login == true) "✘ 內建瀏覽器：網站要求登入" else "✘ 內建瀏覽器也找不到影片")
                }
            }
        }
        dir.deleteRecursively()
        cancel.delete()
        if (job.tool.isEmpty() && !r.cancelled) {
            // 下載紀錄（App 關掉也會保留）
            val now = Jobs.get(id) ?: job
            History.add(this, HistEntry(System.currentTimeMillis(), now.title, job.url, job.fmt, r.done,
                if (r.done) "" else r.short.ifEmpty { "引擎異常結束" }, now.files))
            if (r.done) AutoUpload.onDownloaded(this, now.files)      // 設定了「下載完成後自動上傳」就加入上傳
        }
        when {
            r.cancelled -> Jobs.update(id) { it.copy(state = JobState.CANCEL, status = "已取消", speed = "") }
            r.done -> {
                okCount.incrementAndGet()
                Jobs.update(id) {
                    val used = "（用時 ${clock(System.currentTimeMillis() - it.startedAt)}）"
                    it.copy(state = JobState.DONE, pct = 1f, speed = "",
                        status = when {
                            it.tool == "upload" -> "✔ 上傳完成$used"
                            it.tool == "glogin" -> "✔ 登入完成"
                            it.files.isEmpty() -> "完成（沒有新檔案）$used"
                            else -> "✔ 完成 ${it.files.size} 個檔案$used"
                        })
                }
            }
            r.short.isNotEmpty() -> {
                failCount.incrementAndGet()
                Jobs.update(id) {
                    it.copy(state = JobState.FAIL, status = "✘ ${r.short}", speed = "", short = r.short,
                        detail = r.detail, raw = r.raw)
                }
            }
            else -> {
                failCount.incrementAndGet()
                Jobs.update(id) {
                    it.copy(state = JobState.FAIL, status = "✘ 引擎異常結束", speed = "", short = "引擎異常結束",
                        detail = "下載引擎意外停止（代碼 ${r.code}）。請把下面的訊息貼給開發者。", raw = r.stderr)
                }
            }
        }
        if (job.tool == "upload") {                 // 自動上傳：成功記下時間（之後可刪原檔）、失敗自動重試
            if (r.done) AutoUpload.onUploaded(this, job) else if (!r.cancelled) AutoUpload.onFailed(this, job, r.short)
        }
    }
}
