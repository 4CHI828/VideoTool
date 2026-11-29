package tw.chi828.videotool

import android.annotation.SuppressLint
import android.os.Bundle
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.activity.addCallback

/** 在 App 裡登入網站；按「完成」後把登入狀態給下載引擎用 */
class LoginActivity : ComponentActivity() {
    private var web: WebView? = null

    @OptIn(ExperimentalMaterial3Api::class)
    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val url = intent.getStringExtra("url") ?: "https://m.youtube.com/"
        val name = intent.getStringExtra("name") ?: ""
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
                        AndroidView(modifier = Modifier.fillMaxSize(), factory = { ctx ->
                            WebView(ctx).apply {
                                settings.javaScriptEnabled = true
                                settings.domStorageEnabled = true
                                settings.loadWithOverviewMode = true
                                settings.useWideViewPort = true
                                // 去掉 WebView 的標記，避免 Google 等網站不讓內嵌瀏覽器登入
                                settings.userAgentString = settings.userAgentString
                                    .replace("; wv", "")
                                    .replace(Regex("Version/\\d+\\.\\d+ "), "")
                                CookieManager.getInstance().setAcceptCookie(true)
                                CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)
                                webViewClient = WebViewClient()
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
