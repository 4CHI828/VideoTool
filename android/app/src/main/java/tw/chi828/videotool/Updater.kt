package tw.chi828.videotool

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.core.content.FileProvider
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL

/** 檢查 GitHub 上有沒有新版手機 App */
object Updater {
    const val APK_URL = "https://github.com/4CHI828/VideoTool/releases/download/android/VideoTool.apk"
    private const val API = "https://api.github.com/repos/4CHI828/VideoTool/releases/tags/android"

    /** 有新版就回傳版本號（例如 1.0.5），沒有或失敗回傳 null */
    fun check(): Pair<Int, String>? = try {
        val c = URL(API).openConnection() as HttpURLConnection
        c.connectTimeout = 15000
        c.readTimeout = 15000
        c.setRequestProperty("Accept", "application/vnd.github+json")
        val js = JSONObject(c.inputStream.bufferedReader().use { it.readText() })
        val name = js.optString("name")
        val n = Regex("1\\.0\\.(\\d+)").find(name)?.groupValues?.get(1)?.toInt() ?: 0
        if (n > BuildConfig.VERSION_CODE) n to "1.0.$n" else null
    } catch (_: Throwable) {
        null
    }

    /** 在 App 裡下載新版 APK 到快取資料夾；onProgress 回傳 0~100，失敗回傳 null */
    fun download(ctx: Context, v: String, onProgress: (Int) -> Unit): File? = try {
        val dir = File(ctx.cacheDir, "update").apply { mkdirs(); listFiles()?.forEach { it.delete() } }
        val out = File(dir, "VideoTool.apk")
        val c = URL(APK_URL + "?v=" + v).openConnection() as HttpURLConnection
        c.connectTimeout = 20000
        c.readTimeout = 30000
        c.instanceFollowRedirects = true
        val total = c.contentLengthLong
        var got = 0L
        c.inputStream.use { ins ->
            out.outputStream().use { o ->
                val buf = ByteArray(64 * 1024)
                while (true) {
                    val n = ins.read(buf)
                    if (n < 0) break
                    o.write(buf, 0, n)
                    got += n
                    if (total > 0) onProgress((got * 100 / total).toInt())
                }
            }
        }
        if (out.length() < 1_000_000) null else out
    } catch (_: Throwable) {
        null
    }

    /** 叫系統安裝程式安裝（直接覆蓋）。第一次要先允許「安裝未知的應用程式」，回傳 false 代表已跳去設定頁 */
    fun install(ctx: Context, f: File): Boolean {
        if (!ctx.packageManager.canRequestPackageInstalls()) {
            ctx.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + ctx.packageName))
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            return false
        }
        val uri = FileProvider.getUriForFile(ctx, ctx.packageName + ".fileprovider", f)
        ctx.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK))
        return true
    }
}
