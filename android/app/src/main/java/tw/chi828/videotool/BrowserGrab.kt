package tw.chi828.videotool

import android.annotation.SuppressLint
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.view.View
import android.webkit.CookieManager
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import org.json.JSONArray
import org.json.JSONObject
import org.json.JSONTokener
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 內建瀏覽器備援：在背景用手機的瀏覽器元件打開貼文頁面（和你用瀏覽器沒登入去看一樣），
 * 收集頁面上的影片／照片網址，交給下載引擎下載。
 */
object BrowserGrab {
    private val MEDIA = Regex(
        "\\.(mp4|m4a|m4v|webm|m3u8)(\\?|$)|/video/tos/|sns-video|douyinvod|mime_type=video|bytestart=",
        RegexOption.IGNORE_CASE
    )
    private val SKIP = Regex("\\.(js|css|woff2?|ttf|svg|ico)(\\?|$)|/static/|analytics|/log/|/report", RegexOption.IGNORE_CASE)

    private const val JS = """
(function(){
  var out={title:document.title||'',url:location.href,dom:[],imgs:[],html:[],og:{}};
  try{
    document.querySelectorAll('video').forEach(function(v){
      var s=v.currentSrc||v.src; if(s&&s.indexOf('blob:')!==0) out.dom.push(s);
      v.querySelectorAll('source').forEach(function(x){ if(x.src&&x.src.indexOf('blob:')!==0) out.dom.push(x.src); });
      try{ v.muted=true; var p=v.play(); if(p&&p.catch) p.catch(function(){}); }catch(e){}
    });
    ['og:video','og:video:url','og:video:secure_url','og:image','og:title','og:description'].forEach(function(k){
      var m=document.querySelector('meta[property="'+k+'"]')||document.querySelector('meta[name="'+k+'"]'); if(m&&m.content) out.og[k]=m.content;
    });
    document.querySelectorAll('img').forEach(function(i){
      var w=i.naturalWidth||0,h=i.naturalHeight||0;
      if(w>=500&&h>=500) out.imgs.push({src:i.currentSrc||i.src,w:w,h:h});
    });
    var h=document.documentElement.innerHTML, re=/https?:(?:\\\/|\/){2}[^"'\s<>]+?\.mp4[^"'\s<>]*/g, m, n=0;
    while((m=re.exec(h))&&n<40){ out.html.push(m[0].split('\\/').join('/').split('\\u0026').join('&').split('&amp;').join('&')); n++; }
    out.login=/\/accounts\/login|\/login(\/|$|\?)|passport\./.test(location.href);
  }catch(e){ out.err=String(e); }
  return JSON.stringify(out);
})()
"""

    class Result(val json: JSONObject, val hasMedia: Boolean, val login: Boolean)

    fun userAgent(ctx: Context): String = WebSettings.getDefaultUserAgent(ctx)
        .replace("; wv", "").replace(Regex("Version/\\d+\\.\\d+ "), "")

