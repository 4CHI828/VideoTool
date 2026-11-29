package tw.chi828.videotool

import android.net.Uri

object Urls {
    private val URL_RE = Regex("https?://[^\\s\"'<>，。！？、「」【】（）]+")
    private val CHANNEL = Regex(
        "https?://(?:www\\.|m\\.)?youtube\\.com/(?:@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+)" +
            "(?:/(?:videos|shorts|streams|featured|playlists)?)?/?(?:[?#].*)?$", RegexOption.IGNORE_CASE
    )

    private val IG = Regex("https?://(?:www\\.|m\\.)?instagram\\.com/(?:[\\w.]+/)?(p|reels?|tv)/([\\w-]+)")

    /** 拿掉分享連結的追蹤參數 */
    fun clean(u: String): String {
        val m = IG.find(u) ?: return u
        val kind = if (m.groupValues[1].startsWith("reel")) "reel" else m.groupValues[1]
        return "https://www.instagram.com/$kind/${m.groupValues[2]}/"
    }

    fun extract(text: String): List<String> =
        URL_RE.findAll(text).map { clean(it.value.trimEnd('.', ',', ')', '!', '?')) }.distinct().toList()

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
