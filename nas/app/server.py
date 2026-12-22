"""
奇奇828 影片工具 NAS 網頁版：網頁伺服器＋工作排隊
（處理功能直接用電腦版的 video_tool.py／video_ops.py，下載用手機版的 engine.py）
"""
import gzip
import hashlib
import json
import mimetypes
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
import urllib.parse
import urllib.request
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP = Path(__file__).resolve().parent
CORE = APP / "core"
STATIC = APP / "static"
VERSION = (APP / "version.txt").read_text().strip()
DATA = Path(os.environ.get("VT_DATA", "/data"))
CONF = Path(os.environ.get("VT_CONFIG", "/config"))
PORT = int(os.environ.get("VT_PORT", "8828"))
CONF.mkdir(parents=True, exist_ok=True)
(CONF / "bin").mkdir(exist_ok=True)
os.environ.setdefault("VIDEOTOOL_HOME", str(CONF))
sys.path.insert(0, str(CORE))

import video_ops as vo  # noqa: E402
import video_tool as vt  # noqa: E402

RELEASE = "https://github.com/4CHI828/VideoTool/releases/download/nas/"
YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp"
EXT = {
    "video": {".mp4", ".mov", ".mkv", ".avi", ".webm", ".flv", ".m4v", ".ts", ".wmv", ".mpg", ".mpeg", ".3gp", ".mts"},
    "audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma"},
    "image": {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".heic"},
    "subtitle": {".srt", ".ass", ".ssa", ".vtt", ".txt"},
}
SKIP_OPS = {"screen_record", "camera_record"}          # 要用到電腦螢幕、鏡頭的功能


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ─────────── 設定 ───────────
SETTINGS = CONF / "settings.json"
_set_lock = threading.Lock()


def settings():
    try:
        return json.loads(SETTINGS.read_text("utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(**kw):
    with _set_lock:
        s = settings()
        s.update(kw)
        tmp = SETTINGS.with_suffix(".tmp")
        tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, SETTINGS)


_STATIC_CACHE = {}          # 網頁檔（原始, 壓縮後），檔案沒變就不用每次重新壓縮


def pw_hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()


def ytdlp_path():
    p = CONF / "bin" / "yt-dlp"
    return p if p.is_file() else Path(os.environ.get("YTDLP_BUILTIN", "/opt/yt-dlp"))


_ytv = {}


def ytdlp_version():
    """yt-dlp 版本；同一個檔案（修改時間沒變）只問一次，省掉每次開網頁要等 1~2 秒"""
    p = ytdlp_path()
    try:
        key = (str(p), os.path.getmtime(p))
    except OSError:
        key = None
    if key and _ytv.get("k") == key:
        return _ytv["v"]
    try:
        r = subprocess.run([sys.executable, str(p), "--version"], capture_output=True, text=True, timeout=30)
        v = r.stdout.strip() or "?"
    except Exception:
        return "?"
    if key and v != "?":
        _ytv.update(k=key, v=v)
    return v


def update_ytdlp():
    tmp = CONF / "bin" / "yt-dlp.new"
    req = urllib.request.Request(YTDLP_URL, headers={"User-Agent": "VideoTool-NAS"})
    with urllib.request.urlopen(req, timeout=120) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    if tmp.stat().st_size < 1_000_000:
        tmp.unlink()
        raise RuntimeError("下載的檔案不完整")
    os.replace(tmp, CONF / "bin" / "yt-dlp")
    save_settings(ytdlp_checked=time.time())
    return ytdlp_version()


# ─────────── 通知（Telegram／Webhook） ───────────
def notify_cfg():
    return settings().get("notify") or {}


# 各種通知預設開或關（使用者沒設定過時）：下載成功很頻繁，預設不通知
NOTIFY_DEFAULT = {"ok": True, "fail": True, "skip": False, "dl_ok": False, "dl_fail": True, "sub": True, "live": True}


def notify(text, kind="ok"):
    """事件通知：傳到 Telegram 或 Webhook（Discord、ntfy 等）。
    kind：ok／fail／skip（自動上傳）、dl_ok／dl_fail（下載）、sub（訂閱新影片）、live（直播錄影）、warn（一律通知）"""
    c = notify_cfg()
    if kind in NOTIFY_DEFAULT and not c.get("on_" + kind, NOTIFY_DEFAULT[kind]):
        return
    if not ((c.get("tg_token") and c.get("tg_chat")) or c.get("webhook")):
        return
    threading.Thread(target=_notify_send, args=(c, text), daemon=True).start()


def _notify_send(c, text):
    text = "【奇奇828 NAS】" + text
    try:
        if c.get("tg_token") and c.get("tg_chat"):
            data = urllib.parse.urlencode({"chat_id": c["tg_chat"], "text": text[:4000]}).encode()
            urllib.request.urlopen(urllib.request.Request(
                f"https://api.telegram.org/bot{c['tg_token']}/sendMessage", data=data), timeout=20).read()
        url = c.get("webhook") or ""
        if url:
            if "ntfy" in url:
                req = urllib.request.Request(url, data=text.encode("utf-8"), headers={"Title": "VideoTool"})
            else:
                body = json.dumps({"content": text, "text": text}, ensure_ascii=False).encode("utf-8")
                req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=20).read()
    except Exception as e:
        log("通知傳送失敗：", e)


# ─────────── 檔案路徑（只能存取 /data 底下） ───────────
def safe(path):
    p = Path(path or str(DATA))
    if not p.is_absolute():
        p = DATA / p
    p = Path(os.path.normpath(p))
    if p != DATA and DATA not in p.parents:
        raise PermissionError("只能存取 NAS 分享資料夾（/data）裡的檔案")
    return p


# ─────────── 工作 ───────────
JOBS = {}
ORDER = []
_jlock = threading.RLock()
_next = [1]
LISTENERS = []
_dirty = [False]


def summary(j):
    d = {k: v for k, v in j.items() if k not in ("logs", "spec") and not k.startswith("_")}
    d["now"] = time.time()          # 網頁用來算「已用時間」（NAS 和電腦的時鐘可能不一樣）
    d["tail"] = [x for x in j.get("logs", [])[-12:] if x.strip()][-6:]   # 卡片上顯示的最近 6 行訊息
    return d


def broadcast(ev, data):
    msg = f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
    for q in list(LISTENERS):
        try:
            q.put_nowait(msg)
        except queue.Full:
            pass


_hard = [False]          # 狀態改變（新增、完成、失敗…）要馬上存；只有進度變動就最多 20 秒存一次，少寫硬碟
_saved = [0.0]


def touch(j, force=False):
    _dirty[0] = True
    if force:
        _hard[0] = True
    now = time.time()
    if force or now - j.get("_sent", 0) > 0.4:
        j["_sent"] = now
        broadcast("job", summary(j))


def new_job(kind, title, spec):
    with _jlock:
        jid = _next[0]
        _next[0] += 1
        j = dict(id=jid, kind=kind, title=title, state="wait", status="等待中", pct=0, speed="", eta="",
                 created=time.time(), started=0, ended=0, outputs=[], logs=[], short="", detail="", spec=spec)
        JOBS[jid] = j
        ORDER.append(jid)
    touch(j, True)
    WAKE.set()
    return j


def add_log(j, text):
    if text.strip():
        text = time.strftime("[%H:%M:%S] ") + text          # 每行訊息加上時間
    j["logs"].append(text)
    if len(j["logs"]) > 600:
        del j["logs"][:100]
    broadcast("log", {"id": j["id"], "v": text})


def purge_old_jobs():
    """依設定的保留天數，自動清掉太久以前結束的工作記錄（0＝不自動清除）"""
    days = settings().get("job_keep_days", 30)
    if not days:
        return
    limit = time.time() - days * 86400
    with _jlock:
        for i in [i for i in ORDER if JOBS[i]["state"] in ("done", "fail", "cancel")
                  and 0 < (JOBS[i].get("ended") or JOBS[i].get("created") or 0) < limit]:
            JOBS.pop(i, None)
            ORDER.remove(i)
            broadcast("remove", {"id": i})
            _dirty[0] = True


def purge_done_files():
    """自動上傳的「已上傳」資料夾：超過保留天數的檔案自動刪除（0＝不刪）"""
    st = settings()
    days = st.get("done_keep_days", 0)
    if not days:
        return
    limit = time.time() - days * 86400
    for w in watch_list(st):
        if w["action"] != "upload":
            continue
        root = Path(w["dir"]) / "已上傳"
        if not root.is_dir():
            continue
        for f in list(root.rglob("*")):
            try:
                if f.is_file() and f.stat().st_mtime < limit:
                    f.unlink()
                    log("已上傳超過保留天數，已刪除：", str(f))
            except OSError:
                pass
        for d in sorted((x for x in root.rglob("*") if x.is_dir()), reverse=True):
            try:
                d.rmdir()                                   # 空資料夾順便清掉
            except OSError:
                pass


def save_jobs():
    tick = 0
    while True:
        time.sleep(3)
        tick += 1
        if tick % 1200 == 1:                      # 啟動時和之後每小時檢查一次
            try:
                purge_old_jobs()
                purge_done_files()
            except Exception:
                pass
        if not _dirty[0]:
            continue
        if not _hard[0] and time.time() - _saved[0] < 20:
            continue
        _dirty[0] = _hard[0] = False
        _saved[0] = time.time()
        with _jlock:
            keep = [JOBS[i] for i in ORDER[-300:]]
            data = [{k: v for k, v in j.items() if not k.startswith("_")} for j in keep]
        for d in data:
            d["logs"] = d["logs"][-200:]
        try:
            tmp = CONF / "jobs.tmp"
            tmp.write_text(json.dumps({"next": _next[0], "jobs": data}, ensure_ascii=False), "utf-8")
            os.replace(tmp, CONF / "jobs.json")
        except OSError:
            pass


def load_jobs():
    try:
        d = json.loads((CONF / "jobs.json").read_text("utf-8"))
    except (OSError, ValueError):
        return
    _next[0] = d.get("next", 1)
    for j in d.get("jobs", []):
        if j["state"] == "run":
            if j.get("kind") in ("download", "upload", "vt", "expand") and j.get("restarts", 0) < 2:
                # 伺服器重新啟動時被中斷的工作：自動重新開始（最多 2 次）
                j.update(state="wait", status="等待中（重新啟動後自動重跑）", pct=0, speed="", eta="",
                         restarts=j.get("restarts", 0) + 1, started=0)
                j.setdefault("logs", []).append(time.strftime("[%H:%M:%S] ") + "── NAS 重新啟動，這個工作自動重新開始 ──")
            else:
                j["state"], j["status"] = "fail", "✘ 伺服器重新啟動時中斷了"
                j["short"] = "中斷"
                j["detail"] = "NAS 網頁版重新啟動時這個工作還沒做完，請按「重試」。"
        JOBS[j["id"]] = j
        ORDER.append(j["id"])


WAKE = threading.Event()
RUNNING = {}            # id → Popen


def engine_env(cancel):
    env = dict(os.environ)
    env.update(YTDLP=str(ytdlp_path()), FFMPEG=vt.FFMPEG, FFPROBE=vt.FFPROBE, VT_HOME=str(CONF),
               VT_CANCEL=str(cancel), VIDEOTOOL_HOME=str(CONF), VT_PLATFORM="nas", PYTHONUNBUFFERED="1",
               PYTHONIOENCODING="utf-8", JS_RUNTIMES=os.environ.get("JS_RUNTIMES", "deno:/usr/local/bin/deno"),
               HW_ENC=os.environ.get("HW_ENC", "h264_qsv"))
    return env


def engine_events(args, timeout=120):
    """執行引擎的子指令（siteinfo、selftest…），回傳它輸出的事件清單"""
    r = subprocess.run([sys.executable, str(CORE / "engine.py")] + args, capture_output=True, env=engine_env(CONF / "tmp" / "none"),
                       timeout=timeout)
    evs = []
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        try:
            evs.append(json.loads(line))
        except ValueError:
            continue
    return evs


# 各網站「下載引擎自我測試」預設網址：只放長期穩定的官方影片；其他請在畫面上貼自己的公開網址
SELFTEST_DEFAULT = {"YouTube": "https://www.youtube.com/watch?v=jNQXAC9IVRw", "Bilibili": "", "Instagram": "", "Facebook": "",
                    "Threads": "", "X": "", "抖音": "", "小紅書": "", "TikTok": ""}
SELFTEST_FILE = CONF / "selftest.json"


def run_selftest(urls):
    """各網站各測一次（只讀取影片資訊，不下載），同時最多 4 個，結果存起來"""
    from concurrent.futures import ThreadPoolExecutor
    todo = [(k, v.strip()) for k, v in urls.items() if v and v.strip().startswith("http")]

    def one(kv):
        try:
            ev = next((e for e in engine_events(["selftest", kv[0], kv[1]], timeout=150) if e.get("ev") == "selftest"), None)
        except subprocess.TimeoutExpired:
            ev = None
        return ev or {"site": kv[0], "ok": False, "short": "測試逾時", "detail": "超過 150 秒沒有回應", "secs": 150}
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(one, todo))
    data = {"t": time.time(), "urls": urls, "results": res}
    SELFTEST_FILE.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    return data