    @SuppressLint("SetJavaScriptEnabled")
    fun grab(ctx: Context, url: String, timeoutMs: Long = 25000): Result? {
        val main = Handler(Looper.getMainLooper())
        val latch = CountDownLatch(1)
        val finished = AtomicBoolean(false)
        val net = Collections.synchronizedList(ArrayList<String>())
        var web: WebView? = null
        var last: JSONObject? = null
        val ua = userAgent(ctx)

        fun finish() {
            if (finished.compareAndSet(false, true)) latch.countDown()
        }

        main.post {
            try {
                val w = WebView(ctx.applicationContext)
                web = w
                w.settings.javaScriptEnabled = true
                w.settings.domStorageEnabled = true
                w.settings.mediaPlaybackRequiresUserGesture = false
                w.settings.loadsImagesAutomatically = true
                w.settings.userAgentString = ua
                CookieManager.getInstance().setAcceptCookie(true)
                CookieManager.getInstance().setAcceptThirdPartyCookies(w, true)
                w.measure(View.MeasureSpec.makeMeasureSpec(1080, View.MeasureSpec.EXACTLY),
                    View.MeasureSpec.makeMeasureSpec(2340, View.MeasureSpec.EXACTLY))
                w.layout(0, 0, 1080, 2340)
                w.webViewClient = object : WebViewClient() {
                    override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? {
                        val u = request.url.toString()
                        if (u.startsWith("http") && MEDIA.containsMatchIn(u) && !SKIP.containsMatchIn(u)) net.add(u)
                        return null
                    }

                    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                        val s = request.url.scheme ?: ""
                        return !(s == "http" || s == "https")   // 不要跳去開抖音、小紅書等 App
                    }
                }
                w.loadUrl(url)
                var tries = 0
                var stable = 0
                lateinit var tick: Runnable
                tick = Runnable {
                    if (finished.get()) return@Runnable
                    w.evaluateJavascript(JS) { res ->
                        tries++
                        val obj = try {
                            JSONObject(JSONTokener(res).nextValue() as String)
                        } catch (_: Throwable) {
                            null
                        }
                        if (obj != null) last = obj
                        val dom = obj?.optJSONArray("dom")?.length() ?: 0
                        val ogv = obj?.optJSONObject("og")?.has("og:video") ?: false
                        val found = dom > 0 || ogv || net.isNotEmpty()
                        stable = if (found) stable + 1 else 0
                        val login = obj?.optBoolean("login") ?: false
                        when {
                            stable >= 2 -> finish()
                            login && tries >= 3 -> finish()
                            tries >= 14 -> finish()
                            else -> main.postDelayed(tick, 1500)
                        }
                    }
                }
                main.postDelayed(tick, 3000)
                main.postDelayed({ finish() }, timeoutMs)
            } catch (e: Throwable) {
                finish()
            }
        }
        latch.await(timeoutMs + 5000, TimeUnit.MILLISECONDS)
        finish()
        val page = last
        val netList = synchronized(net) { ArrayList(net) }
        main.post {
            try {
                web?.stopLoading()
                web?.destroy()
            } catch (_: Throwable) {
            }
        }
        if (page == null && netList.isEmpty()) return null
        return build(page ?: JSONObject(), netList, ua, url)
    }

    private fun build(page: JSONObject, net: List<String>, ua: String, url: String): Result {
        val cm = CookieManager.getInstance()
        fun cand(u: String) = JSONObject().put("url", u).put("cookie", cm.getCookie(u) ?: "")
        fun arr(list: List<String>): JSONArray {
            val a = JSONArray()
            for (u in list.distinct().take(8)) a.put(cand(u))
            return a
        }
        val og = page.optJSONObject("og") ?: JSONObject()
        val dom = ArrayList<String>()
        page.optJSONArray("dom")?.let { for (i in 0 until it.length()) dom.add(it.getString(i)) }
        og.optString("og:video").takeIf { it.isNotEmpty() }?.let { dom.add(it) }
        og.optString("og:video:secure_url").takeIf { it.isNotEmpty() }?.let { dom.add(it) }
        val html = ArrayList<String>()
        page.optJSONArray("html")?.let { for (i in 0 until it.length()) html.add(it.getString(i)) }
        val groups = JSONArray().put(arr(dom)).put(arr(net)).put(arr(html))
        val imgs = JSONArray()
        page.optJSONArray("imgs")?.let { for (i in 0 until it.length()) imgs.put(it.getJSONObject(i).optString("src")) }
        og.optString("og:image").takeIf { it.isNotEmpty() }?.let { imgs.put(it) }
        val pageUrl = page.optString("url").ifEmpty { url }
        val title = page.optString("title").ifEmpty { og.optString("og:title").ifEmpty { og.optString("og:description") } }
        val json = JSONObject()
            .put("title", title)
            .put("referer", pageUrl)
            .put("ua", ua)
            .put("groups", groups)
            .put("images", imgs)
            .put("img_cookie", cm.getCookie(pageUrl) ?: "")
            .put("login", page.optBoolean("login"))
        val has = dom.isNotEmpty() || net.isNotEmpty() || html.isNotEmpty() || imgs.length() > 0
        return Result(json, has, page.optBoolean("login"))
    }
}
