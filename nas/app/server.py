"""
奇奇828 影片工具 NAS 網頁版：網頁伺服器＋工作排隊
（處理功能直接用電腦版的 video_tool.py／video_ops.py，下載用手機版的 engine.py）
"""
import hashlib
import json
import mimetypes
import os
import queue
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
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


def pw_hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 200_000).hex()


def ytdlp_path():
    p = CONF / "bin" / "yt-dlp"
    return p if p.is_file() else Path(os.environ.get("YTDLP_BUILTIN", "/opt/yt-dlp"))


def ytdlp_version():
    try:
        r = subprocess.run([sys.executable, str(ytdlp_path()), "--version"], capture_output=True, text=True, timeout=30)
        return r.stdout.strip() or "?"
    except Exception:
        return "?"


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


def touch(j, force=False):
    _dirty[0] = True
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
    j["logs"].append(text)
    if len(j["logs"]) > 600:
        del j["logs"][:100]
    broadcast("log", {"id": j["id"], "v": text})


def save_jobs():
    while True:
        time.sleep(3)
        if not _dirty[0]:
            continue
        _dirty[0] = False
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
        if j["state"] in ("run", "wait"):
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


def human_speed(bps):
    try:
        return vt.human_size(float(bps)) + "/s"
    except (TypeError, ValueError):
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
            if line.startswith("@@PROGRESS"):
                f = line.split()
                if len(f) >= 5:
                    j["pct"] = float(f[1])
                    j["speed"] = human_speed(f[3]) if f[3] != "0" else ""
                    j["eta"] = fmt_eta(f[4])
                    j["status"] = "處理中…"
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
        j["status"] = "✘ " + j["short"]
    else:
        j["state"], j["pct"] = "done", 100
        used = fmt_eta(j["ended"] - j["started"]) or "0:01"
        n = len(j["outputs"])
        total_bytes = 0
        for o in j["outputs"]:
            try:
                if os.path.isfile(o):
                    total_bytes += os.path.getsize(o)
            except OSError:
                pass
        dur = max(j["ended"] - j["started"], 0.001)
        avg = f"，平均磁碟速度 {human_speed(total_bytes / dur)}" if total_bytes else ""
        j["status"] = (f"✔ 完成 {n} 個檔案" if n else "✔ 完成") + f"（用時 {used}{avg}）"
        add_log(j, f"耗時 {used}" + (f"，平均磁碟速度 {human_speed(total_bytes / dur)}" if total_bytes else ""))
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


def scheduler():
    while True:
        WAKE.wait(2)
        WAKE.clear()
        maxdl = int(settings().get("max_downloads", 3) or 3)
        with _jlock:
            running = [JOBS[i] for i in ORDER if JOBS[i]["state"] == "run"]
            waiting = [JOBS[i] for i in ORDER if JOBS[i]["state"] == "wait"]
        for j in waiting:
            if j["kind"] == "download":
                if sum(1 for r in running if r["kind"] == "download") >= maxdl:
                    continue
            elif j["kind"] == "expand":
                pass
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
def ops_spec():
    out = []
    for key, s in vo.OPS.items():
        if key in SKIP_OPS or any(str(f["kind"]).startswith("device") for f in s["fields"]):
            continue
        out.append({"key": key, "cat": s["cat"], "name": s["name"], "desc": s.get("desc", ""),
                    "fields": [{k: f[k] for k in ("key", "label", "kind", "default", "options", "hint", "show", "lo",
                                                   "hi", "step")} for f in s["fields"]]})
    return out


def add_jobs(body):
    t = body.get("type")
    if t == "download":
        out = str(safe(body.get("out") or str(DATA)))
        made = []
        for u in body.get("urls") or []:
            sp = {"url": u, "fmt": body.get("fmt", "mp4"), "vq": body.get("vq", "1080"), "aq": body.get("aq", "192"),
                  "out": out}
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
        return [new_job("vt", f"合併 {len(files)} 個影片：{Path(files[0]).name}", {"args": args})["id"]]
    if t == "split":
        src = str(safe(body["file"]))
        how, val = body.get("how", "every"), (body.get("value") or "").replace("，", " ").replace(",", " ").split()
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
    def send(self, code, body=b"", ctype="application/json; charset=utf-8", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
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
            if path in ("/", "/index.html"):
                return self.static("index.html")
            if path.startswith("/static/"):
                return self.static(path[8:])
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
            if path == "/api/file":
                return self.send_file(safe(q.get("path")), q.get("dl") == "1")
            if path == "/api/jobs":
                with _jlock:
                    return self.ok({"jobs": [summary(JOBS[i]) for i in ORDER[-300:]]})
            if path.startswith("/api/jobs/"):
                j = JOBS.get(int(path.split("/")[3]))
                if not j:
                    return self.fail("找不到工作", 404)
                return self.ok({"job": {**summary(j), "logs": j["logs"]}})
            if path == "/api/events":
                return self.events()
            if path == "/api/update":
                try:
                    info = latest_version()
                    return self.ok({"current": VERSION, "latest": info.get("version"), "notes": info.get("notes", ""),
                                    "newer": info.get("version", "") > VERSION})
                except Exception as e:
                    return self.fail(f"無法連線到更新網站：{e}")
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
            if path == "/api/jobs":
                return self.ok({"ids": add_jobs(b)})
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
            if path == "/api/jobs-clear":
                with _jlock:
                    for i in [i for i in ORDER if JOBS[i]["state"] in ("done", "fail", "cancel")]:
                        JOBS.pop(i, None)
                        ORDER.remove(i)
                        broadcast("remove", {"id": i})
                _dirty[0] = True
                return self.ok()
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
                save_settings(**kw)
                return self.ok({"settings": self.public_settings()})
            if path == "/api/cookies":
                txt = b.get("text", "")
                if txt and "\t" not in txt:
                    return self.fail("這不是 cookies.txt（Netscape 格式）的內容")
                if txt:
                    (CONF / "cookies.txt").write_text(txt, "utf-8")
                else:
                    (CONF / "cookies.txt").unlink(missing_ok=True)
                return self.ok({"settings": self.public_settings()})
            if path == "/api/ytdlp-update":
                return self.ok({"version": update_ytdlp()})
            if path == "/api/update":
                if not update_app():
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
        return self.send(200, p.read_bytes(), ctype)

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
        return self.ok({"path": str(p), "parent": str(p.parent) if p != DATA else "", "dirs": dirs, "files": files})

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


def main():
    (CONF / "tmp").mkdir(exist_ok=True)
    for f in (CONF / "tmp").glob("cancel_*"):
        f.unlink(missing_ok=True)
    load_jobs()
    for fn in (scheduler, save_jobs, auto_update_ytdlp):
        threading.Thread(target=fn, daemon=True).start()
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), H)
    srv.daemon_threads = True
    log(f"奇奇828 影片工具 NAS 網頁版 {VERSION}　http://0.0.0.0:{PORT}　資料夾：{DATA}")
    srv.serve_forever()


if __name__ == "__main__":
    main()