def human_speed(bps):
    try:
        return vt.human_size(float(bps)) + "/s"
    except (TypeError, ValueError):
        return ""


_FRIENDLY = [
    ("quotaExceeded", "YouTube 今天的上傳額度用完了，額度重置後會自動再傳"),
    ("uploadLimitExceeded", "YouTube 今天的上傳數量到上限了，額度重置後會自動再傳"),
    ("invalid_grant", "YouTube 登入過期了，請到設定重新登入"),
    ("Sign in to confirm", "網站要求登入才能看，請到設定上傳 cookies.txt"),
    ("login required", "這個內容需要登入，請先上傳 cookies.txt"),
    ("Private video", "這是私人影片，需要有權限的帳號登入"),
    ("Your IP address is blocked", "網站擋住了這台機器的 IP：換網路或稍後再試；仍不行可匯入登入後的 cookies"),
    ("is blocked", "網站擋住了這台機器的 IP：換網路或稍後再試"),
    ("Unsupported URL", "不支援這個網址，請確認是影片頁的連結"),
    ("Requested format is not available", "找不到指定的畫質，請到設定換一個畫質"),
    ("HTTP Error 401", "需要登入（401），請上傳登入後的 cookies"),
    ("Video unavailable", "影片已被移除或無法觀看"),
    ("HTTP Error 403", "網站拒絕連線（403），可能要更新下載引擎或登入"),
    ("HTTP Error 404", "找不到這個網址（404），影片可能被刪除"),
    ("HTTP Error 429", "請求太頻繁被網站暫時擋住（429），稍後再試"),
    ("No space left", "硬碟空間不足，請清出空間"),
    ("Name or service not known", "網路連不上（DNS 失敗），請檢查 NAS 的網路"),
    ("timed out", "連線逾時，網路不穩，稍後會自動重試"),
    ("Connection reset", "連線被中斷，網路不穩，稍後會自動重試"),
    ("ffmpeg", "影片轉檔時出錯，檔案可能損壞"),
]


def update_err(e):
    """更新程式失敗時給使用者看的白話說明（原始訊息仍保留在後面，方便回報）"""
    raw = str(e)
    low = raw.lower()
    if "name resolution" in low or "name or service not known" in low or "nodename nor servname" in low:
        head = "NAS 連不到 GitHub（DNS 解析失敗）。請檢查 NAS 網路；或在 docker-compose 的 videotool 服務加上 dns 設定後重新建立容器"
    elif "timed out" in low or "timeout" in low:
        head = "連線 GitHub 逾時，請稍後再試"
    elif "404" in low or "not found" in low:
        head = "找不到更新檔（GitHub 上的發行版可能還沒完成）"
    elif "更新檔內容不對" in raw:
        head = "更新檔內容不對，已取消更新"
    else:
        head = "更新失敗"
    return f"{head}（原始訊息：{raw[:200]}）"


def friendly_err(msg):
    low = (msg or "").lower()
    for k, v in _FRIENDLY:
        if k.lower() in low:
            return v
    return ""


def fmt_eta(sec):
    try:
        sec = int(float(sec))
    except (TypeError, ValueError):
        return ""
    if sec <= 0:
        return ""
    return f"{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}" if sec >= 3600 else f"{sec // 60}:{sec % 60:02d}"


def run_job(j):
    cancel = CONF / "tmp" / f"cancel_{j['id']}"
    cancel.parent.mkdir(exist_ok=True)
    cancel.unlink(missing_ok=True)
    j["_cancel"] = str(cancel)
    sp = j["spec"]
    env = engine_env(cancel)
    err = {}
    try:
        if j["kind"] == "download":
            spec_file = CONF / "tmp" / f"job_{j['id']}.json"
            spec_file.write_text(json.dumps(sp, ensure_ascii=False), "utf-8")
            cmd = [sys.executable, str(CORE / "engine.py"), "download", str(spec_file)]
        elif j["kind"] == "record":
            spec_file = CONF / "tmp" / f"job_{j['id']}.json"
            spec_file.write_text(json.dumps(sp, ensure_ascii=False), "utf-8")
            cmd = [sys.executable, str(CORE / "live_rec.py"), "record", str(spec_file)]
        elif j["kind"] == "upload":
            spec_file = CONF / "tmp" / f"job_{j['id']}.json"
            spec_file.write_text(json.dumps(sp, ensure_ascii=False), "utf-8")
            env.update(VIDEOTOOL_PROGRESS="machine", VIDEOTOOL_STOPFILE=str(cancel))
            cmd = [sys.executable, str(CORE / "upload_job.py"), str(spec_file)]
        else:
            env.update(VIDEOTOOL_PROGRESS="machine", VIDEOTOOL_STOPFILE=str(cancel))
            cmd = [sys.executable, str(CORE / "video_tool.py")] + sp["args"]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                             env=env, cwd=str(CONF / "tmp"), start_new_session=True)
        RUNNING[j["id"]] = p
        for raw in p.stdout:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if not line.strip():
                continue
            if line.startswith("{") and j["kind"] == "download":
                try:
                    ev = json.loads(line)
                except ValueError:
                    add_log(j, line)
                    continue
                e = ev.get("ev")
                if e == "title":
                    j["title"] = ev.get("v") or j["title"]
                    touch(j, True)
                elif e == "status":
                    j["status"] = ev.get("v", "")
                    touch(j)
                elif e == "progress":
                    j["pct"] = round(float(ev.get("pct", 0)) * 100, 1)
                    j["speed"] = ev.get("speed", "")
                    touch(j)
                elif e == "log":
                    add_log(j, ev.get("v", ""))
                elif e == "file":
                    j["outputs"].append(ev.get("path"))
                    add_log(j, f"✔ 已存到 {ev.get('path')}")
                    touch(j, True)
                elif e == "error":
                    err = ev
                elif e == "cancelled":
                    err = {"cancelled": True}
                continue
            if line.startswith("@@QUOTA"):
                j["_quota"] = True
                continue
            if line.startswith("@@PHASE"):                   # 上傳工作目前做到哪（merge 合併／sub 字幕／up 上傳），排程用
                j["phase"] = line.split()[1] if len(line.split()) > 1 else ""
                WAKE.set()
                continue
            if line.startswith("@@PROGRESS"):
                f = line.split()
                if len(f) >= 5:
                    j["pct"] = float(f[1])
                    j["speed"] = human_speed(f[3]) if f[3] != "0" else ""
                    j["eta"] = fmt_eta(f[4])
                    j["eta_sec"] = max(float(f[4]), 0) if f[4].lstrip("-").replace(".", "").isdigit() else 0
                    j["mult"] = f[5] if len(f) >= 6 and f[5] != "-" else ""
                    j["status"] = "處理中…" if j["kind"] != "record" else f"● 錄影中　已錄 {vt.human_size(float(f[2]))}"
                    touch(j)
                continue
            if line.startswith("@@OUTPUT "):
                j["outputs"].append(line[9:].strip())
                touch(j, True)
                continue
            if line.startswith("@@CHECK "):
                parts = line.split(maxsplit=2)
                add_log(j, ("⚠ " if len(parts) > 1 and parts[1] == "warn" else "✔ ") + (parts[2] if len(parts) > 2 else ""))
                continue
            if line.startswith("@@"):
                continue
            if line.startswith("【") and j["status"] == "準備中…":
                j["status"] = line.strip("【】")
            if line.startswith("✔ YouTube 上傳完成"):
                yt_count_add()
            if "字幕上傳失敗" in line:
                j["_capfail"] = True
            if "完成" in line:                     # 上傳完成的網址：卡片上做成「點一下就複製」
                for u in re.findall(r"https?://[^\s，。）)]+", line):
                    if u not in j.setdefault("links", []):
                        j["links"].append(u)
                        touch(j, True)
            add_log(j, line)
        rc = p.wait()
    except Exception as e:
        rc, err = -1, {"short": "無法執行", "detail": str(e)}
    RUNNING.pop(j["id"], None)
    j["ended"] = time.time()
    if cancel.exists() or err.get("cancelled"):
        j["state"], j["status"] = "cancel", "已取消"
    elif err.get("short") or (rc != 0 and not j["outputs"]):
        j["state"] = "fail"
        if err.get("short"):
            j["short"], j["detail"] = err.get("short"), err.get("detail", "")
            if err.get("raw"):
                add_log(j, "原始訊息：" + err["raw"])
        else:
            tail = [x for x in j["logs"][-8:] if x.strip()]
            j["short"] = "處理失敗"
            j["detail"] = tail[-1] if tail else f"代碼 {rc}"
        fr = friendly_err(j.get("detail", "") + " " + " ".join(j["logs"][-12:]))
        if fr:
            j["detail"] = f"原因：{fr}\n（原始訊息：{j.get('detail', '')}）"
        j["status"] = "✘ " + j["short"]
    else:
        j["state"], j["pct"] = "done", 100
        used = fmt_eta(j["ended"] - j["started"]) or "0:01"
        n = len(j["outputs"])
        total_bytes, nfiles = 0, 0
        for o in j["outputs"]:
            try:
                if os.path.isfile(o):
                    total_bytes += os.path.getsize(o)
                    nfiles += 1
                elif os.path.isdir(o):            # 分割等工作輸出的是資料夾：算裡面這次新增的檔案
                    for f in Path(o).iterdir():
                        if f.is_file() and f.stat().st_mtime >= j["started"] - 1:
                            total_bytes += f.stat().st_size
                            nfiles += 1
            except OSError:
                pass
        n = nfiles or n
        dur = max(j["ended"] - j["started"], 0.001)
        avg = f"，平均磁碟速度 {human_speed(total_bytes / dur)}" if total_bytes >= 1 << 20 else ""
        j["status"] = (f"✔ 完成 {n} 個檔案" if n else "✔ 完成") + f"（用時 {used}{avg}）"
        add_log(j, f"耗時 {used}" + avg)
    if j["state"] == "fail" and j.pop("_quota", False):
        # YouTube 今天的額度用完：等額度重置後自動重試（不用手動按重試）
        j["retry_at"] = yt_next_reset()
        j["state"], j["pct"] = "wait", 0
        j["status"] = "⏳ YouTube 今天的上傳額度用完，" + time.strftime("%m/%d %H:%M", time.localtime(j["retry_at"])) + " 自動重試"
        add_log(j, j["status"])
    elif (j["kind"] == "upload" and j["spec"].get("watch_root") and j["state"] == "fail"
          and j.get("retries", 0) < 3 and not any(k in (j.get("detail", "") + j.get("status", "")) for k in ("登入", "憑證", "取消"))):
        # 非額度的失敗（網路中斷、逾時等）：10、20、30 分鐘後自動重試，最多 3 次
        j["retries"] = j.get("retries", 0) + 1
        j["retry_at"] = time.time() + 600 * j["retries"]
        j["state"], j["pct"] = "wait", 0
        j["status"] = f"⏳ 上傳失敗，{time.strftime('%H:%M', time.localtime(j['retry_at']))} 自動重試（第 {j['retries']}/3 次）"
        add_log(j, j["status"])
    elif j["kind"] == "upload" and (j["spec"].get("playlist_auto") or j["spec"].get("watch_root")):
        auto_hist_add(j)
    if j["kind"] == "download" and j["state"] == "done":
        try:
            dlhist_add(j)
        except Exception as e:
            log("下載紀錄寫入失敗：", e)
        notify(f"✔ 下載完成：{j['title']}\n{j['status']}", "dl_ok")
    elif j["kind"] == "download" and j["state"] == "fail":
        notify(f"✘ 下載失敗：{j['title']}\n{j.get('short', '')}：{(j.get('detail') or '')[:300]}", "dl_fail")
    elif j["kind"] == "record" and j["state"] in ("done", "fail"):
        notify((f"■ 直播錄影結束：{j['title']}\n{j['status']}" if j["state"] == "done"
                else f"✘ 直播錄影失敗：{j['title']}\n{j.get('short', '')}"), "live")
    j["speed"] = j["eta"] = ""
    cancel.unlink(missing_ok=True)
    touch(j, True)
    WAKE.set()


def expand_job(j):
    """播放清單／頻道 → 每部影片一個下載工作"""
    sp = j["spec"]
    env = engine_env(CONF / "tmp" / "none")
    r = subprocess.run([sys.executable, str(CORE / "engine.py"), "expand", sp["url"]], capture_output=True,
                       env=env, timeout=600)
    items, err = [], ""
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("ev") == "playlist":
            items = ev.get("items") or []
            j["title"] = f"播放清單：{ev.get('title') or sp['url']}"
        elif ev.get("ev") == "error":
            err = f"{ev.get('short')}：{ev.get('detail')}"
    for it in items:
        new_job("download", it.get("title") or it["url"], dict(sp, url=it["url"]))
    j["ended"] = time.time()
    if items:
        j["state"], j["status"], j["pct"] = "done", f"✔ 加入 {len(items)} 部影片", 100
    else:
        j["state"], j["short"] = "fail", "讀不到播放清單"
        j["detail"] = err or "播放清單裡沒有影片"
        j["status"] = "✘ " + j["short"]
    touch(j, True)


