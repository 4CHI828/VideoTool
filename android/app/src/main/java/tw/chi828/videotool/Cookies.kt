package tw.chi828.videotool

import android.content.Context
import android.webkit.CookieManager
import java.io.File

data class Site(val name: String, val url: String, val domains: List<String>, val auth: List<String>)

/** 在 App 裡登入網站後，把登入狀態（cookies）存成下載引擎看得懂的 cookies.txt */
object Cookies {
    val sites = listOf(
        Site("YouTube", "https://accounts.google.com/ServiceLogin?service=youtube&continue=https%3A%2F%2Fm.youtube.com%2F",
            listOf("youtube.com"), listOf("SID", "__Secure-3PSID")),
        Site("Instagram", "https://www.instagram.com/accounts/login/", listOf("instagram.com"), listOf("sessionid")),
        Site("Facebook", "https://m.facebook.com/login/", listOf("facebook.com"), listOf("c_user")),
        Site("Threads", "https://www.threads.com/login", listOf("threads.com", "threads.net"), listOf("sessionid")),
        Site("X（Twitter）", "https://x.com/i/flow/login", listOf("x.com", "twitter.com"), listOf("auth_token")),
        Site("抖音", "https://www.douyin.com/", listOf("douyin.com"), listOf("sessionid")),
        Site("小紅書", "https://www.xiaohongshu.com/explore", listOf("xiaohongshu.com", "rednote.com"), listOf("web_session")),
        Site("TikTok", "https://www.tiktok.com/login", listOf("tiktok.com"), listOf("sessionid")),
        Site("Bilibili", "https://passport.bilibili.com/h5-app/passport/login", listOf("bilibili.com"), listOf("SESSDATA")),
    )

    fun file(ctx: Context) = File(ctx.filesDir, "home/cookies.txt")

    fun export(ctx: Context) {
        val cm = CookieManager.getInstance()
        cm.flush()
        val exp = System.currentTimeMillis() / 1000 + 365L * 86400
        val sb = StringBuilder("# Netscape HTTP Cookie File\n")
        for (d in sites.flatMap { it.domains }) {
            val seen = HashSet<String>()
            for (host in listOf("https://www.$d/", "https://$d/", "https://m.$d/")) {
                val c = cm.getCookie(host) ?: continue
                for (part in c.split(";")) {
                    val kv = part.trim()
                    val i = kv.indexOf('=')
                    if (i <= 0) continue
                    val name = kv.substring(0, i)
                    if (!seen.add(name)) continue
                    sb.append(".$d\tTRUE\t/\tTRUE\t$exp\t$name\t${kv.substring(i + 1)}\n")
                }
            }
        }
        val f = file(ctx)
        f.parentFile?.mkdirs()
        f.writeText(sb.toString())
    }

    fun loggedIn(site: Site): Boolean {
        val cm = CookieManager.getInstance()
        return site.domains.any { d ->
            val c = (cm.getCookie("https://www.$d/") ?: "") + ";" + (cm.getCookie("https://$d/") ?: "")
            c.split(";").any { kv ->
                val i = kv.indexOf('=')
                i > 0 && kv.substring(0, i).trim() in site.auth && kv.substring(i + 1).isNotBlank()
            }
        }
    }

    fun clear(ctx: Context) {
        CookieManager.getInstance().removeAllCookies(null)
        CookieManager.getInstance().flush()
        file(ctx).delete()
    }
}
