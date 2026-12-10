# 奇奇828 影片工具 VideoTool

最新版本：**2026-12-10 18:45**

[📖 使用說明（圖解）](https://4chi828.github.io/VideoTool/guide/index.html)　[📋 更新紀錄](https://4chi828.github.io/VideoTool/changelog.html)

## 程式畫面

| 合併影片 | 語音轉字幕 |
|---|---|
| ![合併影片](screenshots/merge.png) | ![語音轉字幕](screenshots/subs.png) |

| 下載影片 | 字幕編輯器 |
|---|---|
| ![下載影片](screenshots/download.png) | ![字幕編輯器](screenshots/sub_editor.png) |

| 更多功能 | 使用說明 |
|---|---|
| ![更多功能](screenshots/tools.png) | ![使用說明](screenshots/help.png) |

| 上傳影片 |
|---|
| ![上傳影片](screenshots/upload.png) |

### NAS 網頁版畫面

| 合併影片（確認順序、長度） | 自動上傳（每個資料夾各自設定） |
|---|---|
| ![NAS 合併](screenshots/nas_merge.png) | ![NAS 上傳](screenshots/nas_upload.png) |

## 下載

### 第一次安裝（完整程式）

1. 按這裡下載：**[下載完整程式（ZIP，約 125 MB）](https://github.com/4CHI828/VideoTool/archive/refs/heads/main.zip)**
   （或按本頁上方綠色的「Code」→「Download ZIP」）
2. 解壓縮後，打開裡面的 **VideoTool** 資料夾，把整個資料夾搬到你想放的位置（例如 D:\VideoTool）。
3. 雙擊 **VideoTool.exe** 開啟。

> ffmpeg、whisper、sherpa 資料夾和 yt-dlp.exe、deno.exe 要和 VideoTool.exe 放在同一個資料夾。

### 已經安裝過

程式裡選「說明 → 檢查程式更新」會自動下載新版並替換（設定和語音模型都會保留）。
也可以只下載 [VideoTool.exe](VideoTool/VideoTool.exe) 覆蓋舊檔。

### 手機版（Android，測試中）
- 下載 [VideoTool.apk](https://github.com/4CHI828/VideoTool/releases/download/android/VideoTool.apk)（約 75 MB，Android 10 以上）
- 下載影片／MP3（YouTube、IG、FB、Threads、X、抖音、小紅書、TikTok、B 站），可以從其他 App「分享」直接下載
- 影片工具：壓縮、轉 MP3、剪輯、合併、直橫轉換、綠幕去背、剪掉靜音、批次片頭片尾（處理手機裡的檔案）
- 字幕：語音轉字幕（模型和電腦版相同，可選）、燒進畫面、翻譯、重點摘要與章節、字幕編輯
- 訂閱頻道（開 App 時檢查新影片）、深色模式、中文／英文介面

### NAS 網頁版（群暉 Docker，測試中）
- 安裝說明：[nas/README.md](nas/README.md)，設定檔：[docker-compose.yml](nas/docker-compose.yml)
- 用瀏覽器打開 `http://NAS的IP:8828` 操作；之後有新版時網頁上方會提示，按「立即更新」就好

## 功能比較

| 功能 | 電腦版 | 手機版 | NAS 網頁版 |
|---|---|---|---|
| 合併／分割／壓縮 | ✅ | ✅ | ✅ |
| 合併順序確認 | ✅ | ✅（↑↓✕） | ✅ |
| 語音轉字幕、翻譯 | ✅ | ✅ | ✅ |
| 下載影片 | ✅ | ✅ | ✅ |
| 上傳 YouTube | ✅ | ✅ | ✅ |
| 自動上傳（監看資料夾） | ✅ | ✅ | ✅ |
| 每個資料夾各自的範本／隱私／標籤／播放清單 | ✅ | ✅ | ✅ |
| 同一場直播多片段合併後上傳 | ✅ | ✅ | ✅ |
| 太短的錄影不上傳、失敗自動重試 | ✅ | ✅ | ✅ |
| 上傳成功後移到「已上傳」、保留幾天後刪除 | ✅ | ✅ | ✅ |
| 上傳前自動產生字幕 | — | — | ✅ |
| 上傳順序（配合每日配額） | — | — | ✅ |
| Telegram／Webhook 通知 | — | — | ✅ |
| 磁碟空間不足警告 | — | — | ✅ |
| 重開機後工作自動接續 | — | — | ✅ |
| 設定匯出／匯入 | ✅ | — | ✅ |
| 訊息／工作紀錄匯出 | ✅ | — | ✅ |
| 分割預覽音量／靜音 | ✅ | — | — |

### 檔案說明

| 檔案 | 用途 |
|---|---|
| `VideoTool/` | 完整程式資料夾 |
| `VideoTool.exe`、`videotool.json` | 程式自動更新用 |
| `VideoTool_source.zip` | 原始碼 |

## 說明

```
奇奇828 影片工具 VideoTool

使用方式：
  1. 解壓縮整個資料夾（不要只拿出 VideoTool.exe）
  2. 雙擊 VideoTool.exe 開啟
  3. 可以直接把影片、圖片、音樂、字幕檔拖曳進視窗
  4. 程式裡的「使用說明」分頁（或按 F1）有完整說明，可以搜尋

功能：
  合併影片（可排序、轉場、無視錯誤模式）
  分割影片（操作方式參考 Bandicut）
  字幕：語音轉字幕、字幕編輯器（校對、改時間）、翻譯字幕、字幕燒進畫面、加入字幕軌
  下載：YouTube、Bilibili 等網站的影片或 MP3
  更多功能：轉檔、浮水印、GIF、錄螢幕…等 26 項
  壓縮：影片和音效檔可以一次丟很多個批次壓縮，列出壓縮前後大小
  完成後自動檢查輸出檔能否正常播放
  執行訊息區可以拖曳分隔線，或按「▲ 加大／▼ 縮小／最大化」調整大小，會自動記住
  選單「工具 → 檢查 ffmpeg 版本／更新」可以線上更新 ffmpeg
  工作排隊：執行中設定好下一個工作按「＋ 加入排隊」，會自動接著做
  完成提醒（聲音、工作列閃爍、通知）；「工具 → 全部完成後…」可以睡眠／休眠／關機（倒數 60 秒可取消）
  「工具 → 自我檢查」一次檢查所有元件；「說明 → 檢查程式更新」自動下載新版並替換

語音轉字幕（「字幕」分頁）：把影片或錄音裡的說話自動產生 SRT 字幕
  * 可以一次加入很多個影片或錄音檔（拖曳、加入檔案、加入資料夾），用同一組設定一個接一個轉；
    清單會顯示每個檔案的狀態和字幕句數，某個檔案失敗會跳過繼續轉下一個。
  * 在自己的電腦上辨識，聲音不會上傳到網路。
  * 先選「辨識模型」，再按旁邊的「下載模型」（只需要下載一次），辨識時不會自動下載。
    綠色「● 已下載」可以直接用，橘色「● 未下載」要先按下載。
  * 中文建議用 ★ 開頭的三個模型：
      ★ SenseVoice：速度最快、中文很準，適合大陸口音、粵語、直播（約 230 MB）
      ★ Breeze ASR 25：聯發科的模型，台灣口音、中英夾雜最好（1.1 GB）
      ★ Qwen3-ASR：最準、支援各地方言，但比較慢（約 1 GB）
    Whisper 系列適合英文、日文等其他語言，也能「翻譯成英文字幕」。
  * 模型管理：選單「工具 → 語音模型管理」或「辨識模型」旁的「管理…」，
    可以看到所有模型的狀態和佔用空間，並下載或刪除。
  * 模型存在 whisper\models；沒有寫入權限時改存到 %APPDATA%\VideoTool\models。
  * 辨識結果自動轉成台灣繁體中文與用語（例如：软件→軟體、视频→影片）。
  * 字幕檔預設和影片同名（例：旅行.mp4 → 旅行.srt），播放器會自動載入。
  * 完成後可以選擇直接加入字幕軌，或燒進畫面。
  * 「速度」預設為快速模式（Whisper／Breeze 約快 2~4 倍）；要最高準確度可改「最準確」。
  * 長影片會在說話停頓處切成好幾段，依 CPU 核心數和可用記憶體自動同時辨識，多核心電腦會快很多；
    有 NVIDIA 加速套件時，顯示卡和 CPU 會一起分工（顯示卡做完會幫 CPU 分擔最後幾段）。
  * NVIDIA 顯示卡加速：在「語音模型管理」下載「NVIDIA 顯示卡加速套件」（約 440 MB），
    之後用 Whisper／Breeze 模型會自動使用顯示卡；失敗時會自動改用 CPU。
  * 有人名、專有名詞時，把它們填在「提示詞」可以提高準確度（SenseVoice 不支援提示詞）。
  * 字幕編輯器：清單上按右鍵 →「編輯字幕」，邊看影片畫面邊改文字和時間，可整體位移、尋找取代、簡轉繁。
  * 翻譯字幕：外語字幕翻成繁體中文（台灣用語）或其他語言，可做雙語字幕（使用 Google 翻譯，需要網路）。

下載（「下載」分頁）：
  * 貼上 YouTube（含播放清單、Shorts）、Bilibili 等網站的網址，下載 MP3 或 MP4（或兩者）。
  * 已內建下載引擎 yt-dlp 2026.11.23 和 Deno（YouTube 需要），不用另外安裝；網站改版下載失敗時，按「安裝／更新下載引擎」更新。
  * 下載的檔名依網頁標題（YouTube 影片標題；Threads／Instagram／X 用貼文內文第一行）。
  * 可以設定音質、畫質、同時下載幾個，也可以開啟「自動監聽剪貼簿」。
  * 下載的 MP4 如果不是 H.264／AAC，會自動轉成大部分播放器都能播的格式（有 NVIDIA 顯示卡時用 NVENC）。
  * Threads（脆）影片・照片（無浮水印 HD／4K）、Instagram 影片・照片・Reels・限時動態・IGTV・公開帳號、
    X.com 影片・照片、Facebook 影片・照片：貼上貼文網址即可，一律下載原始最高畫質。
    Instagram 帳號網址（例：https://www.instagram.com/帳號/）會把貼文全部加入清單（未登入只能取得最新 12 則）。
  * 貼文有多張照片／影片時會跳出預覽，可以勾選要哪幾張或全部下載（可在設定取消挑選）。
  * 需要登入才能看的內容（限時動態、私人帳號、部分 Facebook）：用瀏覽器擴充功能匯出 cookies.txt，放在程式資料夾。
  * 可勾選「加入封面和標題資訊」（MP3 專輯封面）、「跳過已經下載過的」、「同時下載字幕」（中文自動轉繁體）。
  * 請只下載你有權利下載的內容。

分割影片快捷鍵：
  空白鍵 播放／暫停　← → 上一格／下一格　Ctrl+← → 上／下一個關鍵影格
  Shift+← → 倒退／快轉 5 秒　Alt+← → 倒退／快轉 10 秒　Home／End 開頭／結尾
  [ 設定開始　] 設定結束　Insert 或 + 新增片段　Delete 刪除片段　C 加切點

注意：
  * ffmpeg、whisper、sherpa 資料夾和 yt-dlp.exe、deno.exe 必須和 VideoTool.exe 放在一起。
  * 更新 ffmpeg 時舊版會備份在 ffmpeg_backup，可以隨時還原。
  * 若 Windows 顯示「Windows 已保護您的電腦」，請按「其他資訊」→「仍要執行」。
  * 防毒軟體誤判（找不到或無法執行 VideoTool.exe、yt-dlp.exe、whisper-cli.exe）：
    「Windows 安全性 → 病毒與威脅防護 → 保護歷程記錄」把項目「允許」或「還原」，
    再到「管理設定 → 排除項目 → 新增排除項目 → 資料夾」加入 VideoTool 資料夾。
    也可以把檔案送給微軟修正誤判：https://www.microsoft.com/en-us/wdsi/filesubmission
  * 錯誤紀錄：%APPDATA%\VideoTool\error_log.txt

ffmpeg 以 GPL 授權，授權條款見 ffmpeg\licenses。
whisper.cpp 以 MIT 授權，授權條款見 whisper\LICENSE-whisper.cpp.txt。
yt-dlp 為 Unlicense（公眾領域）、Deno 以 MIT 授權。
sherpa-onnx 以 Apache-2.0 授權、ONNX Runtime 與 Silero VAD 以 MIT 授權，條款見 sherpa 資料夾。

```