_disk_warned = [0.0]


def disk_info():
    try:
        u = shutil.disk_usage(DATA)
        return {"free": u.free, "total": u.total, "min": int(float(settings().get("disk_min_gb", 2)) * 2 ** 30)}
    except OSError:
        return {"free": 0, "total": 0, "min": 0}


def disk_low():
    d = disk_info()
    return d["min"] > 0 and 0 < d["free"] < d["min"]


def scheduler():
    while True:
        WAKE.wait(2)
        WAKE.clear()
        st = settings()
        maxdl = int(st.get("max_downloads", 3) or 3)
        with _jlock:
            running = [JOBS[i] for i in ORDER if JOBS[i]["state"] == "run"]
            waiting = [JOBS[i] for i in ORDER if JOBS[i]["state"] == "wait"]
        # 上傳排程：額度重置後要先傳最新的還是最舊的（設定在「上傳」分頁的自動上傳）；一次只傳一支
        ups = [j for j in waiting if j["kind"] == "upload"]
        if st.get("up_order") == "newest":
            ups.sort(key=lambda j: j.get("created", 0), reverse=True)
        waiting = [j for j in waiting if j["kind"] != "upload"] + ups
        low = disk_low()
        for j in waiting:
            if j.get("retry_at", 0) > time.time():
                continue                     # 等 YouTube 額度重置
            if low and j["kind"] in ("download", "vt", "expand"):
                # 硬碟快滿了：先不開始新的下載／轉檔，免得寫到一半失敗；清出空間後會自動繼續
                if j["status"] != "⚠ 磁碟空間不足，暫停中":
                    j["status"] = "⚠ 磁碟空間不足，暫停中"
                    touch(j, True)
                if time.time() - _disk_warned[0] > 3600:
                    _disk_warned[0] = time.time()
                    d = disk_info()
                    notify(f"⚠ NAS 磁碟空間不足：剩 {vt.human_size(d['free'])}（低於 {vt.human_size(d['min'])}），下載與轉檔已暫停", "warn")
                continue
            if j["kind"] == "download":
                if sum(1 for r in running if r["kind"] == "download") >= maxdl:
                    continue
            elif j["kind"] in ("expand", "record"):
                pass                                 # 直播錄影一開播就要錄，不排隊
            elif j["kind"] == "upload":
                # 字幕和上傳分開排隊：前一支還在轉字幕時，下一支就可以開始（最多同時 2 支；字幕、上傳各自一次只做一個）
                ru = [r for r in running if r["kind"] == "upload"]
                if ru and (len(ru) >= 2 or any(r.get("phase") != "sub" for r in ru)):
                    continue
                lim = int(st.get("yt_daily_limit", 6) or 0)
                inflight = sum(1 for r in ru if "yt" in (r["spec"].get("targets") or []))
                if lim and "yt" in (j["spec"].get("targets") or []) and _jload(STATS_FILE, {}).get(yt_day(), 0) + inflight >= lim:
                    j["retry_at"] = yt_next_reset()          # 今天已傳到上限：等 YouTube 額度重置後自動上傳，不浪費重試
                    j["status"] = f"⏳ 今天已上傳 {lim} 支（上限），" + time.strftime("%m/%d %H:%M", time.localtime(j["retry_at"])) + " 自動上傳"
                    touch(j, True)
                    continue
            elif any(r["kind"] == "vt" for r in running):
                continue                     # 轉檔很吃 CPU：一次做一個
            j["state"], j["status"], j["started"], j["pct"] = "run", "準備中…", time.time(), 0
            running.append(j)
            touch(j, True)
            threading.Thread(target=expand_job if j["kind"] == "expand" else run_job, args=(j,), daemon=True).start()


def cancel_job(j):
    if j["state"] == "wait":
        j["state"], j["status"] = "cancel", "已取消"
        touch(j, True)
        return
    if j["state"] != "run":
        return
    c = j.get("_cancel")
    if c:
        Path(c).write_text("1")
    j["status"] = "取消中…"
    touch(j, True)
    p = RUNNING.get(j["id"])

    def kill():
        time.sleep(8)
        if p and p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
    threading.Thread(target=kill, daemon=True).start()


# ─────────── 新增工作 ───────────
NAS_MODEL_OK = ("sense_voice", "qwen3")          # NAS 能用的辨識模型（Whisper／Breeze 要電腦版）


def nas_models():
    import whisper_engine as we
    return [k for k, v in we.MODELS.items() if v.get("kind") in NAS_MODEL_OK or v.get("engine") == "whisper"]


def models_status():
    import whisper_engine as we
    out = []
    for k in nas_models():
        p = we.find_model(k)
        size = 0
        if p:
            p = Path(p)
            size = p.stat().st_size if p.is_file() else sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
        out.append({"name": k, "installed": bool(p), "size": size, "mb": we.MODELS[k].get("mb", 0)})
    return out


def ops_spec():
    out = []
    for key, s in vo.OPS.items():
        if key in SKIP_OPS or any(str(f["kind"]).startswith("device") for f in s["fields"]):
            continue
        fields = [{k: f[k] for k in ("key", "label", "kind", "default", "options", "hint", "show", "lo",
                                     "hi", "step")} for f in s["fields"]]
        for f in fields:
            if f["key"] == "model" and f["kind"] == "choice":
                ok = nas_models()
                f["options"] = [o for o in f["options"] if o in ok]
                if f["default"] not in ok:
                    f["default"] = ok[0]
                f["kind"] = "model"
                f["hint"] = "中文建議用 SenseVoice（快）或 Qwen3-ASR（最準，較慢）。Whisper／Breeze 只有電腦版能用"
        desc = s.get("desc", "").replace("在自己的電腦上辨識", "在 NAS 上辨識").replace("在你的電腦上", "在 NAS 上")
        out.append({"key": key, "cat": s["cat"], "name": s["name"], "desc": desc, "fields": fields})
    return out


def add_jobs(body):
    t = body.get("type")
    if t == "download":
        out = str(safe(body.get("out") or str(DATA)))
        made = []
        urls = body.get("urls") or []
        if not body.get("force") and not body.get("playlist") and not body.get("pick"):
            dups = dlhist_find(urls)
            if dups:                                   # 下載過的先不加，讓使用者確認要不要再下載一次
                body["_dups"] = dups
                urls = [u for u in urls if u not in dups]
        for u in urls:
            sp = {"url": u, "fmt": body.get("fmt", "mp4"), "vq": body.get("vq", "1080"), "aq": body.get("aq", "192"),
                  "out": out}
            if body.get("pick"):                     # 預覽時勾選的項目（只對單一網址）
                sp["pick"] = [int(i) for i in body["pick"]][:500]
            kind = "expand" if body.get("playlist") else "download"
            made.append(new_job(kind, u, sp)["id"])
        return made
    if t == "op":
        name = body["op"]
        spec = vo.OPS.get(name)
        if not spec:
            raise ValueError("沒有這個功能")
        params = body.get("params") or {}
        for f in spec["fields"]:
            v = params.get(f["key"])
            if f["kind"] in ("video", "image", "audio", "subtitle", "output", "outdir") and v:
                params[f["key"]] = str(safe(v))
            elif f["kind"] == "images" and v:
                params[f["key"]] = [str(safe(x)) for x in v]
        src = next((params[f["key"]] for f in spec["fields"] if f["kind"] in ("video", "audio", "image")
                    and params.get(f["key"])), "")
        title = f"{spec['name']}：{Path(src).name}" if src else spec["name"]
        return [new_job("vt", title, {"args": ["op", name, "--json", json.dumps(params, ensure_ascii=False)]})["id"]]
    if t == "merge":
        files = [str(safe(x)) for x in body.get("files") or []]
        if len(files) < 2:
            raise ValueError("至少要選兩個影片")
        args = ["merge"] + files
        mode = body.get("mode", "auto")
        if mode in ("fast", "reencode", "ignore-errors"):
            args.append("--" + mode)
        if body.get("output"):
            args += ["-o", str(safe(body["output"]))]
        if body.get("transition"):
            args += ["--transition", body["transition"], "--transition-duration", str(body.get("tdur") or 1)]
        for k in ("width", "height", "fps", "crf"):
            if body.get(k):
                args += ["--" + k, str(body[k])]
        j = new_job("vt", f"合併 {len(files)} 個影片：{Path(files[0]).name}", {"args": args})
        j["logs"].append(time.strftime("[%H:%M:%S] ") + "合併順序：")
        j["logs"] += [f"  {n}. {Path(f).name}" for n, f in enumerate(files, 1)]
        return [j["id"]]
    if t == "upload":
        files = body.get("files") or [body["file"]]
        targets = [x for x in (body.get("targets") or []) if x in ("yt", "drive", "bili")]
        if not targets:
            raise ValueError("請至少選一個上傳位置")
        ids = []
        for fpath in files:                                 # 多個檔案：每個檔案一個上傳工作
            src = str(safe(fpath))
            sp = {"path": src, "targets": targets, "size": _sizes([src]), "host": host_of(src),
                  "title": render_tpl(body.get("title") or "{檔名}", [src]),
                  "desc": render_tpl(body.get("desc") or "", [src], 5000),
                  "tags": body.get("tags") or "", "privacy": body.get("privacy") or "unlisted",
                  "playlist": body.get("playlist") or "", "tid": body.get("tid") or 21, "folder": body.get("folder") or "VideoTool",
                  "language": body.get("language", "zh-TW")}
            if body.get("subs") and "yt" in targets:          # 上傳前先產生字幕，產生完跟影片一起上傳
                sp["subs"] = True
                sp["sub_model"] = body.get("sub_model") or ""
            ids.append(new_job("upload", f"上傳 {Path(src).name} → {'、'.join({'yt': 'YouTube', 'drive': '雲端硬碟', 'bili': 'B 站'}[x] for x in targets)}", sp)["id"])
        return ids
    if t == "split":
        src = str(safe(body["file"]))
        how, val = body.get("how", "every"), (body.get("value") or "").replace("，", " ").replace(",", " ").split()
        if how not in ("every", "parts", "at", "clip", "delete", "lengths"):
            raise ValueError(f"不支援的分割方式：{how}")
        if not val and how != "parts":
            raise ValueError("請填寫分割的時間或長度")
        args = ["split", src]
        if how == "parts":
            args += ["--parts", str(int(body.get("value") or 2))]
        else:
            args += ["--" + how] + (val[:1] if how == "every" else val)
        if how == "clip" and body.get("merge"):
            args.append("--merge")
        if how == "lengths" and body.get("drop_rest"):
            args.append("--drop-rest")
        if body.get("accurate"):
            args.append("--accurate")
        if body.get("output"):
            args += ["-o", str(safe(body["output"]))]
        return [new_job("vt", f"分割：{Path(src).name}", {"args": args})["id"]]
    raise ValueError("不認識的工作類型")


