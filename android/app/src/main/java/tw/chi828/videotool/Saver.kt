package tw.chi828.videotool

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Environment
import android.provider.MediaStore
import java.io.File
import java.io.IOException

/** 把下載好的檔案存到手機：影片→影片/VideoTool、音樂→音樂/VideoTool、照片→圖片/VideoTool */
object Saver {
    fun mimeOf(name: String): String = when (name.substringAfterLast('.', "").lowercase()) {
        "mp4", "m4v" -> "video/mp4"
        "webm" -> "video/webm"
        "mkv" -> "video/x-matroska"
        "mov" -> "video/quicktime"
        "mp3" -> "audio/mpeg"
        "m4a" -> "audio/mp4"
        "opus", "ogg" -> "audio/ogg"
        "jpg", "jpeg" -> "image/jpeg"
        "png" -> "image/png"
        "webp" -> "image/webp"
        "heic" -> "image/heic"
        "gif" -> "image/gif"
        "srt" -> "application/x-subrip"
        "vtt" -> "text/vtt"
        "txt" -> "text/plain"
        else -> "application/octet-stream"
    }

    fun save(ctx: Context, f: File): SavedFile {
        val mime = mimeOf(f.name)
        val (coll: Uri, dir: String) = when {
            mime.startsWith("video/") ->
                MediaStore.Video.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY) to Environment.DIRECTORY_MOVIES
            mime.startsWith("audio/") ->
                MediaStore.Audio.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY) to Environment.DIRECTORY_MUSIC
            mime.startsWith("image/") ->
                MediaStore.Images.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY) to Environment.DIRECTORY_PICTURES
            else -> MediaStore.Downloads.EXTERNAL_CONTENT_URI to Environment.DIRECTORY_DOWNLOADS
        }
        val cr = ctx.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, f.name)
            put(MediaStore.MediaColumns.MIME_TYPE, mime)
            put(MediaStore.MediaColumns.RELATIVE_PATH, "$dir/VideoTool")
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val uri = cr.insert(coll, values) ?: throw IOException("無法在手機建立檔案")
        try {
            cr.openOutputStream(uri)?.use { out ->
                f.inputStream().use { it.copyTo(out, 1 shl 20) }
            } ?: throw IOException("無法寫入檔案")
            values.clear()
            values.put(MediaStore.MediaColumns.IS_PENDING, 0)
            cr.update(uri, values, null, null)
        } catch (e: Throwable) {
            cr.delete(uri, null, null)
            throw e
        }
        f.delete()
        val where = when {
            mime.startsWith("video/") -> "影片"
            mime.startsWith("audio/") -> "音樂"
            mime.startsWith("image/") -> "圖片"
            else -> "下載"
        }
        return SavedFile(uri.toString(), "$where/VideoTool/${f.name}", mime)
    }
}
