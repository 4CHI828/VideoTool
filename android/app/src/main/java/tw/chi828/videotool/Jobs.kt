package tw.chi828.videotool

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import java.util.concurrent.atomic.AtomicInteger

enum class JobState { WAIT, RUN, DONE, FAIL, CANCEL }

data class SavedFile(val uri: String, val name: String, val mime: String)

data class Job(
    val id: Int,
    val url: String,
    val fmt: String,
    val vq: String,
    val aq: String,
    val title: String = url,
    val state: JobState = JobState.WAIT,
    val status: String = "等待中",
    val pct: Float = 0f,
    val speed: String = "",
    val short: String = "",
    val detail: String = "",
    val raw: String = "",
    val files: List<SavedFile> = emptyList(),
    val logs: List<String> = emptyList(),
    val startedAt: Long = 0L,
    val tool: String = "",                      // 空字串＝下載；其他＝影片工具
    val inputs: List<String> = emptyList(),     // 工具要處理的檔案（content:// 網址）
    val names: List<String> = emptyList(),
    val opts: String = "{}",
)

/** 毫秒 → 00:45 或 1:02:05 */
fun clock(ms: Long): String {
    val s = (ms / 1000).coerceAtLeast(0)
    val mmss = "%02d:%02d".format(s / 60 % 60, s % 60)
    return if (s >= 3600) "${s / 3600}:$mmss" else mmss
}

object Jobs {
    val list = MutableStateFlow<List<Job>>(emptyList())
    /** 暫停佇列：正在跑的繼續，等待中的先不開始 */
    val paused = MutableStateFlow(false)
    private val nextId = AtomicInteger(1)

    fun add(url: String, fmt: String, vq: String, aq: String, title: String? = null, opts: String = "{}"): Job? {
        val cur = list.value
        if (cur.any { it.url == url && it.fmt == fmt && (it.state == JobState.WAIT || it.state == JobState.RUN) }) return null
        val j = Job(nextId.getAndIncrement(), url, fmt, vq, aq, title = title ?: url, opts = opts)
        list.update { it + j }
        return j
    }

    fun addTool(tool: String, inputs: List<String>, names: List<String>, opts: String) {
        val title = if (names.size == 1) names[0] else "${names.firstOrNull()} 等 ${names.size} 個"
        val j = Job(nextId.getAndIncrement(), "tool:$tool", "", "", "", title = title,
            tool = tool, inputs = inputs, names = names, opts = opts)
        list.update { it + j }
    }

    fun get(id: Int): Job? =list.value.firstOrNull { it.id == id }

    fun update(id: Int, f: (Job) -> Job) {
        list.update { l -> l.map { if (it.id == id) f(it) else it } }
    }

    fun remove(id: Int) {
        list.update { l -> l.filter { it.id != id || it.state == JobState.RUN } }
    }

    fun clearFinished() {
        list.update { l -> l.filter { it.state == JobState.WAIT || it.state == JobState.RUN } }
    }

    fun retry(id: Int) {
        update(id) {
            it.copy(state = JobState.WAIT, status = "等待中", pct = 0f, speed = "", short = "", detail = "",
                raw = "", logs = emptyList())
        }
    }
}