# ─────────── 程式更新 ───────────
def latest_version():
    req = urllib.request.Request(RELEASE + "version.json", headers={"User-Agent": "VideoTool-NAS"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def update_app():
    info = latest_version()
    if info.get("version", "") <= VERSION:
        return False
    req = urllib.request.Request(RELEASE + "videotool-web-app.zip", headers={"User-Agent": "VideoTool-NAS"})
    tmp = CONF / "tmp" / "app.zip"
    with urllib.request.urlopen(req, timeout=300) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    new = CONF / "app.new"
    shutil.rmtree(new, ignore_errors=True)
    with zipfile.ZipFile(tmp) as z:
        z.extractall(new)
    root = new / "app" if (new / "app" / "server.py").is_file() else new
    if not (root / "server.py").is_file():
        raise RuntimeError("更新檔內容不對")
    shutil.rmtree(CONF / "app", ignore_errors=True)
    shutil.move(str(root), str(CONF / "app"))
    shutil.rmtree(new, ignore_errors=True)
    tmp.unlink(missing_ok=True)
    return True


# ─────────── HTTP ───────────
SESSIONS_FILE = CONF / "sessions.json"


def sessions():
    try:
        return set(json.loads(SESSIONS_FILE.read_text()))
    except (OSError, ValueError):
        return set()


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "VideoToolNAS"

    def log_message(self, fmt, *a):
        pass

    # ── 回應 ──
    def send(self, code, body=b"", ctype="application/json; charset=utf-8", headers=None, cache="no-store", gz=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        # 文字類回應壓縮後再傳（網頁、程式、JSON 大約只剩 1/4，外網用手機開比較快）
        if ("gzip" in (self.headers.get("Accept-Encoding") or "") and len(body) > 1400
                and (ctype.startswith(("text/", "application/json", "application/javascript", "image/svg")))):
            body = gz if gz is not None else gzip.compress(body, 6)
            headers = dict(headers or {}, **{"Content-Encoding": "gzip", "Vary": "Accept-Encoding"})
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def ok(self, data=None):
        self.send(200, {"ok": True, **(data or {})})

    def fail(self, msg, code=400):
        self.send(code, {"ok": False, "error": str(msg)})

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            return json.loads(raw.decode("utf-8")) if raw else {}
        except ValueError:
            return {}

    def authed(self):
        if not settings().get("pw_hash"):
            return True
        ck = self.headers.get("Cookie") or ""
        for part in ck.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "vt_s" and v in sessions():
                return True
        return False

    def parsed(self):
        u = urllib.parse.urlsplit(self.path)
        return u.path, {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}

    # ── 路由 ──
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path, q = self.parsed()
        try:
            if path == "/favicon.ico":
                return self.static("icons/favicon.ico")
            if path in ("/", "/index.html"):
                return self.static("index.html")
            if path.startswith("/static/"):
                return self.static(path[8:])
            if path == "/api/pthumb":                   # 預覽挑選的縮圖（只能讀預覽資料夾裡的 png）
                k, f = q.get("k", ""), q.get("f", "")
                if not re.fullmatch(r"[0-9a-f]{12}", k) or not re.fullmatch(r"\d{1,3}\.png", f):
                    return self.fail("參數不對", 400)
                return self.send_file(CONF / "preview" / k / f)
            if path == "/api/auth":
                return self.ok({"need": bool(settings().get("pw_hash")), "authed": self.authed()})
            if not self.authed():
                return self.fail("請先登入", 401)
            if path == "/api/info":
                return self.ok({"version": VERSION, "ops": ops_spec(), "cats": vo.CATS,
                                "transitions": list(getattr(vt, "TRANSITIONS", {}).keys()),
                                "data": str(DATA), "roots": sorted(p.name for p in DATA.iterdir() if p.is_dir())
                                if DATA.is_dir() else [], "settings": self.public_settings()})
            if path == "/api/fs":
                return self.list_dir(q)
            if path == "/api/sub/read":
                import whisper_engine as we
                f = safe(q.get("path"))
                raw = f.read_bytes()
                text = None
                for enc in ("utf-8-sig", "utf-16", "big5", "utf-8"):
                    try:
                        text = raw.decode(enc)
                        break
                    except UnicodeError:
                        continue
                if text is None:
                    return self.fail("無法讀取這個字幕檔的編碼", 400)
                cues = we.parse_srt_simple(text)
                return self.ok({"cues": [{"a": a, "b": b, "t": t} for a, b, t in cues]})
            if path == "/api/dlhist":
                kw = (q.get("q") or "").strip().lower()
                rows = []
                for e in dlhist_load():
                    if kw and kw not in (e.get("title", "") + " " + e.get("url", "") + " " + " ".join(e.get("files", []))).lower():
                        continue
                    rows.append(dict(e, exists=[os.path.exists(f) for f in e.get("files", [])[:20]]))
                    if len(rows) >= 300:
                        break
                return self.ok({"rows": rows, "total": len(dlhist_load())})
            if path == "/api/file":
                return self.send_file(safe(q.get("path")), q.get("dl") == "1")
            if path == "/api/models":
                import whisper_engine as we
                ms = models_status()
                return self.ok({"models": ms, "total": sum(m["size"] for m in ms), "folder": str(we.models_folder()),
                                "free": disk_info().get("free", 0) if isinstance(disk_info(), dict) else 0})
            if path == "/api/youtube/playlists":
                import uploaders as up
                try:
                    return self.ok({"playlists": [{"name": n, "id": i} for n, i in up.youtube_playlists()]})
                except Exception as e:
                    return self.fail(str(e), 400)
            if path == "/api/upload-status":
                import uploaders as up
                return self.ok({"yt": up.google_logged_in("yt"), "drive": up.google_logged_in("drive"),
                                "google_client": bool(up.google_client()), "bili": up.bili_logged_in(),
                                "bili_user": (up.bili_user() if up.bili_logged_in() else "")})
            if path == "/api/selftest":
                try:
                    d = json.loads(SELFTEST_FILE.read_text("utf-8"))
                except (OSError, ValueError):
                    d = {"t": 0, "urls": {}, "results": []}
                d["urls"] = {k: (d.get("urls") or {}).get(k) or v for k, v in SELFTEST_DEFAULT.items()}
                return self.ok(d)
            if path == "/api/upstats":
                rows = _upload_log_rows()
                mon = time.strftime("%Y-%m")
                def agg(rs):
                    hs = {}
                    for r in rs:
                        e = hs.setdefault(r.get("host") or "（未知）", {"ok": 0, "fail": 0, "size": 0})
                        if r["state"] == "done":
                            e["ok"] += 1; e["size"] += r.get("size", 0)
                        else:
                            e["fail"] += 1
                    return hs
                this = [r for r in rows if time.strftime("%Y-%m", time.localtime(r["t"])) == mon]
                week = [r for r in rows if r["t"] >= time.time() - 7 * 86400]
                reasons = {}
                for r in rows:
                    if r.get("state") != "done":
                        k = r.get("reason") or "（舊紀錄，無原因）"
                        reasons[k] = reasons.get(k, 0) + 1
                return self.ok({"month": mon, "this": agg(this), "week": agg(week), "all": agg(rows), "n_all": len(rows),
                                "reasons": reasons, "disk": disk_info()})
            if path == "/api/autoupload":
                st = settings()
                today = _jload(STATS_FILE, {}).get(yt_day(), 0)
                with _jlock:
                    retry = [{"id": JOBS[i]["id"], "title": JOBS[i]["title"], "at": JOBS[i]["retry_at"]}
                             for i in ORDER if JOBS[i]["state"] == "wait" and JOBS[i].get("retry_at")]
                return self.ok({"done_keep_days": st.get("done_keep_days", 0), "done_delete": bool(st.get("done_delete")), "up_thumb": bool(st.get("up_thumb")), "up_order": st.get("up_order", "oldest"),
                                "disk_min_gb": st.get("disk_min_gb", 2), "yt_today": today, "yt_limit": int(st.get("yt_daily_limit", 6) or 0), "watches": watch_list(st), "tpl": st.get("up_tpl") or {"title": "{檔名}", "desc": ""},
                                "pending": sorted(WATCH_PENDING.values(), key=lambda x: x["left"]),
                                "history": _jload(AUTO_HIST, [])[:20], "today": today, "retry": retry,
                                "reset_at": yt_next_reset(), "prev_today": _jload(STATS_FILE, {}).get(time.strftime("%Y-%m-%d", time.gmtime(time.time() - 8 * 3600 - 86400)), 0), "preview": render_tpl((st.get("up_tpl") or {}).get("title") or "{檔名}",
                                ["/data/recordings/抖音/静静在夏天/[2026-12-02 20-01-00][静静在夏天][真唱 进来可以加123].flv"])})
            if path == "/api/live":
                return self.ok({"live": [dict(c, recording=bool(live_recording(c["url"]))) for c in live_load()]})
            if path == "/api/subs":
                return self.ok({"subs": [{k: v for k, v in x.items() if k != "seen"} | {"seen_n": len(x.get("seen") or [])} for x in subs_load()]})
            if path == "/api/jobs":
                with _jlock:
                    fin = [i for i in ORDER if JOBS[i]["state"] not in ("run", "wait")][-100:]
                    keep = set(fin) | {i for i in ORDER if JOBS[i]["state"] in ("run", "wait")}
                    return self.ok({"jobs": [summary(JOBS[i]) for i in ORDER if i in keep]})
            if path.startswith("/api/jobs/"):
                j = JOBS.get(int(path.split("/")[3]))
                if not j:
                    return self.fail("找不到工作", 404)
                return self.ok({"job": {**summary(j), "logs": j["logs"]}})
            if path == "/api/disk":
                return self.ok(dict(disk_info(), low=disk_low()))
            if path == "/api/notify":
                c = dict(notify_cfg())
                for k, d in NOTIFY_DEFAULT.items():
                    c.setdefault("on_" + k, d)
                if c.get("tg_token"):
                    c["tg_token"] = "●●●●" + c["tg_token"][-4:]
                return self.ok({"cfg": c})
            if path == "/api/config/export":
                st = {k: v for k, v in settings().items() if k not in ("pw_hash", "salt")}
                body = json.dumps({"kind": "videotool-nas-config", "version": VERSION, "settings": st,
                                   "live": live_load(), "subs": subs_load()}, ensure_ascii=False, indent=1).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote("奇奇828-NAS設定-" + time.strftime("%Y%m%d") + ".json"))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/joblog":
                with _jlock:
                    jobs = [JOBS[i] for i in ORDER]
                if q.get("state"):
                    jobs = [j for j in jobs if j["state"] == q["state"]]
                lines = []
                for j in jobs:
                    t0 = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(j.get("created") or 0))
                    lines.append(f"===== #{j['id']} {j['title']}  [{j['state']}]  {t0} =====")
                    lines += j.get("logs", [])
                    lines.append("")
                body = "\n".join(lines).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote("工作記錄-" + time.strftime("%Y%m%d-%H%M") + ".txt"))
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/api/events":
                return self.events()
            if path == "/api/update":
                try:
                    info = latest_version()
                    return self.ok({"current": VERSION, "latest": info.get("version"), "notes": info.get("notes", ""),
                                    "newer": info.get("version", "") > VERSION})
                except Exception as e:
                    return self.fail(update_err(e))
            if path == "/api/ytdlp":
                return self.ok({"version": ytdlp_version()})
            return self.fail("找不到", 404)
        except PermissionError as e:
            return self.fail(e, 403)
        except FileNotFoundError:
            return self.fail("找不到檔案或資料夾", 404)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as e:
            log("GET 錯誤", path, e)
            return self.fail(e, 500)

    def do_POST(self):
        path, q = self.parsed()
        try:
            if path == "/api/login":
                b = self.body()
                s = settings()
                if not s.get("pw_hash") or pw_hash(b.get("password", ""), s.get("salt", "")) == s["pw_hash"]:
                    tok = secrets.token_urlsafe(24)
                    ss = sessions()
                    ss.add(tok)
                    SESSIONS_FILE.write_text(json.dumps(sorted(ss)[-50:]))
                    return self.send(200, {"ok": True}, headers={
                        "Set-Cookie": f"vt_s={tok}; Path=/; Max-Age=2592000; HttpOnly; SameSite=Lax"})
                time.sleep(1)
                return self.fail("密碼不對", 403)
            if not self.authed():
                return self.fail("請先登入", 401)
            if path == "/api/upload":
                return self.upload(q)
            b = self.body()
            if path == "/api/google/device":
                import uploaders as up
                return self.ok(up.google_device_start(b.get("part", "yt")))
            if path == "/api/google/device-poll":
                import uploaders as up
                state, msg = up.google_device_poll(b.get("part", "yt"))
                return self.ok({"state": state, "msg": msg})
            if path == "/api/google/start":
                import uploaders as up
                return self.ok({"url": up.google_web_start(b.get("part", "yt"))})
            if path == "/api/google/finish":
                import uploaders as up
                try:
                    up.google_web_finish(b.get("part", "yt"), b.get("url", ""))
                except Exception as e:
                    return self.fail(str(e), 400)
                return self.ok({})
            if path == "/api/google/logout":
                import uploaders as up
                up.google_logout() if b.get("part") in (None, "") else up._g_forget(b["part"])
                return self.ok({})
            if path == "/api/bili/qr":
                import uploaders as up
                url, code = up.bili_qr_start()
                _BILI_PENDING["code"] = code
                return self.ok({"svg": qr_svg(url)})
            if path == "/api/bili/poll":
                import uploaders as up
                if "code" not in _BILI_PENDING:
                    return self.ok({"state": "expired", "msg": "請先產生 QR Code"})
                state, msg = up.bili_qr_poll(_BILI_PENDING["code"])
                if state != "wait":
                    _BILI_PENDING.clear()
                return self.ok({"state": state, "msg": msg})
            if path == "/api/bili/logout":
                import uploaders as up
                up.bili_logout()
                return self.ok({})
            if path == "/api/sub/save":
                import whisper_engine as we
                f = safe(b["path"])
                if f.suffix.lower() != ".srt":
                    return self.fail("目前只能儲存 SRT 字幕檔", 400)
                cues = [(float(c["a"]), float(c["b"]), str(c["t"]).strip()) for c in b.get("cues", []) if str(c.get("t", "")).strip()]
                out = safe(b["out"]) if b.get("out") else f
                we.write_srt_simple(cues, out)
                return self.ok({"path": str(out), "n": len(cues)})
            if path == "/api/models/delete":
                import whisper_engine as we
                if b.get("name") not in nas_models():
                    return self.fail("沒有這個模型", 400)
                return self.ok({"freed": we.delete_model(b["name"])})
            if path == "/api/notify":
                old = notify_cfg()
                c = {"webhook": (b.get("webhook") or "").strip(), "tg_chat": (b.get("tg_chat") or "").strip(),
                     **{"on_" + k: bool(b.get("on_" + k, d)) for k, d in NOTIFY_DEFAULT.items()}}
                tok = (b.get("tg_token") or "").strip()
                c["tg_token"] = old.get("tg_token", "") if tok.startswith("●") else tok
                save_settings(notify=c)
                return self.ok()
            if path == "/api/notify/test":
                c = notify_cfg()
                if not ((c.get("tg_token") and c.get("tg_chat")) or c.get("webhook")):
                    return self.fail("請先填 Telegram 或 Webhook 並儲存", 400)
                _notify_send(c, "測試通知：設定成功 ✔")
                return self.ok()
            if path == "/api/config/import":
                try:
                    d = json.loads(b.get("text") or "")
                except ValueError:
                    return self.fail("這不是有效的設定檔", 400)
                if d.get("kind") != "videotool-nas-config":
                    return self.fail("這不是「奇奇828 NAS」匯出的設定檔", 400)
                st = {k: v for k, v in (d.get("settings") or {}).items() if k not in ("pw_hash", "salt")}
                save_settings(**st)                          # 登入密碼不會被覆蓋
                if isinstance(d.get("live"), list):
                    live_save(d["live"])
                if isinstance(d.get("subs"), list):
                    subs_save(d["subs"])
                return self.ok({"n": len(st)})
            if path == "/api/autoupload/preview":
                d = (b.get("dir") or "").strip()
                sample = None
                try:
                    root = safe(d) if d else None
                    if root and root.is_dir():
                        vids = [f for f in root.rglob("*") if f.is_file() and f.suffix.lower() in VIDEO_EXT
                                and "已上傳" not in f.parts and not f.stem.endswith("_合併")]
                        if vids:
                            sample = str(max(vids, key=lambda f: f.stat().st_mtime))
                except (PermissionError, OSError):
                    pass
                real = bool(sample)
                sample = sample or "/data/recordings/抖音/静静在夏天/[2026-12-02 20-01-00][静静在夏天][真唱 进来可以加123].flv"
                st = settings()
                tpl = st.get("up_tpl") or {}
                full_t = render_tpl(b.get("title") or tpl.get("title") or "{檔名}", [sample], 100000)
                title = render_tpl(b.get("title") or tpl.get("title") or "{檔名}", [sample])
                desc = render_tpl(b.get("desc") or tpl.get("desc") or "", [sample], 5000)
                warn = []
                if len(full_t) > 100:
                    warn.append(f"標題有 {len(full_t)} 字，YouTube 上限 100 字，超過的會被截掉")
                if len(b.get("desc") or tpl.get("desc") or "") > 5000:
                    warn.append("說明超過 5000 字，超過的會被截掉")
                left = max(0, (int(settings().get("yt_daily_limit", 6) or 6)) - _jload(STATS_FILE, {}).get(yt_day(), 0))
                if left == 0:
                    warn.append("YouTube 今天的上傳額度已用完，新的上傳會等額度重置後自動重試")
                return self.ok({"title": title, "desc": desc, "warn": warn, "real": real, "name": Path(sample).name})
            if path == "/api/autoupload/hist":                   # 移除自動上傳記錄：單筆（t＝時間）或全部
                h = _jload(AUTO_HIST, [])
                if b.get("act") == "clear":
                    h = []
                elif b.get("act") == "remove":
                    h = [x for x in h if abs(float(x.get("t", 0)) - float(b.get("t") or 0)) > 1e-6]
                else:
                    return self.fail("參數不對", 400)
                _jsave(AUTO_HIST, h)
                return self.ok({"left": len(h)})
            if path == "/api/autoupload/act":
                key = (b.get("folder") or "", b.get("hkey") or "")
                act = b.get("act")
                if act not in ("now", "skip", "want", "later", "later_cancel") or not key[0]:
                    return self.fail("參數不對", 400)
                safe(key[0])
                if act == "later":
                    at = float(b.get("at") or 0)
                    if not time.time() < at < time.time() + 14 * 86400:
                        return self.fail("時間要在現在到 14 天之內", 400)
                    WATCH_LATER[key] = at
                    later_save()
                    log("自動上傳：稍後上傳", key, time.strftime("%m-%d %H:%M", time.localtime(at)))
                else:
                    WATCH_FORCE[key] = act
                threading.Thread(target=watch_scan, daemon=True).start()
                return self.ok({})
            if path == "/api/live":
                try:
                    c = live_add(b)
                except ValueError as e:
                    return self.fail(str(e), 400)
                threading.Thread(target=live_check, args=(c,), daemon=True).start()
                return self.ok({"id": c["id"]})
            if path.startswith("/api/live/"):
                parts = path.split("/")
                cid, act = parts[3], (parts[4] if len(parts) > 4 else "")
                cur = next((x for x in live_load() if x["id"] == cid), None)
                if not cur:
                    return self.fail("找不到這個直播", 404)
                if act == "check":
                    threading.Thread(target=live_check, args=(cur,), daemon=True).start()
                elif act == "toggle":
                    live_update(cid, enabled=not cur.get("enabled", True))
                elif act == "delete":
                    with _live_lock:
                        live_save([x for x in live_load() if x["id"] != cid])
                return self.ok({})
            if path == "/api/subs":
                s = sub_add(b)
                threading.Thread(target=sub_check, args=(s,), daemon=True).start()
                return self.ok({"sub": s["id"]})
            if path.startswith("/api/subs/"):
                parts = path.split("/")
                sid, act = parts[3], (parts[4] if len(parts) > 4 else "")
                lst = subs_load()
                cur = next((x for x in lst if x["id"] == sid), None)
                if not cur:
                    return self.fail("找不到訂閱", 404)
                if act == "check":
                    threading.Thread(target=sub_check, args=(cur,), daemon=True).start()
                elif act == "toggle":
                    subs_update(sid, enabled=not cur.get("enabled", True))
                elif act == "delete":
                    subs_save([x for x in lst if x["id"] != sid])
                return self.ok({})
            if path == "/api/jobs":
                ids = add_jobs(b)
                return self.ok({"ids": ids, "dups": b.get("_dups") or {}})
            if path == "/api/dlhist/delete":
                with _dlh_lock:
                    h = dlhist_load()
                    n = len(h)
                    h = [] if b.get("all") else [e for e in h if e.get("id") != b.get("id")]
                    _jsave(DL_HIST, h)
                return self.ok({"deleted": n - len(h)})
            if path.startswith("/api/jobs/"):
                parts = path.split("/")
                j = JOBS.get(int(parts[3]))
                if not j:
                    return self.fail("找不到工作", 404)
                act = parts[4] if len(parts) > 4 else ""
                if act == "cancel":
                    cancel_job(j)
                elif act == "retry" and j["state"] in ("fail", "cancel", "done"):
                    j.update(state="wait", status="等待中", pct=0, speed="", eta="", outputs=[], short="", detail="",
                             started=0, ended=0)
                    j["logs"].append("── 重試 ──")
                    touch(j, True)
                    WAKE.set()
                elif act == "remove" and j["state"] != "run":
                    with _jlock:
                        JOBS.pop(j["id"], None)
                        ORDER.remove(j["id"])
                    _dirty[0] = True
                    broadcast("remove", {"id": j["id"]})
                return self.ok()
            if path == "/api/probe":
                out = []
                for x in (b.get("files") or [])[:200]:
                    try:
                        fp = safe(x)
                        st = fp.stat()
                        d = {"path": str(fp), "size": st.st_size, "mtime": st.st_mtime}
                        try:
                            i = vt.probe(fp)
                            d.update(dur=i["duration"], w=i["width"], h=i["height"], fps=i["fps"], vcodec=i["vcodec"],
                                     acodec=i["acodec"] or "")
                        except SystemExit:
                            d["err"] = "讀不到影片資訊（檔案可能損壞）"
                    except (OSError, PermissionError) as e:
                        d = {"path": str(x), "err": str(e)}
                    out.append(d)
                return self.ok({"files": out})
            if path == "/api/jobs-clear":
                scope = b.get("scope") or "finished"           # finished 完成+失敗+取消｜done｜fail｜all（不含進行中）
                states = {"finished": ("done", "fail", "cancel"), "done": ("done",), "fail": ("fail", "cancel"),
                          "all": ("done", "fail", "cancel")}.get(scope, ("done", "fail", "cancel"))
                n = 0
                with _jlock:
                    for i in [i for i in ORDER if JOBS[i]["state"] in states]:
                        JOBS.pop(i, None)
                        ORDER.remove(i)
                        broadcast("remove", {"id": i})
                        n += 1
                _dirty[0] = True
                return self.ok({"removed": n})
            if path == "/api/mkdir":
                p = safe(b.get("path"))
                p.mkdir(parents=True, exist_ok=True)
                return self.ok({"path": str(p)})
            if path == "/api/delete":
                p = safe(b.get("path"))
                if p == DATA or p.parent == DATA:
                    return self.fail("不能刪除分享資料夾本身")
                if p.is_dir():
                    p.rmdir()
                else:
                    p.unlink()
                return self.ok()
            if path == "/api/settings":
                kw = {}
                if "password" in b:
                    if b["password"]:
                        salt = secrets.token_hex(8)
                        kw.update(salt=salt, pw_hash=pw_hash(b["password"], salt))
                    else:
                        kw.update(pw_hash="", salt="")
                if "max_downloads" in b:
                    kw["max_downloads"] = max(1, min(8, int(b["max_downloads"])))
                if b.get("up_order") in ("oldest", "newest"):
                    kw["up_order"] = b["up_order"]
                if "yt_daily_limit" in b:
                    kw["yt_daily_limit"] = max(0, min(50, int(b["yt_daily_limit"] or 0)))
                if "disk_min_gb" in b:
                    kw["disk_min_gb"] = max(0.0, min(500.0, float(b["disk_min_gb"] or 0)))
                if "done_keep_days" in b:
                    kw["done_keep_days"] = max(0, min(3650, int(b["done_keep_days"] or 0)))
                if "up_thumb" in b:
                    kw["up_thumb"] = bool(b["up_thumb"])
                if "done_delete" in b:
                    kw["done_delete"] = bool(b["done_delete"])
                if "job_keep_days" in b:
                    kw["job_keep_days"] = max(0, min(3650, int(b["job_keep_days"] or 0)))
                base_n = None
                if "watches" in b:
                    old_ws = {(str(Path(w["dir"])), w["action"]) for w in watch_list()}
                    ws, base_n = [], 0
                    for w in b["watches"] or []:
                        d = (w.get("dir") or "").strip()
                        act = w.get("action") if w.get("action") in ("split", "upload") else ""
                        if not d or not act:
                            continue
                        d = str(safe(d))                  # 只能是 DATA 資料夾裡的路徑
                        ent = {"dir": d, "action": act, "min": max(1, min(600, int(w.get("min") or 30))),
                               "gap": max(1, min(720, int(w.get("gap") or 30)))}
                        if (w.get("title") or "").strip():          # 這個資料夾自己的範本（留空＝用共用範本）
                            ent["title"] = w["title"].strip()[:200]
                        if (w.get("desc") or "").strip():
                            ent["desc"] = w["desc"][:5000]
                        if w.get("privacy") in ("public", "unlisted", "private"):
                            ent["privacy"] = w["privacy"]
                        if (w.get("tags") or "").strip():
                            ent["tags"] = w["tags"].strip()[:400]
                        if (w.get("playlist") or "").strip():       # 指定播放清單（空白＝依主播名稱自動對應）
                            ent["playlist"] = w["playlist"].strip()[:150]
                        if w.get("subs"):
                            ent["subs"] = True
                        if w.get("sub_model") in nas_models():       # 字幕用的模型（空白＝SenseVoice）
                            ent["sub_model"] = w["sub_model"]
                        ent["minlen"] = max(0, min(600, int(w.get("minlen") if w.get("minlen") not in (None, "") else 3)))
                        ent["manual"] = bool(w.get("manual"))
                        wn = (w.get("window") or "").strip()
                        if re.fullmatch(r"\d{1,2}:\d{2}\s*-\s*\d{1,2}:\d{2}", wn):
                            ent["window"] = wn.replace(" ", "")
                        ws.append(ent)
                        if (d, act) not in old_ws:        # 新加的資料夾：現有錄影當作已處理，只處理之後新錄的
                            base_n += watch_baseline(d)
                    kw["watches"] = ws
                if "up_tpl" in b:
                    t = b["up_tpl"] or {}
                    kw["up_tpl"] = {"title": (t.get("title") or "")[:200], "desc": (t.get("desc") or "")[:5000]}
                save_settings(**kw)
                return self.ok({"settings": self.public_settings(), "baseline": base_n})
            if path == "/api/google/client":
                import uploaders as up
                txt = b.get("text", "")
                target = CONF / "tmp" / "google_client_upload.json"
                if not txt:
                    (up.conf_dir() / up._G_CLIENT).unlink(missing_ok=True)
                    return self.ok({})
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(txt, "utf-8")
                    up.set_google_client(target)
                except Exception as e:
                    return self.fail("憑證檔不對：" + str(e), 400)
                finally:
                    target.unlink(missing_ok=True)
                return self.ok({})
            if path == "/api/cookies":
                txt = b.get("text", "")
                if txt and "\t" not in txt:
                    return self.fail("這不是 cookies.txt（Netscape 格式）的內容")
                if txt:
                    (CONF / "cookies.txt").write_text(txt, "utf-8")
                else:
                    (CONF / "cookies.txt").unlink(missing_ok=True)
                return self.ok({"settings": self.public_settings()})
            if path == "/api/preview":
                u = str(b.get("url") or "").strip()
                if not u.startswith("http"):
                    raise ValueError("請貼一個網址")
                ev = next((e for e in engine_events(["preview", u], timeout=150) if e.get("ev") == "preview"), None)
                if not ev:
                    raise ValueError("預覽失敗，請直接按下載")
                if not ev.get("ok"):
                    return self.fail(ev.get("msg") or "這個網址不能預覽")
                ev.pop("dir", None)
                ev.pop("ok", None)
                return self.ok(ev)
            if path == "/api/siteinfo":
                us = [u for u in (b.get("urls") or []) if isinstance(u, str)][:50]
                ev = next((e for e in engine_events(["siteinfo"] + us, timeout=60) if e.get("ev") == "siteinfo"), {})
                return self.ok({"items": ev.get("items", [])})
            if path == "/api/selftest":
                urls = {k: str((b.get("urls") or {}).get(k, "")) for k in SELFTEST_DEFAULT}
                return self.ok(run_selftest(urls))
            if path == "/api/upstats/delete":          # b 已在上面讀好，不能再讀一次（會是空的）
                if b.get("all"):
                    n = _log_delete(None)
                elif "host" in b:
                    n = _log_delete(str(b.get("host") or "（未知）"))
                else:
                    raise ValueError("請指定要刪除的主播或全部")
                log("刪除上傳紀錄", "全部" if b.get("all") else b.get("host"), n, "筆")
                return self.ok({"deleted": n})
            if path == "/api/ytdlp-update":
                return self.ok({"version": update_ytdlp()})
            if path == "/api/update":
                try:
                    updated = update_app()
                except Exception as e:
                    return self.fail(update_err(e))
                if not updated:
                    return self.ok({"updated": False})
                self.ok({"updated": True})
                threading.Thread(target=lambda: (time.sleep(1), os._exit(42)), daemon=True).start()
                return None
            return self.fail("找不到", 404)
        except PermissionError as e:
            return self.fail(e, 403)
        except (ValueError, KeyError) as e:
            return self.fail(e)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as e:
            log("POST 錯誤", path, e)
            return self.fail(e, 500)

    # ── 功能 ──
    def public_settings(self):
        s = settings()
        ck = CONF / "cookies.txt"
        return {"password": bool(s.get("pw_hash")), "max_downloads": s.get("max_downloads", 3),
                "job_keep_days": s.get("job_keep_days", 30), "disk_min_gb": s.get("disk_min_gb", 2),
                "watches": watch_list(s),
                "cookies": ck.is_file(), "cookies_sites": sorted({l.split("\t")[0].lstrip(".").split(".")[-2]
                                                                  for l in ck.read_text("utf-8", "replace").splitlines()
                                                                  if l.count("\t") >= 6 and not l.startswith("#")
                                                                  and l.split("\t")[0].count(".") >= 1})
                if ck.is_file() else []}

    def static(self, name):
        p = (STATIC / name).resolve()
        if STATIC not in p.parents or not p.is_file():
            return self.fail("找不到", 404)
        ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript"):
            ctype += "; charset=utf-8"
        st = p.stat()
        etag = f'"{int(st.st_mtime)}-{st.st_size}"'
        # 瀏覽器有同一版就回 304（不用重傳）；程式更新後檔案變了會自動拿新版
        if self.headers.get("If-None-Match") == etag:
            self.send_response(304)
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return
        key = (str(p), etag)
        if key not in _STATIC_CACHE:
            raw = p.read_bytes()
            _STATIC_CACHE.clear() if len(_STATIC_CACHE) > 40 else None
            _STATIC_CACHE[key] = (raw, gzip.compress(raw, 9))
        raw, gz = _STATIC_CACHE[key]
        return self.send(200, raw, ctype, {"ETag": etag}, cache="no-cache", gz=gz)

    def list_dir(self, q):
        p = safe(q.get("path"))
        kind = q.get("kind", "")
        exts = set().union(*[EXT.get(k, set()) for k in kind.split(",") if k]) if kind else None
        dirs, files = [], []
        for c in sorted(p.iterdir(), key=lambda x: x.name.lower()):
            if c.name.startswith((".", "@", "#")):
                continue
            try:
                st = c.stat()
            except OSError:
                continue
            if c.is_dir():
                dirs.append({"name": c.name, "path": str(c)})
            elif exts is None or c.suffix.lower() in exts:
                files.append({"name": c.name, "path": str(c), "size": st.st_size, "mtime": st.st_mtime})
        return self.ok({"path": str(p), "root": str(DATA), "parent": str(p.parent) if p != DATA else "", "dirs": dirs, "files": files})

    def send_file(self, p, download=False):
        if not p.is_file():
            return self.fail("找不到檔案", 404)
        size = p.stat().st_size
        ctype = mimetypes.guess_type(str(p))[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        code = 200
        if rng and rng.startswith("bytes="):
            a, _, b = rng[6:].split(",")[0].partition("-")
            if a:
                start = int(a)
                end = int(b) if b else size - 1
            else:
                start = max(0, size - int(b))
            end = min(end, size - 1)
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        name = urllib.parse.quote(p.name)
        self.send_header("Content-Disposition", f"{'attachment' if download else 'inline'}; filename*=UTF-8''{name}")
        self.end_headers()
        if self.command == "HEAD":
            return None
        with open(p, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)
        return None

    def upload(self, q):
        folder = safe(q.get("dir"))
        name = Path(q.get("name") or "upload.bin").name
        if not folder.is_dir():
            return self.fail("資料夾不存在")
        dest = folder / name
        i = 1
        while dest.exists():
            dest = folder / f"{Path(name).stem} ({i}){Path(name).suffix}"
            i += 1
        left = int(self.headers.get("Content-Length") or 0)
        tmp = dest.with_name(dest.name + ".part")
        with open(tmp, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left > 0:
            tmp.unlink(missing_ok=True)
            return self.fail("上傳中斷了")
        os.replace(tmp, dest)
        return self.ok({"path": str(dest)})

    def events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        q = queue.Queue(maxsize=2000)
        LISTENERS.append(q)
        try:
            self.wfile.write(b"event: hello\ndata: {}\n\n")
            self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=15)
                except queue.Empty:
                    msg = b": ping\n\n"
                self.wfile.write(msg)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            LISTENERS.remove(q)
        self.close_connection = True
        return None


def auto_update_ytdlp():
    time.sleep(20)
    while True:
        if time.time() - settings().get("ytdlp_checked", 0) > 86400:
            try:
                log("下載引擎已更新到", update_ytdlp())
            except Exception as e:
                log("下載引擎更新失敗：", e)
        time.sleep(3600)


_BILI_PENDING = {}


def qr_svg(text):
    import qrcodegen
    qr = qrcodegen.QrCode.encode_text(text, qrcodegen.QrCode.Ecc.MEDIUM)
    n, b = qr.get_size(), 4
    rects = "".join(f'<rect x="{x + b}" y="{y + b}" width="1" height="1"/>'
                    for y in range(n) for x in range(n) if qr.get_module(x, y))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n + 2 * b} {n + 2 * b}" '
            f'shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/>'
            f'<g fill="#000">{rects}</g></svg>')


