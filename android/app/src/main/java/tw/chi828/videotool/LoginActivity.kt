package tw.chi828.videotool

import android.annotation.SuppressLint
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebViewClient as WVC
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import android.webkit.WebView
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.activity.addCallback

/** 在 App 裡登入網站；按「完成」後把登入狀態給下載引擎用 */
class LoginActivity : ComponentActivity() {
    private var web: WebView? = null
    private var loadMsg by mutableStateOf("")
    private var desktop by mutableStateOf(false)
    private var baseUa = ""

    /** 手機版網頁一直白畫面的網站（Instagram 等）改用「電腦版」的瀏覽器身分載入 */
    private fun applyUa(w: WebView) {
        val ver = Regex("Chrome/[\\d.]+").find(baseUa)?.value ?: "Chrome/120.0.0.0"
        w.settings.userAgentString =
            if (desktop) "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) $ver Safari/537.36" else baseUa
        w.settings.useWideViewPort = true
        w.settings.loadWithOverviewMode = true
        w.settings.setSupportZoom(true)
        w.settings.builtInZoomControls = true
        w.settings.displayZoomControls = false
    }

    @OptIn(ExperimentalMaterial3Api::class)
    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val url = intent.getStringExtra("url") ?: "https://m.youtube.com/"
        val name = intent.getStringExtra("name") ?: ""
        desktop = url.contains("instagram.com") || url.contains("threads.")
        onBackPressedDispatcher.addCallback(this) {
            val w = web
            if (w != null && w.canGoBack()) w.goBack() else finishLogin()
        }
        setContent {
            MaterialTheme(colorScheme = appColors()) {
                Scaffold(topBar = {
                    TopAppBar(
                        title = { Text("登入 $name") },
                        actions = {
                            TextButton(onClick = { desktop = !desktop; web?.let { applyUa(it); it.reload() } }) {
                                Text(if (desktop) "改手機版" else "改電腦版")
                            }
                            TextButton(onClick = { web?.reload() }) { Text("重新整理") }
                            TextButton(onClick = { finishLogin() }) { Text("完成") }
                        }
                    )
                }) { pad ->
                    Column(Modifier.padding(pad).fillMaxSize()) {
                        Text(
                            "登入後按右上角「完成」。登入狀態只存在這支手機，用來下載需要登入才看得到的影片。",
                            style = MaterialTheme.typography.bodySmall,
                            modifier = Modifier.padding(horizontal = 16.dp, vertical = 6.dp)
                        )
                        if (loadMsg.isNotBlank()) Text(loadMsg, style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.error, modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
                        AndroidView(modifier = Modifier.fillMaxSize(), factory = { ctx ->
                            WebView(ctx).apply {
                                settings.javaScriptEnabled = true
                                settings.domStorageEnabled = true
                                settings.databaseEnabled = true
                                settings.javaScriptCanOpenWindowsAutomatically = true
                                settings.mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
                                settings.loadWithOverviewMode = true
                                settings.useWideViewPort = true
                                // 去掉 WebView 的標記，避免 Google 等網站不讓內嵌瀏覽器登入
                                baseUa = settings.userAgentString
                                    .replace("; wv", "")
                                    .replace(Regex("Version/\\d+\\.\\d+ "), "")
                                applyUa(this)
                                CookieManager.getInstance().setAcceptCookie(true)
                                CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)
                                webChromeClient = WebChromeClient()
                                webViewClient = object : WVC() {
                                    override fun onPageFinished(v: WebView, u: String?) { loadMsg = "" }
                                    override fun onReceivedError(v: WebView, r: WebResourceRequest, e: WebResourceError) {
                                        if (r.isForMainFrame) loadMsg = "這個頁面載入失敗（${e.description}）。請檢查網路，或回上一頁再試。"
                                    }
                                    // 網頁當掉（畫面變白）時重新載入，不要整個停住
                                    override fun onRenderProcessGone(v: WebView, d: RenderProcessGoneDetail): Boolean {
                                        loadMsg = "網頁畫面當掉了，已重新載入。若一直變白，請到手機更新「Android System WebView」。"
                                        web = null
                                        v.postDelayed({ recreate() }, 500)
                                        return true
                                    }
                                }
                                loadUrl(url)
                                web = this
                            }
                        })
                    }
                }
            }
        }
    }

    private fun finishLogin() {
        Cookies.export(this)
        finish()
    }

    override fun onPause() {
        super.onPause()
        Cookies.export(this)
    }

    override fun onDestroy() {
        web?.destroy()
        super.onDestroy()
    }
}
