"""直播錄影（NAS 網頁版）：用 yt-dlp 偵測開播、錄影。

  python live_rec.py check <網址>        → 印出一行 JSON：{"live": true/false, "host": ..., "title": ..., "msg": ...}
  python live_rec.py record <規格.json>  → 錄到直播結束；進度用 @@PROGRESS，完成用 @@OUTPUT

檔名格式和 bililive-go 一樣：<資料夾>/<主播>/[YYYY-MM-DD HH-MM-SS][主播][標題].ts
這樣錄影資料夾的「自動合併、上傳 YouTube」也能用。
"""
import json
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def ytdlp():
    return [sys.executable, os.environ["YTDLP"], "--js-runtimes",
            os.environ.get("JS_RUNTIMES") or "deno", "--no-cache-dir", "--no-colors", "--encoding", "utf-8"]


def clean(s, n=80):
    s = re.sub(r'[\\/:*?"<>|\[\]\r\n\t]+', " ", s or "").strip()
    return s[:n].strip() or "直播"


def check(url):
    try:
        r = subprocess.run(ytdlp() + ["--skip-download", "--no-warnings", "--no-playlist",
                                      "--print", "%(is_live)s\t%(uploader,channel|)s\t%(title|)s", url],
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
    except subprocess.TimeoutExpired:
        return {"live": False, "msg": "檢查逾時"}
    out = (r.stdout or "").strip().splitlines()
    if r.returncode == 0 and out:
        live, host, title = (out[-1].split("\t") + ["", "", ""])[:3]
        is_live = live == "True"
        return {"live": is_live, "host": host, "title": title, "msg": "直播中" if is_live else "沒有在直播"}
    err = (r.stderr or "").strip().splitlines()
    last = err[-1] if err else f"代碼 {r.returncode}"
    if re.search(r"not currently live|is offline|not live|未开播|未開播", last, re.I):
        return {"live": False, "msg": "沒有在直播"}
    if re.search(r"does not exist|not found|404", last, re.I):
        return {"live": False, "msg": "找不到這個頻道，請確認網址"}
    return {"live": False, "msg": "檢查失敗：" + last.replace("ERROR: ", "")[:200]}


def record(spec):
    url, out_dir = spec["url"], spec["out"]
    host = clean(spec.get("host") or "直播主")
    title = clean(spec.get("title") or "直播")
    folder = os.path.join(out_dir, host)
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"[{time.strftime('%Y-%m-%d %H-%M-%S')}][{host}][{title}].ts")
    print(f"【直播錄影】{host}：{spec.get('title') or ''}", flush=True)
    print(f"存到：{path}", flush=True)
    cmd = ytdlp() + ["--no-playlist", "--newline", "--no-part", "--hls-use-mpegts", "--no-mtime",
                     "--retries", "10", "--fragment-retries", "20", "-f", spec.get("fmt") or "best",
                     "--ffmpeg-location", os.environ.get("FFMPEG", "ffmpeg"), "-o", path, url]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", bufsize=1)
    t0 = time.time()
    state = {"stop": False}

    def ticker():                                   # 每 5 秒回報已錄大小、速度、時間
        last_b, last_t = 0, time.time()
        while not state["stop"]:
            time.sleep(5)
            try:
                b = os.path.getsize(path)
            except OSError:
                b = 0
            now = time.time()
            speed = (b - last_b) / (now - last_t) if now > last_t else 0
            last_b, last_t = b, now
            print(f"@@PROGRESS -1 {b} {speed:.0f} -1 - {now - t0:.0f}", flush=True)
            stop = os.environ.get("VT_CANCEL")
            if stop and os.path.exists(stop):
                proc.terminate()
                return

    threading.Thread(target=ticker, daemon=True).start()
    for line in proc.stdout:
        line = line.rstrip()
        if (not line or re.match(r"\[download\]\s+[\d.]+\w*B at", line) or "Opening '" in line
                or re.match(r"\s*(frame|size)=", line) or line.startswith("[hls @")):
            continue                                # 每秒一行的進度不寫進紀錄（卡片上已經有）
        print(line, flush=True)
    rc = proc.wait()
    state["stop"] = True
    used = time.time() - t0
    size = os.path.getsize(path) if os.path.isfile(path) else 0
    if size > 0:
        h, m = int(used // 3600), int(used % 3600 // 60)
        print(f"✔ 直播結束，錄影完成：{h} 小時 {m} 分，{size / 1048576:.0f} MB", flush=True)
        print(f"@@OUTPUT {path}", flush=True)
        return 0
    print(f"✘ 沒有錄到內容（代碼 {rc}）", flush=True)
    return 1


if __name__ == "__main__":
    if sys.argv[1] == "check":
        print(json.dumps(check(sys.argv[2]), ensure_ascii=False), flush=True)
    else:
        sys.exit(record(json.load(open(sys.argv[2], encoding="utf-8"))))