# ───────── 訂閱：定時檢查頻道／播放清單，有新影片就自動下載 ─────────
SUBS_FILE = CONF / "subs.json"
_subs_lock = threading.Lock()
_sub_busy = set()


def subs_load():
    try:
        return json.loads(SUBS_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return []


def subs_save(lst):
    with _subs_lock:
        tmp = SUBS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(lst, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, SUBS_FILE)


def subs_update(sid, **kw):
    with _subs_lock:
        lst = subs_load()
        for s in lst:
            if s["id"] == sid:
                s.update(kw)
        tmp = SUBS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(lst, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, SUBS_FILE)


def sub_check(s):
    """抓出清單裡的影片，沒看過的加入下載工作。第一次檢查時，只有勾「加入既有影片」才會下載舊影片。"""
    if s["id"] in _sub_busy:
        return
    _sub_busy.add(s["id"])
    try:
        env = engine_env(CONF / "tmp" / "none")
        r = subprocess.run([sys.executable, str(CORE / "engine.py"), "expand", s["url"]],
                           capture_output=True, env=env, timeout=900)
        items, err = [], ""
        for line in r.stdout.decode("utf-8", "replace").splitlines():
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get("ev") == "playlist":
                items = ev.get("items") or []
                if ev.get("title") and not s.get("name"):
                    subs_update(s["id"], name=ev["title"])
            elif ev.get("ev") == "error":
                err = f"{ev.get('short')}：{ev.get('detail')}"
        if not items:
            subs_update(s["id"], last_check=time.time(), last_msg="✘ " + (err or "讀不到影片"))
            return
        seen = set(s.get("seen") or [])
        first = not s.get("init")
        new = [it for it in items if it["url"] not in seen]
        pick = new if (not first or s.get("first_all")) else []
        sp = {"url": "", "fmt": s.get("fmt", "mp4"), "vq": s.get("vq", "1080"), "aq": s.get("aq", "192"),
              "out": s.get("out") or str(DATA)}
        for it in pick:
            new_job("download", it.get("title") or it["url"], dict(sp, url=it["url"]))
        seen.update(it["url"] for it in items)
        msg = (f"已加入 {len(pick)} 部新影片" if pick else "沒有新影片") + f"（清單共 {len(items)} 部）"
        if pick:
            names = "\n".join("・" + (it.get("title") or it["url"])[:80] for it in pick[:10])
            notify(f"🆕 訂閱「{s.get('name') or s.get('url', '')}」有 {len(pick)} 部新影片，已開始下載：\n{names}"
                   + ("\n…" if len(pick) > 10 else ""), "sub")
        subs_update(s["id"], last_check=time.time(), init=True, seen=list(seen)[-3000:], last_msg="✔ " + msg)
    except Exception as e:
        subs_update(s["id"], last_check=time.time(), last_msg="✘ " + str(e)[:120])
    finally:
        _sub_busy.discard(s["id"])


def subs_loop():
    while True:
        time.sleep(60)
        now = time.time()
        for s in subs_load():
            if not s.get("enabled", True) or s["id"] in _sub_busy:
                continue
            if now - s.get("last_check", 0) >= float(s.get("every_h", 6) or 6) * 3600:
                threading.Thread(target=sub_check, args=(s,), daemon=True).start()


def sub_add(body):
    url = (body.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("請輸入影片頻道或播放清單的網址（要 http 或 https 開頭）")
    s = dict(id=uuid.uuid4().hex[:8], url=url, name=body.get("name") or "", enabled=True,
             every_h=max(1, int(body.get("every_h") or 6)), first_all=bool(body.get("first_all")),
             fmt=body.get("fmt", "mp4"), vq=body.get("vq", "1080"), aq=body.get("aq", "192"),
             out=str(safe(body.get("out") or str(DATA))), last_check=0, last_msg="等待第一次檢查…",
             init=False, seen=[])
    with _subs_lock:
        lst = subs_load()
        lst.append(s)
        tmp = SUBS_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(lst, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, SUBS_FILE)
    return s


# ───────── 錄影資料夾自動處理：新錄影檔完成（一段時間不再變大）就自動分割 ─────────
WATCH_FILE = CONF / "watched.json"
VIDEO_EXT = {".mp4", ".mkv", ".flv", ".ts", ".mov", ".m4v", ".webm"}
_watch_seen = {}          # 路徑 → (大小, 最後變動時間)


def watch_done_set():
    try:
        return set(json.loads(WATCH_FILE.read_text("utf-8")))
    except (OSError, ValueError):
        return set()


def watch_mark(path):
    done = watch_done_set()
    done.add(path)
    tmp = WATCH_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(done)[-20000:], ensure_ascii=False), "utf-8")
    os.replace(tmp, WATCH_FILE)


