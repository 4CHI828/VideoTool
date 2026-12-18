package tw.chi828.videotool

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import androidx.compose.runtime.mutableStateListOf
import kotlin.concurrent.thread

sealed class Ask {
    data class Playlist(val url: String, val videoId: String) : Ask()
    data class Channel(val url: String) : Ask()
}

/** 介面和背景共用的動作：加入下載、展開播放清單 */
object Actions {
    val asks = mutableStateListOf<Ask>()
    private val main = Handler(Looper.getMainLooper())

    fun toast(ctx: Context, text: String) {
        main.post { Toast.makeText(ctx.applicationContext, tr(text), Toast.LENGTH_LONG).show() }
    }

    fun prefs(ctx: Context) = ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)

    fun addJob(ctx: Context, url: String, title: String? = null, pick: List<Int>? = null): Boolean {
        val sp = prefs(ctx)
        val opts = if (pick.isNullOrEmpty()) "{}" else org.json.JSONObject().put("pick", org.json.JSONArray(pick)).toString()
        val j = Jobs.add(url, sp.getString("fmt", "mp4") ?: "mp4", sp.getString("vq", "1080") ?: "1080",
            sp.getString("aq", "192") ?: "192", title, opts)
        return j != null
    }

    /** IG 限時動態／精選／頭像：輸入帳號名稱，用 gallery-dl 下載 */
    fun submitIg(ctx: Context, text: String, mode: String) {
        val urls = Urls.igMode(text, mode)
        if (urls.isEmpty()) {
            toast(ctx, "沒有找到 Instagram 帳號名稱")
            return
        }
        if (!GalleryDl.installed(ctx)) {
            toast(ctx, "這個功能需要 gallery-dl：請先在選單按「更新下載引擎」")
            return
        }
        var n = 0
        for (u in urls) if (addJob(ctx, u)) n++
        if (n > 0) DownloadService.kick(ctx)
        toast(ctx, "已加入 $n 個下載")
    }

    /** 文字裡的網址全部加入下載；播放清單、頻道先問 */
    fun submit(ctx: Context, text: String) {
        val urls = Urls.extract(text)
        if (urls.isEmpty()) {
            toast(ctx, "沒有找到網址")
            return
        }
        var added = 0
        var before: HistEntry? = null
        var beforeCount = 0
        for (u in urls) {
            val vid = Urls.videoInPlaylist(u)
            when {
                Urls.isChannel(u) -> asks.add(Ask.Channel(u))
                Urls.isPurePlaylist(u) -> expand(ctx, u)
                vid != null -> asks.add(Ask.Playlist(u, vid))
                addJob(ctx, u) -> {
                    added++
                    History.downloaded(ctx, u)?.let { before = it; beforeCount++ }
                }
            }
        }
        if (added > 0) {
            DownloadService.kick(ctx)
            val seen = before
            val note = when {
                seen == null -> ""
                added == 1 -> "（之前在 ${java.text.SimpleDateFormat("MM/dd", java.util.Locale.getDefault()).format(java.util.Date(seen.time))} 下載過）"
                else -> "（其中 $beforeCount 個之前下載過）"
            }
            toast(ctx, (if (added == 1) "已加入下載" else "已加入 $added 個下載") + note)
        }
    }

    fun expand(ctx: Context, url: String) {
        toast(ctx, "讀取播放清單…")
        val app = ctx.applicationContext
        thread {
            while (!Engine.ready.value) Thread.sleep(500)
            val items = ArrayList<Pair<String, String>>()
            var err = ""
            var title = ""
            Engine.run(app, listOf("expand", url)) { ev ->
                when (ev.optString("ev")) {
                    "playlist" -> {
                        title = ev.optString("title")
                        val arr = ev.optJSONArray("items")
                        if (arr != null) for (i in 0 until arr.length()) {
                            val o = arr.getJSONObject(i)
                            items.add(o.optString("url") to o.optString("title"))
                        }
                    }
                    "error" -> err = ev.optString("short") + "：" + ev.optString("detail")
                }
            }
            main.post {
                if (items.isEmpty()) {
                    toast(app, if (err.isNotEmpty()) "播放清單讀取失敗：$err" else "播放清單裡沒有影片")
                } else {
                    var n = 0
                    for ((u, t) in items) if (addJob(app, u, t)) n++
                    DownloadService.kick(app)
                    toast(app, "「${title.take(20)}」加入 $n 部影片")
                }
            }
        }
    }

    fun update(ctx: Context) {
        toast(ctx, "正在更新下載引擎…")
        thread { toast(ctx, Engine.updateNow(ctx.applicationContext)) }
    }
}
