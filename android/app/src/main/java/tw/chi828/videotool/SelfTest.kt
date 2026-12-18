package tw.chi828.videotool

import android.content.Context
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlin.concurrent.thread

/** 各網站自我測試：每個網站貼一個公開影片網址，只讀取資訊（不下載），看現在還能不能解析 */
@Composable
fun SelfTestDialog(ctx: Context, onClose: () -> Unit) {
    val sp = remember { Actions.prefs(ctx) }
    val sites = remember { listOf("YouTube", "Bilibili", "Instagram", "Facebook", "Threads", "X", "抖音", "小紅書", "TikTok") }
    val urls = remember {
        mutableStateMapOf<String, String>().apply {
            for (s in sites) put(s, sp.getString("selftest_$s", null) ?: if (s == "YouTube") "https://www.youtube.com/watch?v=jNQXAC9IVRw" else "")
        }
    }
    val results = remember { mutableStateMapOf<String, String>() }
    var running by remember { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("測試各網站") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text("每個網站貼一個你自己能公開看的影片網址，只讀取資訊、不下載。網址會記住。", style = MaterialTheme.typography.bodySmall)
                for (s in sites) {
                    OutlinedTextField(
                        value = urls[s] ?: "", onValueChange = { urls[s] = it },
                        label = { Text(s) }, singleLine = true,
                        modifier = Modifier.fillMaxWidth().padding(top = 6.dp)
                    )
                    val r = results[s] ?: ""
                    if (r.isNotEmpty()) Text(r, style = MaterialTheme.typography.bodySmall)
                }
            }
        },
        confirmButton = {
            TextButton(enabled = !running, onClick = {
                val app = ctx.applicationContext
                val todo = sites.filter { (urls[it] ?: "").startsWith("http") }
                for (s in sites) sp.edit().putString("selftest_$s", urls[s] ?: "").apply()
                if (todo.isEmpty()) {
                    Actions.toast(ctx, "請至少貼一個網址")
                } else {
                    running = true
                    for (s in sites) results[s] = if (s in todo) "測試中…" else ""
                    thread {
                        for (s in todo) {
                            var text = "✘ 沒有回應"
                            try {
                                Engine.run(app, listOf("selftest", s, urls[s] ?: "")) { ev ->
                                    if (ev.optString("ev") == "selftest") {
                                        text = if (ev.optBoolean("ok")) "✔ 正常（${ev.optDouble("secs")} 秒）"
                                        else "✘ " + ev.optString("short")
                                    }
                                }
                            } catch (_: Throwable) {
                            }
                            results[s] = text
                        }
                        running = false
                    }
                }
            }) { Text(if (running) "測試中…" else "開始測試") }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("關閉") } }
    )
}