# ───────── 直播錄影：定時檢查是否開播（Twitch 等 yt-dlp 支援的網站），開播就錄 ─────────
LIVE_FILE = CONF / "live.json"
_live_lock = threading.Lock()
_live_busy = set()


def live_load():
    try:
        return json.loads(LIVE_FILE.read_text("utf-8"))
    except (OSError, ValueError):
        return []


def live_save(lst):
    tmp = LIVE_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(lst, ensure_ascii=False, indent=1), "utf-8")
    os.replace(tmp, LIVE_FILE)


def live_update(cid, **kw):
    with _live_lock:
        lst = live_load()
        for c in lst:
            if c["id"] == cid:
                c.update(kw)
        live_save(lst)


def live_recording(url):
    with _jlock:
        return next((JOBS[i] for i in ORDER if JOBS[i]["kind"] == "record" and JOBS[i]["state"] in ("wait", "run")
                     and JOBS[i]["spec"].get("url") == url), None)


def live_check(c):
    if c["id"] in _live_busy:
        return
    _live_busy.add(c["id"])
    try:
        if live_recording(c["url"]):
            live_update(c["id"], last_check=time.time(), last_msg="● 錄影中")
            return
        env = engine_env(CONF / "tmp" / "none")
        r = subprocess.run([sys.executable, str(CORE / "live_rec.py"), "check", c["url"]],
                           capture_output=True, env=env, timeout=180)
        try:
            info = json.loads(r.stdout.decode("utf-8", "replace").strip().splitlines()[-1])
        except (ValueError, IndexError):
            info = {"live": False, "msg": "檢查失敗"}
        if info.get("host") and not c.get("name"):
            live_update(c["id"], name=info["host"])
        if info.get("live") and not live_recording(c["url"]):
            host = c.get("name") or info.get("host") or "直播主"
            new_job("record", f"直播錄影：{host}", {"url": c["url"], "out": c["out"], "host": host,
                                                   "title": info.get("title", "")})
            live_update(c["id"], last_check=time.time(), last_msg="● 開播了，開始錄影",
                        last_live=time.time())
            log("直播錄影開始：", c["url"])
            notify(f"● {host} 開播了，開始錄影\n{info.get('title', '')}\n{c['url']}".rstrip(), "live")
        else:
            live_update(c["id"], last_check=time.time(), last_msg=info.get("msg", ""))
    except Exception as e:
        live_update(c["id"], last_check=time.time(), last_msg="檢查失敗：" + str(e)[:120])
    finally:
        _live_busy.discard(c["id"])


