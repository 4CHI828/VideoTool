package tw.chi828.videotool

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.zip.ZipInputStream

/**
 * gallery-dl（yt-dlp 不支援的一般網站圖片、相簿備援）。
 * 從 PyPI 下載純 Python 的安裝檔（wheel）解開到 App 內，不需要改建置設定。
 * 「更新下載引擎」時一併安裝；沒安裝時下載引擎照常運作，只是不會用 gallery-dl。
 */
object GalleryDl {
    private val PACKAGES = listOf("gallery-dl", "requests", "urllib3", "idna", "certifi", "charset-normalizer")

    fun dir(ctx: Context): File = File(ctx.noBackupFilesDir, "gallery-dl-lib")

    fun installed(ctx: Context): Boolean = File(dir(ctx), "gallery_dl").isDirectory

    /** 安裝或更新；成功回傳 gallery-dl 版本，失敗丟出例外（呼叫端會顯示給使用者） */
    fun install(ctx: Context): String {
        val target = dir(ctx)
        val tmp = File(target.parentFile, "gallery-dl-lib.tmp")
        tmp.deleteRecursively()
        tmp.mkdirs()
        try {
            for (pkg in PACKAGES) {
                val whl = File(tmp, "$pkg.whl")
                download(wheelUrl(pkg), whl)
                unzip(whl, tmp)
                whl.delete()
            }
            if (!File(tmp, "gallery_dl").isDirectory) throw IOException("安裝不完整，請再試一次")
            target.deleteRecursively()
            if (!tmp.renameTo(target)) throw IOException("無法更新 gallery-dl 資料夾")
        } catch (e: Exception) {
            tmp.deleteRecursively()
            throw e
        }
        return version(ctx)
    }

    fun version(ctx: Context): String {
        val f = File(dir(ctx), "gallery_dl/version.py")
        return if (f.isFile) Regex("""__version__\s*=\s*"([^"]+)"""").find(f.readText())?.groupValues?.get(1) ?: "?" else "未安裝"
    }

    private fun wheelUrl(pkg: String): String {
        val json = JSONObject(get("https://pypi.org/pypi/$pkg/json"))
        val files = json.getJSONArray("urls")
        for (i in 0 until files.length()) {
            val f = files.getJSONObject(i)
            val name = f.getString("filename")
            if (f.getString("packagetype") == "bdist_wheel" && name.endsWith("-py3-none-any.whl")) return f.getString("url")
        }
        throw IOException("找不到 $pkg 的通用安裝檔")
    }

    private fun conn(u: String): HttpURLConnection =
        (URL(u).openConnection() as HttpURLConnection).apply {
            connectTimeout = 20000; readTimeout = 60000; setRequestProperty("User-Agent", "VideoTool-Android")
        }

    private fun get(u: String): String {
        val c = conn(u)
        if (c.responseCode != 200) throw IOException("連線失敗（${c.responseCode}）")
        return c.inputStream.bufferedReader().use { it.readText() }
    }

    private fun download(u: String, dest: File) {
        val c = conn(u)
        if (c.responseCode != 200) throw IOException("下載失敗（${c.responseCode}）")
        c.inputStream.use { inp -> dest.outputStream().use { inp.copyTo(it) } }
    }

    private fun unzip(zip: File, out: File) {
        ZipInputStream(zip.inputStream()).use { zin ->
            while (true) {
                val e = zin.nextEntry ?: break
                val f = File(out, e.name)
                if (!f.canonicalPath.startsWith(out.canonicalPath + File.separator)) continue   // 防止路徑跳脫
                if (e.isDirectory) f.mkdirs() else {
                    f.parentFile?.mkdirs()
                    f.outputStream().use { zin.copyTo(it) }
                }
            }
        }
    }
}
