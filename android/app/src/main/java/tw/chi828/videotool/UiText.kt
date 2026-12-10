package tw.chi828.videotool

import android.content.Context
import androidx.compose.material3.LocalTextStyle
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.style.TextOverflow
import java.util.Locale

/** 介面設定：深色模式與語言（"system"＝跟隨手機）。改了畫面會立刻重畫 */
object UiPrefs {
    var theme by mutableStateOf("system")       // system / light / dark
        private set
    var lang by mutableStateOf("system")        // system / zh / en
        private set

    var fontScale by mutableStateOf(1f)         // 字體 A− / A+

    fun setFont(ctx: Context, v: Float) {
        fontScale = v.coerceIn(0.8f, 1.6f)
        ctx.getSharedPreferences("settings", Context.MODE_PRIVATE).edit().putFloat("font_scale", fontScale).apply()
    }

    fun load(ctx: Context) {
        val sp = ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)
        fontScale = sp.getFloat("font_scale", 1f)
        theme = sp.getString("theme", "system") ?: "system"
        lang = sp.getString("lang", "system") ?: "system"
    }

    fun setTheme(ctx: Context, value: String) {
        theme = value
        ctx.getSharedPreferences("settings", Context.MODE_PRIVATE).edit().putString("theme", value).apply()
    }

    fun setLang(ctx: Context, value: String) {
        lang = value
        ctx.getSharedPreferences("settings", Context.MODE_PRIVATE).edit().putString("lang", value).apply()
    }

    val english: Boolean
        get() = lang == "en" || (lang == "system" && Locale.getDefault().language != "zh")
}

/** 中文介面文字 → 目前語言。查不到的（檔名、網站回報的訊息）原樣顯示 */
fun tr(s: String): String {
    if (!UiPrefs.english) return s
    EN[s]?.let { return it }
    for ((re, out) in EN_PATTERNS) {
        val m = re.matchEntire(s) ?: continue
        var r = out
        for (i in 1 until m.groupValues.size) r = r.replace("{$i}", EN[m.groupValues[i]] ?: m.groupValues[i])
        return r
    }
    return s
}

/** 整個 App 用的 Text：顯示前先翻譯（取代 material3 的 Text） */
@Composable
fun Text(
    text: String,
    modifier: Modifier = Modifier,
    color: Color = Color.Unspecified,
    style: TextStyle = LocalTextStyle.current,
    maxLines: Int = Int.MAX_VALUE,
    overflow: TextOverflow = TextOverflow.Clip,
) {
    androidx.compose.material3.Text(tr(text), modifier = modifier, color = color, style = style,
        maxLines = maxLines, overflow = overflow)
}

private fun p(pattern: String) = Regex(pattern, RegexOption.DOT_MATCHES_ALL)

private val EN_PATTERNS: List<Pair<Regex, String>> by lazy {
    listOf(
        p("已用 (.+)") to "Elapsed {1}",
        p("✔ 完成 (\\d+) 個檔案（用時 (.+)）") to "✔ Done: {1} file(s) in {2}",
        p("完成（沒有新檔案）（用時 (.+)）") to "Done (no new files) in {1}",
        p("✘ (.+)") to "✘ {1}",
        p("下載 (MP4|MP3)…") to "Downloading {1}…",
        p("下載(影片|照片) (.+)") to "Downloading {1} {2}",
        p("處理中 (\\d+) 個，等待 (\\d+) 個") to "{1} running, {2} waiting",
        p("處理中 (\\d+) 個") to "{1} running",
        p("全部完成，共 (\\d+) 個") to "All done: {1}",
        p("完成 (\\d+) 個，失敗 (\\d+) 個") to "{1} done, {2} failed",
        p("有新版 (.+)") to "New version {1}",
        p("目前是 (.+?)。按「下載」.*") to "You have {1}. Tap Download to get the new APK in your browser, then open it to install over this one.",
        p("已經是最新版 (.+)") to "Already up to date ({1})",
        p("App 版本：(.+)\n下載引擎（yt-dlp）：(.+)\n") to "App version: {1}\nDownload engine (yt-dlp): {2}\n",
        p("字幕編輯（(\\d+) 句）") to "Subtitle editor ({1} cues)",
        p("儲存失敗：(.+)") to "Save failed: {1}",
        p("登入 (.+)") to "Sign in to {1}",
        p("(.+)　✔ 已登入") to "{1}  ✔ signed in",
        p("這個網址在播放清單裡，要下載整個清單，還是只下載這一部？\n\n(.+)") to
            "This video is in a playlist. Download the whole playlist or just this video?\n\n{1}",
        p("要把這個頻道的影片全部加入下載嗎？（最多 500 部）\n\n(.+)") to
            "Add all videos from this channel? (up to 500)\n\n{1}",
        p("找不到可以開啟的 App：(.+)") to "No app can open {1}",
        p("辨識中（(.+) 段）…") to "Recognising ({1})…",
        p("處理第 (.+) 個…") to "Processing {1}…",
        p("燒進 (\\d+) 句字幕…") to "Burning {1} subtitles…",
        p("新影片 (\\d+) 部") to "{1} new video(s)",
        p("失敗：(.+)") to "Failed: {1}",
        p("上次檢查 (.+)") to "Last check {1}",
    )
}