def live_loop():
    while True:
        time.sleep(30)
        now = time.time()
        for c in live_load():
            if c.get("enabled", True) and now - c.get("last_check", 0) >= int(c.get("every_s", 120)):
                threading.Thread(target=live_check, args=(c,), daemon=True).start()


def live_add(body):
    url = (body.get("url") or "").strip()
    if not url.startswith(("http://", "https://")):
        if re.fullmatch(r"[A-Za-z0-9_]{3,30}", url):
            url = "https://www.twitch.tv/" + url        # 只打 Twitch 帳號名稱也可以
        else:
            raise ValueError("請輸入直播網址，例如 https://www.twitch.tv/頻道名稱")
    out = str(safe(body.get("out") or str(DATA / "recordings" / "Twitch")))
    c = dict(id=uuid.uuid4().hex[:8], url=url, name=body.get("name") or "", enabled=True,
             every_s=max(60, int(body.get("every_s") or 120)), out=out, last_check=0, last_msg="等待第一次檢查…")
    with _live_lock:
        lst = live_load()
        if any(x["url"].rstrip("/").lower() == url.rstrip("/").lower() for x in lst):
            raise ValueError("這個直播已經在清單裡了")
        lst.append(c)
        live_save(lst)
    return c


def watch_baseline(wd):
    """開啟自動處理時：資料夾裡現有的錄影都當作已處理，只處理之後新錄的（避免把舊錄影全部上傳）"""
    if not wd or not Path(wd).is_dir():
        return 0
    done = watch_done_set()
    n = 0
    for f in Path(wd).rglob("*"):
        if f.is_file() and f.suffix.lower() in VIDEO_EXT and str(f) not in done:
            done.add(str(f))
            n += 1
    tmp = WATCH_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(sorted(done)[-20000:], ensure_ascii=False), "utf-8")
    os.replace(tmp, WATCH_FILE)
    _watch_seen.clear()
    return n


def _clean_name(n):
    """去掉表情符號與裝飾符號，讓同一個主播的名稱統計時合在一起（例如「🍔🎤⁰³²⁰」）"""
    n = re.sub(r"[\u2070-\u209f\u00b2\u00b3\u00b9]", "", n)     # 上標數字
    n = re.sub(r"[^\w\s()（）\-]", "", n)
    return re.sub(r"\s+", " ", n).strip() or n.strip()


def host_of(path):
    """主播名稱：bililive-go「[時間][主播][標題]」取第二個括號；DouyinLiveRecorder「主播_2026-12-05_20-01-00(_001)」取日期前面的名稱；
    都沒有就用所在資料夾名稱"""
    p = Path(path)
    tags = re.findall(r"\[([^\]]+)\]", p.stem)
    if len(tags) >= 3:
        return _clean_name(tags[1])
    m = re.match(r"^(.+?)[_\- ]+\d{4}-\d{2}-\d{2}[ _T]\d{2}[-_:]\d{2}", p.stem)
    if m and m[1].strip():
        return m[1].strip()
    return p.parent.name


def name_parts(path):
    """從檔名取出 主播／直播標題／日期時間（bililive-go 和直播錄影的檔名：[2026-12-02 20-01-00][主播][標題]）"""
    stem = Path(path).stem
    tags = re.findall(r"\[([^\]]+)\]", stem)
    host = host_of(path)
    live_title = tags[2] if len(tags) >= 3 else ""
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})[ _T](\d{2})[-_:](\d{2})", stem)
    if m:
        date, clock = f"{m[1]}-{m[2]}-{m[3]}", f"{m[4]}:{m[5]}"
    else:
        try:
            t = time.localtime(os.path.getmtime(path))
        except OSError:
            t = time.localtime()
        date, clock = time.strftime("%Y-%m-%d", t), time.strftime("%H:%M", t)
    return {"檔名": stem, "主播": host, "標題": live_title, "日期": date, "時間": clock}


_DUR_CACHE = {}


def _dur_text(parts):
    """影片總長度，例如 1小時23分；讀不到就空白（同一批檔案只讀一次，標題、說明、預覽共用）"""
    try:
        key = tuple((p, os.path.getsize(p)) for p in parts)
    except OSError:
        key = None
    if key in _DUR_CACHE:
        return _DUR_CACHE[key]
    v = _dur_text_raw(parts)
    if key and v:
        if len(_DUR_CACHE) > 200:
            _DUR_CACHE.clear()
        _DUR_CACHE[key] = v
    return v


def _dur_text_raw(parts):
    tot = 0.0
    for p in parts:
        try:
            r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", p],
                               capture_output=True, text=True, timeout=30)
            tot += float(r.stdout.strip() or 0)
        except Exception:
            return ""
    m = int(tot // 60)
    if m == 0:
        return f"{int(tot)}秒"
    return f"{m // 60}小時{m % 60}分" if m >= 60 else f"{m}分"


def render_tpl(tpl, parts, limit=100):
    """標題／說明範本：{檔名} {主播} {標題} {日期} {時間} {片段數} {大小} {年} {月} {日} {星期} {時長}"""
    if not tpl:
        return ""
    v = name_parts(parts[0])
    v["片段數"] = str(len(parts))
    try:
        v["大小"] = vt.human_size(sum(os.path.getsize(p) for p in parts))
    except OSError:
        v["大小"] = ""
    d = v["日期"]
    v["年"], v["月"], v["日"] = d[0:4], d[5:7], d[8:10]
    try:
        v["星期"] = "一二三四五六日"[time.strptime(d, "%Y-%m-%d").tm_wday]
    except ValueError:
        v["星期"] = ""
    v["時長"] = _dur_text(parts) if "{時長}" in tpl else ""
    out = re.sub(r"\{(檔名|主播|標題|日期|時間|片段數|大小|年|月|日|星期|時長)\}", lambda m: v.get(m[1], ""), tpl)
    out = out.replace("<", "＜").replace(">", "＞").strip()      # YouTube 標題不能有 < >
    return out[:limit].strip() or v["檔名"][:limit]


# ───────── 上傳額度、自動上傳紀錄 ─────────
STATS_FILE = CONF / "upload_stats.json"
AUTO_HIST = CONF / "auto_history.json"
WANT_FILE = CONF / "watch_want.json"
WATCH_WANT = set()
def want_save():
    _jsave(WANT_FILE, [list(x) for x in WATCH_WANT])


LATER_FILE = CONF / "watch_later.json"
WATCH_LATER = {}                           # 使用者按了「稍後上傳」：(資料夾, 主播) → 什麼時候開始上傳（秒）


def later_save():
    _jsave(LATER_FILE, [[k[0], k[1], t] for k, t in WATCH_LATER.items()])
_UNUSED_ = set()                         # 自動上傳：使用者標記「這場要上傳」（還在錄影中也可以，錄完就上傳，不用等結束判定）
WATCH_PENDING = {}                         # 自動上傳：等待中的直播（給狀態面板看）
WATCH_FORCE = {}                           # 使用者按了「立即上傳」／「這場不上傳」：(資料夾, 主播) → "now" / "skip"


def auto_hist_skip(name, secs, minlen):
    notify(f"⏭ 錄影太短，沒有上傳：{name}（{secs} 秒，設定最短 {minlen} 分鐘）", "skip")
    h = _jload(AUTO_HIST, [])
    h.insert(0, {"t": time.time(), "state": "skip", "title": f"自動上傳 YouTube：{name}", "links": [],
                 "status": f"太短（{secs} 秒，設定最短 {minlen} 分鐘），沒有上傳"})
    _jsave(AUTO_HIST, h[:50])


def _jload(p, default):
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        return default


WATCH_WANT.update(tuple(x) for x in _jload(WANT_FILE, []))
WATCH_LATER.update({(x[0], x[1]): float(x[2]) for x in _jload(LATER_FILE, []) if len(x) == 3})


def _jsave(p, data):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    os.replace(tmp, p)


# ─────────── 下載紀錄（避免重複下載、可以搜尋以前下載的檔案） ───────────
DL_HIST = CONF / "download_history.json"
_dlh_lock = threading.Lock()
_TRACK = re.compile(r"^(utm_|si$|igsh|igshid$|feature$|fbclid$|is_from_webapp$|sender_device$|share_|xsec_|spm|from$|vd_source$|t$)", re.I)


def dl_key(url):
    """同一部影片的不同網址（追蹤參數、手機版網址、youtu.be）視為同一個"""
    u = (url or "").strip()
    m = re.search(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/)|youtu\.be/)([\w-]{11})", u)
    if m:
        return "yt:" + m.group(1)
    m = re.search(r"bilibili\.com/video/(BV\w{10})", u)
    if m:
        p = re.search(r"[?&]p=(\d+)", u)
        return "bili:" + m.group(1) + (":" + p.group(1) if p and p.group(1) != "1" else "")
    try:
        sp = urllib.parse.urlsplit(u)
    except ValueError:
        return u
    host = sp.netloc.lower().removeprefix("www.").removeprefix("m.").removeprefix("mobile.")
    q = [(k, v) for k, v in urllib.parse.parse_qsl(sp.query) if not _TRACK.match(k)]
    if host in ("x.com", "twitter.com", "threads.net", "threads.com", "instagram.com", "tiktok.com", "douyin.com"):
        q = []                                         # 這些網站的貼文網址，問號後面都是分享用的參數
    return host + sp.path.rstrip("/") + ("?" + urllib.parse.urlencode(sorted(q)) if q else "")


def dlhist_load():
    return _jload(DL_HIST, [])


def dlhist_add(j):
    sp = j.get("spec") or {}
    files = [o for o in j.get("outputs") or [] if o]
    size = 0
    for f in files:
        try:
            size += os.path.getsize(f)
        except OSError:
            pass
    ent = {"id": uuid.uuid4().hex[:10], "t": time.time(), "url": sp.get("url", ""), "key": dl_key(sp.get("url", "")),
           "title": j.get("title") or sp.get("url", ""), "fmt": sp.get("fmt", ""), "files": files[:200], "size": size,
           "part": bool(sp.get("pick"))}
    with _dlh_lock:
        h = dlhist_load()
        h.insert(0, ent)
        _jsave(DL_HIST, h[:5000])


def dlhist_find(urls):
    """回傳已經下載過的網址：{網址: 最近一次的紀錄}"""
    keys = {}
    for e in dlhist_load():
        if not e.get("part"):
            keys.setdefault(e.get("key"), e)
    out = {}
    for u in urls:
        e = keys.get(dl_key(u))
        if e:
            out[u] = {"t": e["t"], "title": e.get("title", ""), "fmt": e.get("fmt", "")}
    return out


def yt_day():
    """YouTube 額度每天在太平洋時間午夜重置（台灣下午 3～4 點）：用 UTC 08:00 當作一天的分界"""
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() - 8 * 3600))


