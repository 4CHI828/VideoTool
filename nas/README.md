# 奇奇828 影片工具 NAS 網頁版（群暉）

把電腦版的功能裝在 NAS 上，用瀏覽器（電腦、手機都可以）打開操作，處理 NAS 資料夾裡的影片。

## 安裝（群暉 DSM 7，Container Manager）

1. 用 File Station 在 `docker` 共用資料夾裡建立 `videotool` 資料夾（放設定和工作紀錄）。
2. Container Manager →「專案」→「新增」：
   - 專案名稱：`videotool`
   - 路徑：選剛剛建立的 `docker/videotool`
   - 來源：「建立 docker-compose.yml」，貼上 [docker-compose.yml](docker-compose.yml) 的內容
   - 冒號左邊的資料夾改成你 NAS 上真的有的資料夾，要給影片工具用的資料夾都照格式加上去
3. 按「下一步」→「完成」，等它下載和啟動。
4. 用瀏覽器打開 `http://NAS的IP:8828`。

## 更新

- 程式更新：網頁上方出現「有新版本」時按「立即更新」。
- 下載引擎（yt-dlp）：每天自動更新，也可以在「⚙ 設定」手動更新。
- 很少數的情況（例如加入新的系統元件）需要更新映像檔：Container Manager →「專案」→ videotool →「動作」→「建置」（或「清除」後重新「建置」）。
