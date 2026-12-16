package tw.chi828.videotool

import android.content.Context
import com.yausername.ffmpeg.FFmpeg
import com.yausername.youtubedl_android.YoutubeDL
import kotlinx.coroutines.flow.MutableStateFlow
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

/** 下載引擎：手機版 Python（含 yt-dlp）＋ ffmpeg，執行 assets/py/engine.py */
object Engine {
    val ready = MutableStateFlow(false)
    val message = MutableStateFlow("第一次啟動，正在準備下載引擎…")
    private val exec = Executors.newSingleThreadExecutor()

    fun start(ctx: Context) {
        val app = ctx.applicationContext
        exec.execute {
            try {
                YoutubeDL.getInstance().init(app)
                FFmpeg.getInstance().init(app)
                copyPy(app)
                File(app.filesDir, "home").mkdirs()
                ready.value = true
                message.value = ""
                autoUpdate(app)
            } catch (e: Throwable) {
                message.value = "下載引擎準備失敗：${e.message ?: e}"
            }
        }
    }

    private fun copyPy(ctx: Context) {
        val dir = File(ctx.filesDir, "py")
        dir.mkdirs()
        for (name in ctx.assets.list("py") ?: emptyArray()) {
            ctx.assets.open("py/$name").use { input ->
                File(dir, name).outputStream().use { input.copyTo(it) }
            }
        }
    }

    private fun autoUpdate(ctx: Context) {
        val sp = ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)
        val last = sp.getLong("ytUpdate", 0)
        if (System.currentTimeMillis() - last < 24L * 3600 * 1000) return
        try {
            YoutubeDL.getInstance().updateYoutubeDL(ctx, YoutubeDL.UpdateChannel.STABLE)
            sp.edit().putLong("ytUpdate", System.currentTimeMillis()).apply()
        } catch (_: Throwable) {
        }
    }

    /** 手動更新 yt-dlp，回傳給使用者看的結果 */
    fun updateNow(ctx: Context): String {
        return try {
            val st = YoutubeDL.getInstance().updateYoutubeDL(ctx, YoutubeDL.UpdateChannel.STABLE)
            ctx.getSharedPreferences("settings", Context.MODE_PRIVATE).edit()
                .putLong("ytUpdate", System.currentTimeMillis()).apply()
            val v = YoutubeDL.getInstance().versionName(ctx) ?: ""
            val g = try { "；gallery-dl " + GalleryDl.install(ctx) } catch (e: Exception) { "；gallery-dl 安裝失敗：${e.message}" }
            (if (st == YoutubeDL.UpdateStatus.ALREADY_UP_TO_DATE) "下載引擎已經是最新版 $v" else "下載引擎已更新到 $v") + g
        } catch (e: Throwable) {
            "更新失敗：${e.message ?: e}"
        }
    }

    fun version(ctx: Context): String = try {
        YoutubeDL.getInstance().versionName(ctx) ?: "?"
    } catch (_: Throwable) {
        "?"
    }

    fun process(ctx: Context, args: List<String>, cancelFile: File? = null): Process {
        val nat = ctx.applicationInfo.nativeLibraryDir
        val base = File(ctx.noBackupFilesDir, "youtubedl-android")
        val py = File(base, "packages/python")
        val ff = File(base, "packages/ffmpeg")
        val cmd = listOf("$nat/libpython.so", File(ctx.filesDir, "py/engine.py").absolutePath) + args
        val pb = ProcessBuilder(cmd)
        pb.directory(ctx.cacheDir)
        pb.environment().apply {
            put("LD_LIBRARY_PATH", "${py.absolutePath}/usr/lib:${ff.absolutePath}/usr/lib")
            put("SSL_CERT_FILE", "${py.absolutePath}/usr/etc/tls/cert.pem")
            put("PYTHONHOME", "${py.absolutePath}/usr")
            put("HOME", File(ctx.filesDir, "home").absolutePath)
            put("TMPDIR", ctx.cacheDir.absolutePath)
            put("PATH", (System.getenv("PATH") ?: "/system/bin") + ":" + nat)
            put("PYTHONUNBUFFERED", "1")
            put("PYTHONIOENCODING", "utf-8")
            put("PYTHONUTF8", "1")
            put("YTDLP", File(base, "yt-dlp/yt-dlp").absolutePath)
            if (GalleryDl.installed(ctx)) put("PYTHONPATH", GalleryDl.dir(ctx).absolutePath)   // gallery-dl（有安裝才設定）
            put("FFMPEG", "$nat/libffmpeg.so")
            put("FFPROBE", "$nat/libffprobe.so")
            put("QJS", "$nat/libqjs.so")
            put("SHERPA", "$nat/libsherpa_vad_asr.so")      // 語音辨識程式（建置時放進 APK）
            put("WHISPER", "$nat/libwhisper_cli.so")         // whisper.cpp（Breeze、Whisper 模型）
            put("VT_HOME", File(ctx.filesDir, "home").absolutePath)
            put("APPDATA", File(ctx.filesDir, "home").absolutePath)     // 上傳帳號存在 home/VideoTool（和電腦版相同結構）
            put("VT_CANCEL", cancelFile?.absolutePath ?: "/nonexistent")
        }
        return pb.start()
    }

    /** 執行引擎，每一行 JSON 事件呼叫 onEvent；回傳 (結束代碼, stderr 最後一段) */
    fun run(ctx: Context, args: List<String>, cancelFile: File? = null, onStart: (Process) -> Unit = {},
            onEvent: (JSONObject) -> Unit): Pair<Int, String> {
        val p = process(ctx, args, cancelFile)
        onStart(p)
        val err = StringBuilder()
        val t = Thread {
            try {
                p.errorStream.bufferedReader().forEachLine {
                    synchronized(err) {
                        err.append(it).append('\n')
                        if (err.length > 8000) err.delete(0, err.length - 8000)
                    }
                }
            } catch (_: Throwable) {
            }
        }
        t.start()
        try {
            p.inputStream.bufferedReader().forEachLine { line ->
                val s = line.trim()
                if (s.startsWith("{")) {
                    try {
                        onEvent(JSONObject(s))
                    } catch (_: Throwable) {
                    }
                } else if (s.isNotEmpty()) {
                    onEvent(JSONObject().put("ev", "log").put("v", s))
                }
            }
        } catch (_: Throwable) {
        }
        val code = p.waitFor()
        t.join(2000)
        return code to synchronized(err) { err.toString().takeLast(2000) }
    }
}