def yt_count_add():
    s = _jload(STATS_FILE, {})
    s[yt_day()] = s.get(yt_day(), 0) + 1
    _jsave(STATS_FILE, {k: v for k, v in s.items() if k >= time.strftime("%Y-%m-%d", time.gmtime(time.time() - 40 * 86400))})


def yt_next_reset():
    now = time.time()
    t = (int((now - 8 * 3600) // 86400) + 1) * 86400 + 8 * 3600 + 600     # 下一個 UTC 08:10
    return t


def auto_hist_add(j):
    name = re.sub(r"^自動(合併 \d+ 段並)?上傳 YouTube：", "", j["title"])
    if j["state"] == "done":
        notify(f"✔ 已上傳到 YouTube：{name}\n" + "\n".join(j.get("links", [])), "ok")
        if j.pop("_capfail", False):
            notify(f"⚠ 影片已上傳，但字幕沒傳上去：{name}\n字幕檔（.srt）在「已上傳」資料夾，可到 YouTube Studio 手動新增；"
                   "要自動附字幕請用「登入（可上傳字幕）」重新登入。", "warn")
    else:
        notify(f"✘ 自動上傳失敗：{name}\n{j.get('status', '')}", "fail")
    try:
        sp = j["spec"]
        src0 = (sp.get("parts") or [sp.get("path") or ""])[0]
        with _LOGLOCK, open(CONF / "upload_log.jsonl", "a", encoding="utf-8") as lf:
            lf.write(json.dumps({"t": time.time(), "host": sp.get("host") or (host_of(src0) if src0 else ""),
                                 "state": j["state"], "size": sp.get("size") or _sizes(sp.get("parts") or [src0]),
                                 **({"reason": friendly_err(j.get("status", "")) or "其他"} if j["state"] != "done" else {})},
                                ensure_ascii=False) + "\n")
    except Exception:
        pass
    h = _jload(AUTO_HIST, [])
    h.insert(0, {"t": time.time(), "title": j["title"], "state": j["state"], "status": j["status"],
                 "links": j.get("links", []), "parts": len(j["spec"].get("parts") or [1])})
    _jsave(AUTO_HIST, h[:50])


def in_window(win):
    """上傳時段，例如 02:00-08:00（跨午夜也可以，如 23:00-06:00）；空白＝隨時"""
    m = re.fullmatch(r"(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})", win or "")
    if not m:
        return True
    a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    t = time.localtime()
    n = t.tm_hour * 60 + t.tm_min
    return a <= n < b if a <= b else (n >= a or n < b)


def watch_list(st=None):
    """所有要自動處理的資料夾。舊版只有一個（watch_dir），自動轉成清單"""
    st = st or settings()
    lst = st.get("watches")
    if lst is None:
        lst = []
        if st.get("watch_dir") and st.get("watch_action"):
            lst.append({"dir": st["watch_dir"], "action": st["watch_action"],
                        "min": st.get("watch_min", 30), "gap": st.get("watch_gap", 30)})
    return [w for w in lst if w.get("dir") and w.get("action") in ("split", "upload")]


_scan_lock = threading.Lock()


def watch_scan():
    with _scan_lock:                       # 定時檢查和「立即上傳」按鈕不會同時跑（避免重複上傳）
        _watch_scan()


def _watch_scan():
    ws = watch_list()
    if not ws:
        _watch_seen.clear()
        return
    dirs = [str(Path(w["dir"])) for w in ws]
    for w in ws:
        if Path(w["dir"]).is_dir():
            watch_scan_one(w, [d for d in dirs if d != str(Path(w["dir"]))])


def watch_scan_one(w, others):
    st = settings()
    wd = str(Path(w["dir"]))
    action = w["action"]
    minutes = max(1, int(w.get("min") or 30))
    gap = max(1, int(w.get("gap") or 30)) * 60             # 同一個主播多久沒新檔就算這場直播結束
    # 子資料夾也另外設定了的話，交給那個設定處理（避免同一個檔案被處理兩次）
    inner = [o for o in others if o.startswith(wd + os.sep)]
    done = watch_done_set()
    now = time.time()
    groups = {}                                            # (資料夾, 主播) → [(檔案, 是否已錄完, 修改時間)]
    for f in Path(wd).rglob("*"):
        if not f.is_file() or f.suffix.lower() not in VIDEO_EXT:
            continue
        if any(p.endswith("_分割") or p == "已上傳" for p in f.parts) or f.stem.endswith("_合併"):
            continue                                       # 自己切出來的、合併出來的、已上傳的不再處理
        key = str(f)
        if key in done or any(key.startswith(i + os.sep) for i in inner):
            continue
        try:
            size, mtime = f.stat().st_size, f.stat().st_mtime
        except OSError:
            continue
        prev = _watch_seen.get(key)
        if not prev or prev[0] != size:
            _watch_seen[key] = (size, now)
            stable = False
        else:
            # 大小 3 分鐘沒變，而且最後修改也超過 3 分鐘，才當作錄完了
            stable = now - prev[1] >= 180 and now - mtime >= 180
        if size == 0 and stable:
            continue                                       # 0 KB 的空檔（錄影程式開了檔卻沒抓到串流）：不算片段、不上傳，也不擋住「錄完」的判斷
        if action == "split":
            if stable:
                watch_mark(key)
                _watch_seen.pop(key, None)
                args = ["split", key, "--every", f"{minutes}:00"]
                new_job("vt", f"自動分割：{f.name}（每 {minutes} 分鐘）", {"args": args})
                log("錄影自動分割：", key)
        else:
            # 分組：同一個資料夾＋同一個主播（bililive-go 檔名是「[時間][主播][標題]」），不同主播放同一個資料夾也不會合在一起
            host = host_of(f)
            groups.setdefault((str(f.parent), host), []).append((f, stable, mtime))
    # 自動上傳：同一個主播的片段都錄完，而且最後一個檔案已經過了 gap 沒有新檔，才算這場直播結束
    for k in [k for k in WATCH_PENDING if k[0] == wd]:
        WATCH_PENDING.pop(k, None)
    stale = [k for k, t in WATCH_LATER.items() if t < now and k not in groups and str(Path(k[0])).startswith(wd)]
    for k in stale:                                        # 已經沒有片段的稍後上傳（檔案被移走或已處理）就清掉
        WATCH_LATER.pop(k, None)
    if stale:
        later_save()
    for folder, items in groups.items():
        recording = not all(ok for _, ok, _ in items)
        left = gap - (now - max(m for _, _, m in items))
        force = WATCH_FORCE.pop(folder, None)
        if force == "skip":                                # 這場不上傳：片段記成已處理，不動檔案
            WATCH_WANT.discard(folder); want_save()
            if WATCH_LATER.pop(folder, None):
                later_save()
            for f, _, _ in items:
                watch_mark(str(f))
                _watch_seen.pop(str(f), None)
            log("自動上傳：使用者略過", folder)
            continue
        if force == "want":
            WATCH_WANT.add(folder); want_save()
        if force in ("now", "later_cancel") and WATCH_LATER.pop(folder, None):
            later_save()
        later = WATCH_LATER.get(folder)
        if later and now < later:                          # 稍後上傳：時間還沒到，先放著（還在錄影也一樣）
            WATCH_PENDING[(wd, folder[0], folder[1])] = {
                "later": later, "manual": False, "window": "", "want": False,
                "dir": wd, "folder": folder[0], "hkey": folder[1], "host": folder[1] or Path(folder[0]).name, "parts": len(items),
                "size": sum(f.stat().st_size for f, _, _ in items if f.exists()),
                "recording": recording, "left": later - now, "gap": gap}
            continue
        if later:                                          # 時間到了：錄完就直接上傳（不再等結束判定、不管上傳時段）
            if not recording:
                WATCH_LATER.pop(folder, None); later_save()
            force = force or "now"
        want = folder in WATCH_WANT
        if (force == "now" or want) and not recording:
            left = 0                                       # 立即上傳／已標記要上傳：不用再等直播結束判定時間
        manual = bool(w.get("manual")) and force != "now" and not want   # 手動確認：錄完也不自動上傳，等使用者按「這場要上傳」
        out_win = not recording and left <= 0 and not manual and force != "now" and not in_window(w.get("window"))
        if recording or left > 0 or manual or out_win:
            WATCH_PENDING[(wd, folder[0], folder[1])] = {
                "manual": manual, "window": w.get("window", "") if out_win else "", "want": want,
                "dir": wd, "folder": folder[0], "hkey": folder[1], "host": folder[1] or Path(folder[0]).name, "parts": len(items),
                "size": sum(f.stat().st_size for f, _, _ in items if f.exists()),
                "recording": recording, "left": max(0, left), "gap": gap}
            continue
        WATCH_WANT.discard(folder); want_save()
        parts = [str(f) for f, _, _ in sorted(items, key=lambda x: (x[2], x[0].name))]
        for p in parts:
            watch_mark(p)
            _watch_seen.pop(p, None)
        first = Path(parts[0])
        minlen = int(w.get("minlen", 3) or 0)
        if minlen:
            total = 0.0
            for p_ in parts:
                try:
                    total += vo.media_duration(p_) or 0
                except Exception:
                    pass
            if 0 < total < minlen * 60:                    # 太短（開播又馬上斷線的小片段）：不上傳，檔案不動
                log(f"自動上傳：{first.name} 只有 {int(total)} 秒，短於 {minlen} 分鐘，略過")
                auto_hist_skip(first.name, int(total), minlen)
                continue
        tpl = st.get("up_tpl") or {}
        sp = {"path": parts[0], "targets": ["yt"], "size": _sizes(parts), "host": host_of(parts[0]),
              "title": render_tpl(w.get("title") or tpl.get("title") or "{檔名}", parts),
              "desc": render_tpl(w.get("desc") or tpl.get("desc") or "", parts, 5000), "tags": w.get("tags") or "",
              "privacy": w.get("privacy") or st.get("watch_privacy", "public"), "playlist": w.get("playlist") or "",
              "playlist_auto": not w.get("playlist"), "subs": bool(w.get("subs")), "sub_model": w.get("sub_model") or "",
              "watch_root": wd, "move_done": wd, "done_delete": bool(st.get("done_delete")), "thumb": bool(st.get("up_thumb")), "language": "zh-TW", "tid": 21, "folder": "VideoTool"}
        if len(parts) > 1:
            sp["parts"] = parts
            sp["path"] = str(first.with_name(first.stem + "_合併.mp4"))
            title = f"自動合併 {len(parts)} 段並上傳 YouTube：{first.name}"
        else:
            title = f"自動上傳 YouTube：{first.name}"
        new_job("upload", title, sp)
        log("錄影自動上傳：", ", ".join(parts))


_LOGC = {"key": None, "rows": []}
_LOGLOCK = threading.Lock()          # 寫入與刪除紀錄共用，避免同時改檔案互相蓋掉


def _log_delete(host=None):
    """刪除上傳紀錄：host 為 None 就全部刪除，否則只刪該主播（「（未知）」對應空白主播）。回傳刪掉的筆數"""
    p = CONF / "upload_log.jsonl"
    with _LOGLOCK:
        try:
            lines = p.read_text("utf-8").splitlines()
        except OSError:
            return 0
        keep, gone = [], 0
        for ln in lines:
            try:
                r = json.loads(ln)
            except ValueError:
                keep.append(ln)          # 壞掉的行保留，不要誤刪
                continue
            if host is None or (r.get("host") or "（未知）") == host:
                gone += 1
            else:
                keep.append(ln)
        if gone:
            tmp = p.with_suffix(".tmp")
            tmp.write_text("".join(x + "\n" for x in keep), "utf-8")
            os.replace(tmp, p)
        return gone


def _upload_log_rows():
    """上傳記錄只在檔案有變動時重新讀取"""
    p = CONF / "upload_log.jsonl"
    try:
        st = p.stat()
    except OSError:
        return []
    key = (st.st_mtime_ns, st.st_size)
    if _LOGC["key"] != key:
        rows = []
        for ln in p.read_text("utf-8").splitlines():
            try:
                rows.append(json.loads(ln))
            except ValueError:
                continue
        _LOGC.update(key=key, rows=rows)
    return _LOGC["rows"]


def _sizes(paths):
    """檔案大小總和（建立工作時就記下，上傳後檔案會被移走，就讀不到了）"""
    n = 0
    for p in paths:
        try:
            n += os.path.getsize(p)
        except OSError:
            pass
    return n


def watch_loop():
    while True:
        time.sleep(30)
        try:
            watch_scan()
        except Exception as e:
            log("錄影資料夾檢查失敗：", e)


def main():
    (CONF / "tmp").mkdir(exist_ok=True)
    for f in (CONF / "tmp").glob("cancel_*"):
        f.unlink(missing_ok=True)
    load_jobs()
    for fn in (scheduler, save_jobs, auto_update_ytdlp, subs_loop, watch_loop, live_loop):
        threading.Thread(target=fn, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    srv.daemon_threads = True
    log(f"奇奇828 影片工具 NAS 網頁版 {VERSION}　http://0.0.0.0:{PORT}　資料夾：{DATA}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
