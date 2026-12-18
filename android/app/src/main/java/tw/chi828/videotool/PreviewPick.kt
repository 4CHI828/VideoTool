package tw.chi828.videotool

import android.content.Context
import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.unit.dp
import java.io.File

/** 預覽挑選：貼文裡的照片／影片先列出縮圖，勾選要的再下載 */
data class PreviewItem(val i: Int, val video: Boolean, val thumb: File?)
data class PreviewData(val url: String, val user: String, val title: String, val items: List<PreviewItem>)

object Preview {
    /** 在背景執行緒呼叫：回傳 (預覽資料, 失敗原因) */
    fun load(ctx: Context, url: String): Pair<PreviewData?, String> {
        var data: PreviewData? = null
        var err = "預覽失敗，請直接按下載"
        try {
            Engine.run(ctx.applicationContext, listOf("preview", url)) { ev ->
                if (ev.optString("ev") != "preview") return@run
                if (!ev.optBoolean("ok")) {
                    err = ev.optString("msg").ifEmpty { err }
                    return@run
                }
                val dir = File(ev.optString("dir"))
                val arr = ev.optJSONArray("items")
                val list = ArrayList<PreviewItem>()
                if (arr != null) for (k in 0 until arr.length()) {
                    val o = arr.getJSONObject(k)
                    val t = o.optString("thumb")
                    list.add(PreviewItem(o.optInt("i"), o.optString("kind") == "video", if (t.isEmpty()) null else File(dir, t)))
                }
                data = PreviewData(ev.optString("url"), ev.optString("user"), ev.optString("title"), list)
            }
        } catch (e: Throwable) {
            err = e.message ?: err
        }
        return data to err
    }
}

@Composable
fun PreviewDialog(ctx: Context, data: PreviewData, onClose: () -> Unit) {
    val picked = remember { mutableStateListOf<Int>().apply { addAll(data.items.map { it.i }) } }
    val bitmaps = remember(data) {
        data.items.associate { it.i to it.thumb?.let { f -> try { BitmapFactory.decodeFile(f.absolutePath)?.asImageBitmap() } catch (_: Throwable) { null } } }
    }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("預覽挑選：@${data.user}") },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                if (data.title.isNotBlank()) Text(data.title.take(100), style = MaterialTheme.typography.bodySmall)
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = { picked.clear(); picked.addAll(data.items.map { it.i }) }) { Text("全選") }
                    TextButton(onClick = { picked.clear() }) { Text("全不選") }
                    Text("已選 ${picked.size} / ${data.items.size}", style = MaterialTheme.typography.bodySmall)
                }
                for (row in data.items.chunked(3)) {
                    Row(Modifier.fillMaxWidth().padding(vertical = 3.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        for (p in row) {
                            val on = p.i in picked
                            Box(Modifier.weight(1f).aspectRatio(1f).clickable { if (on) picked.remove(p.i) else picked.add(p.i) }) {
                                val bmp = bitmaps[p.i]
                                if (bmp != null) Image(bmp, null, Modifier.fillMaxWidth().aspectRatio(1f), contentScale = ContentScale.Crop)
                                else Box(Modifier.fillMaxWidth().aspectRatio(1f).background(MaterialTheme.colorScheme.surfaceVariant),
                                    contentAlignment = Alignment.Center) { Text(if (p.video) "🎬" else "🖼") }
                                Checkbox(checked = on, onCheckedChange = null, modifier = Modifier.align(Alignment.TopStart))
                                Text("${p.i + 1}${if (p.video) "・影片" else ""}", style = MaterialTheme.typography.labelSmall,
                                    modifier = Modifier.align(Alignment.BottomEnd).background(MaterialTheme.colorScheme.surface).padding(2.dp))
                            }
                        }
                        repeat(3 - row.size) { Spacer(Modifier.weight(1f)) }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(enabled = picked.isNotEmpty(), onClick = {
                val all = picked.size == data.items.size
                if (Actions.addJob(ctx, data.url, pick = if (all) null else picked.sorted())) {
                    DownloadService.kick(ctx)
                    Actions.toast(ctx, if (all) "已加入下載（全部）" else "已加入下載（勾選 ${picked.size} 個）")
                } else Actions.toast(ctx, "這個網址已經在下載清單裡了")
                onClose()
            }) { Text("下載選取的 ${picked.size} 個") }
        },
        dismissButton = { TextButton(onClick = onClose) { Text("取消") } }
    )
}
