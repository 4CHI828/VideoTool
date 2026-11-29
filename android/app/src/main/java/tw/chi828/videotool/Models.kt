package tw.chi828.videotool

import android.content.Context
import java.io.File

/** 語音模型（和電腦版相同的清單）。key 要和 assets/py/subs.py 的 MODELS 一致 */
data class SpeechModel(val key: String, val name: String, val mb: Int, val note: String, val path: String) {
    val whisper: Boolean get() = path.endsWith(".bin")

    fun file(ctx: Context) = File(ctx.filesDir, "home/models/$path")

    fun ready(ctx: Context) = file(ctx).isFile

    fun delete(ctx: Context) {
        // sherpa 的模型是一個資料夾，Whisper 是單一檔案
        if (whisper) file(ctx).delete() else file(ctx).parentFile?.deleteRecursively()
    }

    val size: String get() = if (mb >= 1000) "%.1f GB".format(mb / 1000.0) else "$mb MB"
}

val SPEECH_MODELS = listOf(
    SpeechModel("sensevoice", "★ SenseVoice", 163, "中文快又準，大陸口音／粵語", "sense-voice/model.int8.onnx"),
    SpeechModel("breeze", "★ Breeze ASR 25", 1100, "台灣口音、中英夾雜", "ggml-breeze-asr-25-q5_k.bin"),
    SpeechModel("qwen3", "★ Qwen3-ASR", 879, "最準、支援方言，較慢", "qwen3/decoder.int8.onnx"),
    SpeechModel("turbo_q5", "Whisper 標準", 547, "多國語言", "ggml-large-v3-turbo-q5_0.bin"),
    SpeechModel("turbo", "Whisper 高準確", 1550, "多國語言", "ggml-large-v3-turbo.bin"),
    SpeechModel("medium", "Whisper 中", 1500, "較慢", "ggml-medium.bin"),
    SpeechModel("small", "Whisper 小", 466, "多國語言", "ggml-small.bin"),
    SpeechModel("base", "Whisper 快速", 142, "準確度較低", "ggml-base.bin"),
    SpeechModel("tiny", "Whisper 最快", 75, "只適合測試", "ggml-tiny.bin"),
)