private val EN: Map<String, String> by lazy {
    mapOf(
        // 主畫面
        "奇奇828 影片工具" to "QiQi828 Video Tool", "選單" to "Menu", "登入網站" to "Sign in to sites",
        "更新下載引擎" to "Update download engine", "清除已完成" to "Clear finished", "關於／設定說明" to "About / setup",
        "訂閱頻道" to "Subscriptions", "深色模式" to "Dark mode", "語言 Language" to "Language 語言",
        "跟隨手機" to "Follow phone", "淺色" to "Light", "深色" to "Dark",
        "第一次啟動，正在準備下載引擎…" to "First launch: preparing the download engine…",
        "影片網址" to "Video link", "貼上網址，可以一次貼很多個" to "Paste one or more links", "貼上" to "Paste",
        "下載" to "Download", "格式" to "Format", "MP4 影片" to "MP4 video", "MP3 音樂" to "MP3 audio", "兩者" to "Both",
        "畫質" to "Quality", "最高" to "Best", "音質" to "Audio quality",
        "也可以在 YouTube、IG、抖音、小紅書等 App 按「分享」→「用影片工具下載」。影片存在「影片/VideoTool」，音樂在「音樂/VideoTool」，照片在「圖片/VideoTool」。" to
            "You can also tap Share in YouTube, Instagram, Douyin, RED and choose this app. Videos are saved in Movies/VideoTool, audio in Music/VideoTool, photos in Pictures/VideoTool.",
        "分享" to "Share", "下載紀錄" to "Download log", "處理紀錄" to "Processing log", "複製" to "Copy", "已複製" to "Copied",
        "關閉" to "Close", "取消" to "Cancel", "開啟" to "Open", "紀錄" to "Log", "移除" to "Remove", "重試" to "Retry", "原因" to "Why",
        "需要登入才能看的影片（會員、年齡限制、私人帳號）或被要求「確認不是機器人」時，先在這裡登入。" to
            "Sign in here first for members-only, age-restricted or private videos, or when a site asks you to prove you are not a robot.",
        "全部登出" to "Sign out of all", "已登出全部網站" to "Signed out of all sites", "完成" to "Done",
        "登入後按右上角「完成」。登入狀態只存在這支手機，用來下載需要登入才看得到的影片。" to
            "Tap Done after signing in. The session stays on this phone and is used only for downloads.",
        "抖音" to "Douyin", "小紅書" to "RED",
        "讀取中…" to "Loading…", "檢查 App 更新" to "Check for app update",
        "小米／HyperOS 設定（長時間下載不被中斷）：" to "Xiaomi / HyperOS settings (so long downloads are not killed):",
        "1. 設定 → 應用程式 → 影片工具 → 省電策略 → 選「無限制」\n2. 同一頁開啟「自啟動」\n3. 在最近使用的 App 畫面，把影片工具往下拉鎖住" to
            "1. Settings → Apps → this app → Battery saver → No restrictions\n2. Turn on Autostart on the same page\n3. In Recents, pull the app down to lock it",
        "開啟 App 設定" to "Open app settings", "以後再說" to "Later",
        "播放清單" to "Playlist", "整個清單" to "Whole playlist", "只下載這一部" to "Just this one",
        "YouTube 頻道" to "YouTube channel", "加入" to "Add", "已加入下載" to "Added to downloads",
        // 工作狀態
        "等待中" to "Waiting", "準備中…" to "Preparing…", "準備下載…" to "Preparing…", "取消中…" to "Cancelling…",
        "已取消" to "Cancelled", "解析中…" to "Reading page…", "改用內建瀏覽器讀取…" to "Trying the built-in browser…",
        "讀取檔案…" to "Reading files…", "合併影音…" to "Merging audio and video…", "轉成 MP3…" to "Converting to MP3…",
        "轉成 H.264…" to "Converting to H.264…", "轉換音訊…" to "Converting audio…", "轉檔中" to "converting",
        "壓縮中…" to "Compressing…", "剪輯中…" to "Cutting…", "精準剪輯中…" to "Precise cutting…",
        "合併中（不重新編碼）…" to "Merging (no re-encode)…", "合併中（規格不同，需要重新編碼）…" to "Merging (re-encoding)…",
        "轉換畫面中…" to "Reframing…", "去背中…" to "Removing background…", "分析聲音中…" to "Analysing audio…",
        "剪掉靜音中…" to "Removing silence…", "翻譯中…" to "Translating…", "整理重點中…" to "Summarising…",
        "讀取聲音…" to "Reading audio…", "下載語音模型（約 163 MB，只需一次）…" to "Downloading speech model (163 MB, once)…",
        "解開語音模型…" to "Unpacking speech model…",
        "下載進度" to "Progress", "下載完成" to "Download finished", "處理完成" to "Finished", "引擎異常結束" to "Engine stopped",
        // 工具
        "壓縮" to "Compress", "轉 MP3" to "To MP3", "剪輯" to "Cut", "合併" to "Merge", "直橫轉換" to "Reframe",
        "綠幕去背" to "Chroma key", "剪靜音" to "Cut silence", "片頭片尾" to "Intro/outro", "轉字幕" to "Transcribe",
        "燒字幕" to "Burn subs", "翻譯字幕" to "Translate", "摘要章節" to "Summary", "編輯字幕" to "Edit subs",
        "影片工具（手機裡的檔案）" to "Video tools (files on this phone)", "上傳到 YouTube、雲端硬碟、B 站" to "Upload to YouTube, Drive, Bilibili",
        "上傳影片" to "Upload video", "上傳帳號" to "Upload accounts", "上傳到" to "Upload to", "雲端硬碟" to "Drive",
        "B 站" to "Bilibili", "帳號登入狀態…" to "Account status…", "選擇憑證檔" to "Choose credentials",
        "登入 YouTube" to "Sign in YouTube", "登入雲端硬碟" to "Sign in Drive", "Google 登出" to "Sign out Google",
        "登入 B 站" to "Sign in Bilibili", "重新整理" to "Refresh", "下載紀錄" to "Download history", "搜尋標題或網址" to "Search title or URL", "清除全部" to "Clear all",
        "再下載" to "Download again", "複製" to "Copy", "刪除" to "Delete", "清除全部紀錄" to "Clear all history",
        "只會清掉紀錄，已經下載的檔案不會被刪除。" to "Only the history is cleared; downloaded files are kept.", "選擇現有清單…" to "Choose a playlist…", "點一下選擇" to "Tap to choose",
        "播放清單（空白＝不加入；打新名稱會自動建立）" to "Playlist (blank = none; a new name is created)", "字幕" to "Subtitles", "（未選）" to "(none)",
        "合併至少要選兩個影片（長按可以多選）" to "Pick at least two videos (long-press to multi-select)",
        "程度" to "Level", "畫質好" to "High quality", "一般" to "Normal", "省空間" to "Small file",
        "開始（例 1:30，空白＝從頭）" to "Start (e.g. 1:30, blank = beginning)", "結束（空白＝到最後）" to "End (blank = end)",
        "精準切割（較慢）" to "Precise cut (slower)", "不勾選時很快、畫質不變，但起點可能早一兩秒。" to
            "When off it is fast and lossless, but may start a second or two early.",
        "由上到下依序合併，按 ↑ 調整順序。" to "Merged top to bottom. Use ↑ to reorder.",
        "轉成" to "Convert to", "橫式 16:9" to "Landscape 16:9", "直式 9:16" to "Portrait 9:16", "正方形" to "Square",
        "空白處" to "Fill", "模糊畫面" to "Blur", "黑色" to "Black", "白色" to "White", "要去掉的顏色" to "Key colour",
        "綠幕" to "Green", "藍幕" to "Blue", "強度" to "Strength", "弱" to "Low", "中" to "Medium", "強" to "High",
        "換成" to "Replace with", "圖片" to "Image", "影片" to "Video", "選背景圖片" to "Pick image", "選背景影片" to "Pick video",
        "還有綠邊就調強；人物被吃掉就調弱。" to "Raise it if a green edge remains; lower it if the subject disappears.",
        "判斷標準" to "Threshold", "寬鬆（較吵）" to "Loose (noisy)", "嚴格" to "Strict",
        "超過幾秒沒聲音才剪" to "Cut silences longer than", "0.5 秒" to "0.5 s", "0.8 秒" to "0.8 s", "1.5 秒" to "1.5 s",
        "選片頭" to "Pick intro", "選片尾" to "Pick outro", "選浮水印圖" to "Pick logo", "浮水印位置" to "Logo position",
        "左上" to "Top left", "右上" to "Top right", "左下" to "Bottom left", "右下" to "Bottom right",
        "至少選一項。每個影片各輸出一個成品，浮水印只加在正片上。" to
            "Pick at least one. Each video gets its own output; the logo is only on the main part.",
        "說話的語言" to "Spoken language", "自動" to "Auto", "國語" to "Mandarin", "粵語" to "Cantonese", "英文" to "English",
        "日文" to "Japanese", "韓文" to "Korean", "中文字幕" to "Chinese text", "轉成台灣繁體" to "Traditional (TW)",
        "不轉換" to "Keep as is",
        "在手機上辨識，聲音不會上傳。第一次要下載語音模型（約 163 MB，建議用 Wi-Fi）。長影片會跑很久、手機會發熱，建議邊充電邊跑。" to
            "Runs on the phone; audio is not uploaded. The first run downloads a 163 MB model (use Wi-Fi). Long videos take a while and warm the phone; keep it charging.",
        "選字幕檔" to "Pick subtitle file", "字的大小" to "Text size", "小" to "Small", "大" to "Large", "顏色" to "Colour",
        "黃色" to "Yellow", "樣式" to "Style", "半透明底" to "Shaded box", "黑色外框" to "Outline", "位置" to "Position",
        "下方" to "Bottom", "上方" to "Top", "翻譯成" to "Translate to", "繁體中文" to "Traditional Chinese",
        "簡體中文" to "Simplified Chinese", "排版" to "Layout", "只有譯文" to "Translation only",
        "雙語（譯文在上）" to "Both (translation on top)", "雙語（譯文在下）" to "Both (translation below)",
        "使用 Google 翻譯，需要網路；字幕文字會傳到 Google。" to "Uses Google Translate (online); subtitle text is sent to Google.",
        "章節間隔" to "Chapter length", "2 分鐘" to "2 min", "3 分鐘" to "3 min", "5 分鐘" to "5 min",
        "在手機上挑出重點句，並產生可貼到 YouTube 的章節。" to "Picks key sentences on the phone and writes YouTube chapters.",
        "已加入工作清單" to "Added to the list", "開始" to "Start",
        // 字幕編輯器
        "這個檔案沒有讀到字幕（支援 .srt／.vtt）" to "No subtitles found (.srt / .vtt)", "已儲存" to "Saved", "另存" to "Save as",
        "有時間格式不對（例 00:01:23,500），請先改好" to "Fix the time format first (e.g. 00:01:23,500)",
        "整體位移秒數（可負）" to "Shift all (seconds, may be negative)", "請輸入數字，例如 1.5 或 -2" to "Enter a number, e.g. 1.5 or -2",
        "套用" to "Apply", "尚未儲存" to "Not saved", "字幕改過但還沒儲存，確定要關閉嗎？" to "You have unsaved changes. Close anyway?",
        "不儲存，關閉" to "Discard and close", "繼續編輯" to "Keep editing",
        // 訂閱
        "頻道或播放清單網址" to "Channel or playlist link", "也下載最近" to "Also download latest", "不下載" to "None",
        "1 部" to "1", "3 部" to "3", "訂閱" to "Subscribe", "立即檢查" to "Check now",
        "還沒有訂閱任何頻道。" to "No subscriptions yet.", "請貼上頻道或播放清單的網址" to "Paste a channel or playlist link",
        "已經訂閱過了" to "Already subscribed", "檢查中…" to "Checking…", "沒有新影片" to "No new videos",
        "尚未檢查" to "Not checked yet", "讀不到影片清單" to "Could not read the video list",
        "打開 App 和背景定時（約每 6 小時）會檢查有沒有新影片，有的話自動下載並通知。剛訂閱時只記下現有的影片。下載格式用訂閱當時主畫面選的格式。" to
            "Checked when you open the app and in the background (about every 6 hours); new videos are downloaded and you get a notification. Existing videos are only remembered. Uses the format selected when you subscribed.",
        "辨識模型" to "Model", "● 已下載" to "● Downloaded", "● 未下載" to "● Not downloaded", "刪除模型" to "Delete model",
        "下載模型" to "Download model", "開始下載模型，完成後再按一次「轉字幕」" to "Downloading the model. Tap Transcribe again when done.",
        "大模型很吃記憶體，手機上可能很慢或跑到一半被系統關掉。" to "Large models use a lot of memory; they may be slow or get killed.",
        "翻譯成英文字幕" to "Translate to English", "提示詞（人名、專有名詞，用逗號分開）" to "Hints (names and terms, comma separated)",
        "在手機上辨識，聲音不會上傳。下載模型建議用 Wi-Fi；長影片會跑很久、手機會發熱，建議邊充電邊跑。" to
            "Runs on the phone; audio is not uploaded. Download models on Wi-Fi. Long videos take a while; keep the phone charging.",
        "中文快又準，大陸口音／粵語" to "Fast and accurate Chinese, Cantonese", "台灣口音、中英夾雜" to "Taiwan accent, code-switching",
        "最準、支援方言，較慢" to "Most accurate, dialects, slower", "多國語言" to "Multilingual", "較慢" to "Slower",
        "準確度較低" to "Less accurate", "只適合測試" to "Testing only", "下載靜音偵測模型…" to "Downloading voice detector…",
        "Whisper 標準" to "Whisper Standard", "Whisper 高準確" to "Whisper Accurate", "Whisper 中" to "Whisper Medium",
        "Whisper 小" to "Whisper Small", "Whisper 快速" to "Whisper Base", "Whisper 最快" to "Whisper Tiny",
        "背景檢查" to "Background check", "僅 Wi-Fi" to "Wi-Fi only", "任何網路" to "Any network", "不檢查" to "Off",
        "要在背景自動下載，請把本 App 的省電策略設成「無限制」並允許自啟動；否則只會通知，點通知後才下載。" to
            "For background downloads set this app's battery policy to No restrictions and allow Autostart; otherwise you only get a notification and it downloads after you tap it.",
        "點一下開始下載" to "tap to download", "開始下載" to "downloading", "讀取抖音…" to "Reading Douyin…",
    )
}
