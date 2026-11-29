package tw.chi828.videotool

import android.net.Uri

object Urls {
    private val URL_RE = Regex("https?://[^\\s\"'<>，。！？、「」【】（）]+")
    private val CHANNEL = Regex(
        "https?://(?:www\\.|m\\.)?youtube\\.com/(?:@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+)" +
            "(?:/(?:videos|shorts|streams|featured|playlists)?)?/?(?:[?#].*)?$", RegexOption.IGNORE_CASE
    )

    fun extract(text: String): List<String> =
        URL_RE.findAll(text).map { it.value.trimEnd('.', ',', ')', '!', '?') }.distinct().toList()

    private fun isYouTube(u: String) = Regex("youtube\\.com|youtu\\.be", RegexOption.IGNORE_CASE).containsMatchIn(u)

    fun isChannel(u: String) = CHANNEL.matches(u)

    /** 只抓頻道的「影片」分頁 */
    fun channelVideos(u: String): String =
        if (Regex("/(?:videos|shorts|streams|playlists)/?(?:[?#]|$)").containsMatchIn(u)) u
        else u.replaceFirst(Regex("/?(?:featured)?/?(?=[?#]|$)"), "/videos")

    private fun listOf(u: String): String? = try {
        Uri.parse(u).getQueryParameter("list")
    } catch (_: Throwable) {
        null
    }

    private fun videoOf(u: String): String? = try {
        Uri.parse(u).getQueryParameter("v")
    } catch (_: Throwable) {
        null
    }

    /** YouTube 影片網址帶有播放清單（不含「合輯」自動播放清單）→ 回傳影片 ID */
    fun videoInPlaylist(u: String): String? {
        if (!isYouTube(u)) return null
        val l = listOf(u) ?: return null
        if (l.startsWith("RD") || l.startsWith("UL")) return null
        return videoOf(u)
    }

    fun isPurePlaylist(u: String): Boolean =
        isYouTube(u) && u.contains("/playlist") && listOf(u) != null
}
