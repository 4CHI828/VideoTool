package tw.chi828.videotool

import android.content.Context
import android.widget.Toast
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import org.json.JSONArray
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

/** 把網址交給家裡的 NAS 網頁版下載（手機不用一直開著） */
object Nas {
    private fun sp(ctx: Context) = ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)
    fun url(ctx: Context) = (sp(ctx).getString("nas_url", "") ?: "").trim().trimEnd('/')
    fun password(ctx: Context) = sp(ctx).getString("nas_pw", "") ?: ""
    fun configured(ctx: Context) = url(ctx).startsWith("http")

    fun save(ctx: Context, url: String, pw: String) {
        var u = url.trim().trimEnd('/')
        if (u.isNotEmpty() && !u.startsWith("http")) u = "http://$u"
        sp(ctx).edit().putString("nas_url", u).putString("nas_pw", pw).apply()
    }

    private fun call(base: String, path: String, body: JSONObject, cookie: String): Pair<String, String> {
        val c = URL(base + path).openConnection() as HttpURLConnection
        c.connectTimeout = 10000
        c.readTimeout = 20000
        c.requestMethod = "POST"
        c.doOutput = true
        c.setRequestProperty("Content-Type", "application/json; charset=utf-8")
        if (cookie.isNotEmpty()) c.setRequestProperty("Cookie", cookie)
        c.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
        val code = c.responseCode
        val text = (if (code < 400) c.inputStream else c.errorStream)?.bufferedReader()?.use { it.readText() } ?: ""
        if (code >= 400) throw RuntimeException(try { JSONObject(text).optString("error", text) } catch (_: Exception) { "HTTP $code" })
        val ck = c.headerFields["Set-Cookie"]?.firstOrNull { it.startsWith("vt_s=") }?.substringBefore(';') ?: ""
        return text to ck
    }

    /** 回傳 null 代表成功，否則是錯誤原因 */
    fun sendNow(ctx: Context, urls: List<String>, fmt: String, vq: String, aq: String): String? = try {
        val base = url(ctx)
        var cookie = ""
        val pw = password(ctx)
        if (pw.isNotEmpty()) cookie = call(base, "/api/login", JSONObject().put("password", pw), "").second
        call(base, "/api/jobs", JSONObject().put("type", "download").put("urls", JSONArray(urls))
            .put("fmt", fmt).put("vq", vq).put("aq", aq), cookie)
        null
    } catch (e: Exception) {
        e.message ?: e.toString()
    }

    fun send(ctx: Context, urls: List<String>, fmt: String, vq: String, aq: String) {
        val app = ctx.applicationContext
        thread {
            val err = sendNow(app, urls, fmt, vq, aq)
            Actions.toast(app, if (err == null) "已交給 NAS 下載（${urls.size} 個）" else "交給 NAS 失敗：$err")
        }
    }
}

@Composable
fun NasDialog(ctx: Context, onClose: () -> Unit) {
    var url by remember { mutableStateOf(Nas.url(ctx)) }
    var pw by remember { mutableStateOf(Nas.password(ctx)) }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("交給 NAS 下載") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text("填好 NAS 網頁版的位址後，下載按鈕旁會多一個「交給 NAS」：網址送到 NAS 去下載，手機不用開著也不耗電。" +
                    "NAS 網頁版有設登入密碼的話，也填在下面。", style = MaterialTheme.typography.bodySmall)
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(url, { url = it }, label = { Text("NAS 網頁版位址") },
                    placeholder = { Text("http://192.168.0.104:8080") }, singleLine = true, modifier = Modifier.fillMaxWidth())
                OutlinedTextField(pw, { pw = it }, label = { Text("登入密碼（沒設就留空）") }, singleLine = true,
                    visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
            }
        },
        confirmButton = {
            TextButton(onClick = { Nas.save(ctx, url, pw); Actions.toast(ctx, "已儲存"); onClose() }) { Text("儲存") }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("取消") } }
    )
}

@Composable
fun CookieImportDialog(ctx: Context, onClose: () -> Unit) {
    var text by remember { mutableStateOf("") }
    val clip = LocalClipboardManager.current
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("貼上電腦的 cookies") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text("1. 在電腦的 Chrome 登入 Instagram（或其他網站）。\n" +
                    "2. 用擴充功能「Get cookies.txt LOCALLY」匯出，複製內容。\n" +
                    "3. 傳到手機（Line、雲端都可以），複製後按下面「貼上」，再按「匯入」。\n" +
                    "cookies 等於登入憑證，只在你自己的手機上使用，不要分享給別人。",
                    style = MaterialTheme.typography.bodySmall)
                Spacer(Modifier.height(8.dp))
                OutlinedButton(onClick = { clip.getText()?.text?.let { text = it } }) { Text("貼上") }
                OutlinedTextField(text, { text = it }, label = { Text("cookies 內容") }, minLines = 4, maxLines = 8,
                    modifier = Modifier.fillMaxWidth())
            }
        },
        confirmButton = {
            TextButton(enabled = text.isNotBlank(), onClick = {
                val n = Cookies.importText(ctx, text)
                Toast.makeText(ctx, if (n > 0) "已匯入 $n 筆登入資料" else "格式不對：請用「Get cookies.txt LOCALLY」匯出的 Netscape 格式",
                    Toast.LENGTH_LONG).show()
                if (n > 0) onClose()
            }) { Text("匯入") }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("取消") } }
    )
}
