package tw.chi828.videotool

import android.content.Context
import java.io.File
import java.util.zip.ZipInputStream

/**
 * gallery-dl（yt-dlp 不支援的一般網站圖片、相簿，以及 IG 限時動態／精選／頭像）。
 * 打包 APK 時就放在 assets/gdl/gallery-dl.zip 裡；App 第一次開啟或更新後解開到 App 資料夾，
 * 不會在執行時從網路下載程式碼。要更新 gallery-dl 就是更新 App。
 */
object GalleryDl {
    private const val ASSET = "gdl/gallery-dl.zip"

    fun dir(ctx: Context): File = File(ctx.noBackupFilesDir, "gallery-dl-lib")

    fun installed(ctx: Context): Boolean = File(dir(ctx), "gallery_dl").isDirectory

    /** 啟動時呼叫（背景執行緒）：App 版本變了才重新解開 */
    fun ensure(ctx: Context) {
        val target = dir(ctx)
        val stamp = File(target, ".apk-version")
        val ver = try {
            val pi = ctx.packageManager.getPackageInfo(ctx.packageName, 0)
            "${pi.lastUpdateTime}"
        } catch (_: Exception) {
            "0"
        }
        if (installed(ctx) && stamp.isFile && stamp.readText() == ver) return
        val tmp = File(target.parentFile, "gallery-dl-lib.tmp")
        tmp.deleteRecursively()
        tmp.mkdirs()
        try {
            ctx.assets.open(ASSET).use { input ->
                ZipInputStream(input).use { zin ->
                    while (true) {
                        val e = zin.nextEntry ?: break
                        val f = File(tmp, e.name)
                        if (!f.canonicalPath.startsWith(tmp.canonicalPath + File.separator)) continue   // 防止路徑跳脫
                        if (e.isDirectory) f.mkdirs() else {
                            f.parentFile?.mkdirs()
                            f.outputStream().use { zin.copyTo(it) }
                        }
                    }
                }
            }
            if (!File(tmp, "gallery_dl").isDirectory) return
            File(tmp, ".apk-version").writeText(ver)
            target.deleteRecursively()
            tmp.renameTo(target)
        } catch (_: Exception) {
            // APK 裡沒有 gallery-dl（例如自己在電腦上建置）：其他功能照常，只是不會用 gallery-dl
        } finally {
            tmp.deleteRecursively()
        }
    }

    fun version(ctx: Context): String {
        val f = File(dir(ctx), "gallery_dl/version.py")
        return if (f.isFile) Regex("""__version__\s*=\s*"([^"]+)"""").find(f.readText())?.groupValues?.get(1) ?: "?" else "未安裝"
    }
}
