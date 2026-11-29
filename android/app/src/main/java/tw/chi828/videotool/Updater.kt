package tw.chi828.videotool

import org.json.JSONObject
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
}
