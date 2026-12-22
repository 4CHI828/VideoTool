#!/usr/bin/env python3
"""
影片工具 (video_tool.py)：合併 / 分割影片

需求：已安裝 ffmpeg 與 ffprobe（並在 PATH 中）
  Windows: https://ffmpeg.org/download.html
  macOS:   brew install ffmpeg
  Linux:   sudo apt install ffmpeg

【合併】
  python video_tool.py merge a.mp4 b.mp4 c.mp4 -o output.mp4
  python video_tool.py merge -d ./clips -o output.mp4          # 合併資料夾內所有影片（依檔名排序）
  python video_tool.py merge a.mp4 b.mov -o out.mp4 --reencode # 強制重新編碼
  規格一致時直接串接（快速、不失真）；不一致時自動重新編碼並統一解析度/幀率。

【分割】
  python video_tool.py split input.mp4 --every 60            # 每 60 秒切一段
  python video_tool.py split input.mp4 --lengths 2 3 1:00     # 依序切 2秒、3秒、1分鐘，剩下的成為最後一段
  python video_tool.py split input.mp4                       # 不給參數 → 互動式詢問要怎麼切、切多長
  python video_tool.py split input.mp4 --parts 4             # 平均切成 4 段
  python video_tool.py split input.mp4 --at 1:30 5:00        # 在 1分30秒、5分0秒 處切開（共 3 段）
  python video_tool.py split input.mp4 --clip 0:10-0:45      # 只擷取 10s~45s 這一段（可給多個）
  python video_tool.py split input.mp4 --every 60 --accurate # 精準切割（重新編碼）
  輸出到 -o 指定的資料夾（預設為「原檔名_分割」），檔名為 原檔名1.mp4、原檔名2.mp4 …
  輸出檔名的命名方式由環境變數 VIDEOTOOL_NAMING 決定：number（預設，原檔名＋編號）、
  label（原檔名＋功能名稱）、custom（原檔名＋ VIDEOTOOL_NAMING_TEXT 的文字）
  時間格式：秒數（90、12.5）、分:秒（1:30）、時:分:秒（1:02:03.5）
  預設快速模式（不重新編碼）：速度極快但切點會對齊到最近的關鍵影格，可能差 1~2 秒；
  需要精確到影格時請加 --accurate。
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import re
import tempfile
import time
from pathlib import Path
import hwenc

def _app_dir():
    if os.environ.get("VIDEOTOOL_HOME"):          # NAS 網頁版：資料放在 /config
        return Path(os.environ["VIDEOTOOL_HOME"])
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _find_tool(name):
    """依序尋找：程式旁的 ffmpeg/ 資料夾 → 程式旁 → PATH"""
    exe = name + (".exe" if os.name == "nt" else "")
    for d in (_app_dir() / "ffmpeg", _app_dir()):
        if (d / exe).is_file():
            return str(d / exe)
    return shutil.which(name)


FFMPEG = _find_tool("ffmpeg") or "ffmpeg"
FFPROBE = _find_tool("ffprobe") or "ffprobe"
# Windows 上執行 ffmpeg 時不要跳出黑色主控台視窗
NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}


def run(cmd, **kw):
    if cmd and cmd[0] == "ffmpeg":
        cmd = [FFMPEG] + list(cmd[1:])
    elif cmd and cmd[0] == "ffprobe":
        cmd = [FFPROBE] + list(cmd[1:])
    if not kw.get("capture_output"):
        sys.stdout.flush()
    if kw.get("text"):
        # ffmpeg/ffprobe 輸出一律是 UTF-8；不指定的話繁中 Windows 會用 cp950 解碼而失敗
        kw.setdefault("encoding", "utf-8")
        kw.setdefault("errors", "replace")
    return subprocess.run(cmd, **NOWIN, **kw)


# ───────────────────────────── 進度顯示 ─────────────────────────────

def human_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def human_eta(sec):
    sec = int(max(sec, 0))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Progress:
    """執行 ffmpeg 並回報整體進度：百分比、已寫入大小、寫入速度、剩餘時間。
    GUI 呼叫時（環境變數 VIDEOTOOL_PROGRESS=machine）輸出 @@PROGRESS 行；
    在終端機則顯示一行會自動更新的進度條。
    total_sec <= 0 表示長度未知（錄影、直播），改顯示已處理時間。
    若環境變數 VIDEOTOOL_STOPFILE 指定的檔案出現，會送出 q 讓 ffmpeg 正常收尾後停止。"""

    def __init__(self, total_sec):
        self.total = total_sec if total_sec and total_sec > 0 else 0.0
        self.done_sec = 0.0          # 已完成工作的影片秒數
        self.done_bytes = 0          # 已完成工作寫入的位元組
        self.start = time.time()
        self.samples = []            # (時間, 位元組) 用來算最近的寫入速度
        self.machine = os.environ.get("VIDEOTOOL_PROGRESS") == "machine"
        self.stopfile = os.environ.get("VIDEOTOOL_STOPFILE")
        self.stopped = False
        self.last_line = 0

    def _watch_stop(self, proc):
        while proc.poll() is None:
            if self.stopfile and os.path.exists(self.stopfile):
                self.request_stop(proc)
                return
            time.sleep(0.3)

    def request_stop(self, proc):
        self.stopped = True
        try:
            proc.stdin.write("q")
            proc.stdin.flush()
        except Exception:
            pass

    def run(self, cmd, job_sec, outputs, cwd=None):
        """outputs：回傳這次工作輸出檔路徑清單的函式（用來量寫入大小）"""
        if self.stopped:
            return False
        if cmd[0] == "ffmpeg":
            cmd = [FFMPEG] + cmd[1:]
        cmd = cmd[:1] + ["-progress", "pipe:1", "-nostats", "-stats_period", "0.5"] + cmd[1:]
        sys.stdout.flush()
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stdin=subprocess.PIPE, cwd=cwd,
                                text=True, encoding="utf-8", errors="replace", **NOWIN)
        import threading
        threading.Thread(target=self._watch_stop, args=(proc,), daemon=True).start()
        cur, mult = 0.0, ""
        try:
            for line in proc.stdout:
                key, _, val = line.strip().partition("=")
                if key in ("out_time_us", "out_time_ms") and val.lstrip("-").isdigit():
                    cur = max(int(val) / 1e6, 0.0)
                    if job_sec > 0:
                        cur = min(cur, job_sec)
                elif key == "speed":
                    mult = val
                elif key == "progress":
                    if val == "end" and job_sec > 0:
                        cur = job_sec
                    self.report(cur, self._size(outputs), mult)
            ok = proc.wait() == 0
        except KeyboardInterrupt:
            self.request_stop(proc)
            proc.wait()
            ok = True
        size = self._size(outputs)
        self.done_sec += job_sec if job_sec > 0 else cur
        self.done_bytes += size
        self.report(0.0, 0, "")
        return ok

    @staticmethod
    def _size(outputs):
        total = 0
        for p in outputs():
            try:
                total += os.path.getsize(p)
            except OSError:
                pass
        return total

    def report(self, cur_sec, cur_bytes, mult):
        now = time.time()
        written = self.done_bytes + cur_bytes
        done = self.done_sec + cur_sec
        pct = min(done / self.total * 100, 100.0) if self.total else -1.0
        self.samples.append((now, written))
        while len(self.samples) > 2 and now - self.samples[0][0] > 3:
            self.samples.pop(0)
        t0, b0 = self.samples[0]
        speed = (written - b0) / (now - t0) if now - t0 > 0.2 else 0.0
        elapsed = now - self.start
        eta = elapsed * (100 - pct) / pct if pct > 0.5 else -1
        if self.machine:
            print(f"@@PROGRESS {pct:.1f} {written} {speed:.0f} {eta:.0f} {mult or '-'} {done:.1f}",
                  flush=True)
        else:
            if now - self.last_line < 0.25 and pct < 100:
                return
            self.last_line = now
            if pct >= 0:
                bar = "█" * int(pct / 5) + "░" * (20 - int(pct / 5))
                eta_s = human_eta(eta) if eta >= 0 else "--:--"
                head = f"{bar} {pct:5.1f}%"
                tail = f"剩餘 {eta_s}"
            else:
                head = f"已處理 {human_eta(done)}"
                tail = "（按 Ctrl+C 停止）"
            sys.stderr.write(f"\r  {head}  已寫入 {human_size(written):>9}  "
                             f"寫入速度 {human_size(speed):>9}/s  {tail}   ")
            sys.stderr.flush()

    def finish(self):
        if not self.machine:
            sys.stderr.write("\n")
            sys.stderr.flush()


# ───────────────────────────── 輸出檔名 ─────────────────────────────
# VIDEOTOOL_NAMING：number（原檔名＋編號，預設）／label（原檔名＋功能名稱）／custom（原檔名＋自訂文字）

def naming_mode():
    m = os.environ.get("VIDEOTOOL_NAMING", "number")
    return m if m in ("number", "label", "custom") else "number"


def naming_text():
    raw = os.environ.get("VIDEOTOOL_NAMING_TEXT", "")
    try:
        t = json.loads(raw) if raw.startswith('"') else raw
    except ValueError:
        t = raw
    t = re.sub(r'[\\/:*?"<>|]', "", t or "").strip()
    return t or "123"


def _sep(stem):
    """原檔名結尾是數字時（例如 IMG_0012）加底線，避免變成 IMG_00121"""
    return "_" if stem and stem[-1].isdigit() else ""


def unique(path):
    path = Path(path)
    if not path.exists():
        return path
    i = 2
    while True:
        cand = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not cand.exists():
            return cand
        i += 1


def auto_name(folder, stem, label, ext):
    """依命名方式產生不會覆蓋既有檔案的輸出路徑"""
    folder = Path(folder)
    mode = naming_mode()
    if mode == "label":
        return unique(folder / f"{stem}_{label}{ext}")
    if mode == "custom":
        return unique(folder / f"{stem}{naming_text()}{ext}")
    i = 1
    while True:
        cand = folder / f"{stem}{_sep(stem)}{i}{ext}"
        if not cand.exists():
            return cand
        i += 1


def auto_dir(folder, stem, label):
    return unique(Path(folder) / f"{stem}_{label}")


def part_name(stem, i, ext):
    """分割、截圖等多個輸出檔的檔名"""
    mode = naming_mode()
    if mode == "label":
        return f"{stem}_{i:03d}{ext}"
    if mode == "custom":
        return f"{stem}{naming_text()}_{i}{ext}"
    return f"{stem}{_sep(stem)}{i}{ext}"


def part_pattern(stem, ext):
    """給 ffmpeg 用的連續編號樣式（%d）"""
    mode = naming_mode()
    if mode == "label":
        return f"{stem}_%04d{ext}"
    if mode == "custom":
        return f"{stem}{naming_text()}_%d{ext}"
    return f"{stem}{_sep(stem)}%d{ext}"


# ───────────────────────────── 檢查輸出檔 ─────────────────────────────

IMAGE_OUT = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def check_file(path, expect=None, tol=None):
    """回傳 (正常?, 說明)。會讀取檔案資訊，並實際解碼一遍（長片抽樣）確認能播放。"""
    p = Path(path)
    if not p.is_file():
        return False, "找不到輸出檔"
    size = p.stat().st_size
    if size == 0:
        return False, "檔案是空的（0 位元組）"
    out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(p)],
              capture_output=True, text=True, timeout=60).stdout
    try:
        data = json.loads(out or "{}")
    except ValueError:
        data = {}
    streams = data.get("streams", [])
    if not streams:
        return False, "無法讀取，檔案可能損壞"
    v = next((x for x in streams if x.get("codec_type") == "video"), None)
    a = next((x for x in streams if x.get("codec_type") == "audio"), None)
    if p.suffix.lower() in IMAGE_OUT:
        return (True, f"圖片 {v.get('width')}x{v.get('height')}，{human_size(size)}") if v else (False, "不是有效的圖片")
    d = float(data.get("format", {}).get("duration", 0) or 0)
    issues = []
    if expect and expect > 0:
        tol = tol if tol is not None else max(1.0, expect * 0.02)
        if abs(d - expect) > tol:
            issues.append(f"長度 {human_eta(d)}，預期約 {human_eta(expect)}")
    # 實際解碼：短片整段，長片抽 3 段（開頭、中間、結尾）
    spots = [None] if d <= 90 else [0, max(d / 2 - 2, 0), max(d - 4, 0)]
    errs = []
    for pos in spots:
        cmd = ["ffmpeg", "-v", "error", "-nostdin"]
        if pos is not None:
            cmd += ["-ss", f"{pos:.2f}", "-t", "3"]
        cmd += ["-i", str(p), "-map", "0:v?", "-map", "0:a?", "-f", "null", "-"]
        try:
            r = run(cmd, capture_output=True, text=True, timeout=600)
            errs += [ln for ln in r.stderr.splitlines() if ln.strip()]
            if r.returncode != 0 and not errs:
                errs.append("解碼失敗")
        except subprocess.TimeoutExpired:
            errs.append("解碼逾時")
    if errs:
        issues.append(f"解碼時發現 {len(errs)} 個錯誤（{errs[0][:80]}）")
    parts = [human_eta(d)] if d else []
    if v:
        parts.append(f"{v.get('width')}x{v.get('height')}")
    codecs = "＋".join(x.get("codec_name", "?") for x in (v, a) if x)
    if codecs:
        parts.append(codecs)
    parts.append(human_size(size))
    if issues:
        return False, "；".join(issues)
    return True, "可正常播放（" + "，".join(parts) + "）"


def verify_outputs(items, extra_issue=None, sources=None):
    """items：[(路徑, 預期長度或 None, 容許誤差或 None), ...]；印出結果並通知 GUI"""
    items = [it for it in items if it]
    if not items:
        return True
    print("\n檔案檢查中…", flush=True)
    bad = 0
    problems = []
    shown = items if len(items) <= 30 else items[:30]
    for path, expect, tol in items:
        try:
            ok, msg = check_file(path, expect, tol)
        except Exception as e:
            ok, msg = False, f"檢查時發生錯誤：{e}"
        bad += not ok
        if not ok:
            problems.append(f"{Path(path).name}：{msg}")
        if (path, expect, tol) in shown or not ok:
            print(f"  {'✔' if ok else '⚠'} {Path(path).name}：{msg}", flush=True)
    if len(items) > len(shown):
        print(f"  …其餘 {len(items) - len(shown)} 個檔案也已檢查", flush=True)
    if extra_issue:
        bad += 1
        problems.append(extra_issue)
        print(f"  ⚠ {extra_issue}", flush=True)
    if bad and sources:
        # 找出原因：來源檔是不是本來就有問題
        print("檢查來源檔案，找出問題來源…", flush=True)
        src_bad = []
        for sp in sources:
            try:
                ok, msg = check_file(sp)
            except Exception as e:
                ok, msg = False, str(e)
            if not ok:
                src_bad.append(Path(sp).name)
            print(f"  {'✔' if ok else '⚠'} 來源 {Path(sp).name}：{msg if not ok else '正常'}", flush=True)
        if src_bad:
            note = f"來源檔 {'、'.join(src_bad)} 本身就有損壞，不是處理過程造成的"
            print(f"  → {note}；可以先用「更多功能 → 修復影片（重新編碼）」修復來源檔再處理。", flush=True)
            problems[0] = f"{problems[0]}（{note}）"
        else:
            print("  → 來源檔案都正常，問題出在處理過程；建議改用「重新編碼」模式再試一次。", flush=True)
    if bad:
        summary = problems[0] if bad == 1 else f"{bad} 個問題，第一個是 {problems[0]}"
    elif len(items) == 1:
        summary = msg
    else:
        summary = f"{len(items)} 個檔案都正常"
    print(f"@@CHECK {'warn' if bad else 'ok'} {summary}" if os.environ.get("VIDEOTOOL_PROGRESS") == "machine"
          else ("⚠ 檔案檢查發現問題" if bad else "✔ 檔案檢查正常"), flush=True)
    return not bad


def announce_output(path):
    """告訴 GUI 輸出位置（給「開啟輸出位置」按鈕用）"""
    if os.environ.get("VIDEOTOOL_PROGRESS") == "machine":
        print(f"@@OUTPUT {path}", flush=True)


VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".flv", ".m4v", ".ts", ".wmv", ".mpg", ".mpeg"}


def check_ffmpeg():
    for tool, path in (("ffmpeg", FFMPEG), ("ffprobe", FFPROBE)):
        if shutil.which(path) is None and not Path(path).is_file():
            sys.exit(f"錯誤：找不到 {tool}，請先安裝 ffmpeg 並加入 PATH。")


def scan_duration(path, data=None):
    """檔頭沒有長度時（直播錄影的 FLV／TS 常見）：先看各軌長度，再把檔案快速掃一遍算出實際長度"""
    try:
        if data is None:
            out = run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                      capture_output=True, text=True, timeout=600).stdout
            data = json.loads(out or "{}")
        d = float((data.get("format") or {}).get("duration") or 0)
        if d > 0:
            return d
        ds = [float(s.get("duration") or 0) for s in data.get("streams", [])]
        if max(ds or [0]) > 0:
            return max(ds)
    except Exception:
        pass
    print("（檔案沒有記錄長度，正在掃描整個檔案計算長度…）", flush=True)
    try:
        r = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a:0?", "-map", "0:v:0?",
                 "-c", "copy", "-f", "null", "-progress", "pipe:1", "-"],
                capture_output=True, text=True, timeout=3600)
        last = 0.0
        for line in r.stdout.splitlines():
            if line.startswith("out_time_us=") and line[12:].strip().lstrip("-").isdigit():
                last = max(last, int(line[12:]) / 1e6)
        return last
    except Exception:
        return 0.0


def probe(path):
    """讀取影片資訊：編碼、解析度、幀率、是否有音軌、長度。"""
    cmd = ["ffprobe", "-v", "error", "-print_format", "json",
           "-show_streams", "-show_format", str(path)]
    try:
        out = run(cmd, capture_output=True, text=True, check=True).stdout
    except subprocess.CalledProcessError as e:
        sys.exit(f"錯誤：無法讀取 {path}\n{e.stderr}")
    if not out:
        sys.exit(f"錯誤：無法讀取影片資訊：{path}")
    data = json.loads(out)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    if v is None:
        sys.exit(f"錯誤：{path} 沒有影像軌。")
    return {
        "vcodec": v.get("codec_name"),
        "width": int(v.get("width", 0)),
        "height": int(v.get("height", 0)),
        "fps": sane_fps(v),
        "pix_fmt": v.get("pix_fmt"),
        "acodec": a.get("codec_name") if a else None,
        "sample_rate": a.get("sample_rate") if a else None,
        "channels": a.get("channels") if a else None,
        "duration": float(data["format"].get("duration", 0) or 0) or scan_duration(path, data),
        "rotation": _rotation(v),
    }


def _rotation(v):
    rot = 0
    try:
        rot = int(float(v.get("tags", {}).get("rotate", 0)))
    except ValueError:
        pass
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            try:
                rot = int(float(sd["rotation"]))
            except ValueError:
                pass
    return rot % 360


def display_size(info):
    """考慮手機影片的旋轉資訊後，實際顯示的寬高"""
    w, h = info["width"], info["height"]
    return (h, w) if info.get("rotation") in (90, 270) else (w, h)


MAX_FPS = 120


def sane_fps(v):
    """影片的幀率。直播錄影（尤其抖音 flv）常把 r_frame_rate 寫成 200、1000 之類的錯誤值，
    這時改用平均幀率；兩個都不合理就當 30。"""
    for key in ("r_frame_rate", "avg_frame_rate"):
        s = v.get(key) or ""
        try:
            n, d = s.split("/")
            f = float(n) / float(d)
        except (ValueError, ZeroDivisionError):
            continue
        if 1 <= f <= MAX_FPS:
            return s
    return "30/1"


def fps_to_float(s):
    try:
        n, d = s.split("/")
        return float(n) / float(d) if float(d) else 30.0
    except Exception:
        return 30.0


def compatible(infos):
    keys = ("vcodec", "width", "height", "fps", "pix_fmt", "acodec", "sample_rate", "channels")
    first = infos[0]
    return all(all(i[k] == first[k] for k in keys) for i in infos[1:])


def merge_fast(files, output, prog):
    """concat demuxer：不重新編碼，直接串接。"""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        for p in files:
            safe = str(Path(p).resolve()).replace("'", "'\\''")
            f.write(f"file '{safe}'\n")
        list_file = f.name
    try:
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
               "-f", "concat", "-safe", "0", "-i", list_file,
               "-c", "copy", "-movflags", "+faststart", str(output)]
        return prog.run(cmd, prog.total, lambda: [output])
    finally:
        os.unlink(list_file)


TRANSITIONS = {"淡入淡出": "fade", "黑場過渡": "fadeblack", "白場過渡": "fadewhite", "溶解": "dissolve",
               "向左擦除": "wipeleft", "向右擦除": "wiperight", "向左滑動": "slideleft", "向右滑動": "slideright",
               "圓形展開": "circleopen", "圓形收合": "circleclose", "像素化": "pixelize", "模糊": "hblur",
               "放大": "zoomin"}


def merge_reencode(files, infos, output, prog, width=None, height=None, fps=None, crf=20, preset="veryfast",
                   transition=None, tdur=1.0, input_opts=None):
    """concat filter：統一解析度、幀率、音訊後重新編碼。"""
    W = width or max(i["width"] for i in infos)
    H = height or max(i["height"] for i in infos)
    W, H = W - W % 2, H - H % 2  # H.264 需要偶數
    FPS = fps or min(max(fps_to_float(i["fps"]) for i in infos), 60)   # 自動選的幀率最高 60

    cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "fatal" if input_opts else "error"]
    for p in files:
        cmd += (input_opts or []) + ["-i", str(p)]

    filters, concat_inputs = [], ""
    for idx, info in enumerate(infos):
        filters.append(
            f"[{idx}:v:0]scale={W}:{H}:force_original_aspect_ratio=decrease,"
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,"
            f"fps={FPS},format=yuv420p,settb=AVTB[v{idx}]"
        )
        if info["acodec"]:
            filters.append(
                f"[{idx}:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[a{idx}]"
            )
        else:  # 沒有音軌的片段補靜音，長度等於影片長度
            filters.append(
                f"anullsrc=channel_layout=stereo:sample_rate=48000,"
                f"atrim=duration={info['duration']:.3f},aformat=sample_fmts=fltp[a{idx}]"
            )
        concat_inputs += f"[v{idx}][a{idx}]"
    xf = TRANSITIONS.get(transition, transition) if transition and transition not in ("無", "none") else None
    if xf and xf not in TRANSITIONS.values():
        sys.exit(f"錯誤：不認得的轉場效果：{transition}（可用：{'、'.join(TRANSITIONS)}）")
    if xf and len(files) > 1:
        shortest = min(i["duration"] for i in infos)
        tdur = max(min(tdur, shortest / 2), 0.1)
        lv, la, offset = "v0", "a0", 0.0
        for k in range(1, len(files)):
            offset += infos[k - 1]["duration"] - tdur
            nv, na = ("outv", "outa") if k == len(files) - 1 else (f"xv{k}", f"xa{k}")
            filters.append(f"[{lv}][v{k}]xfade=transition={xf}:duration={tdur:.3f}:offset={offset:.3f}[{nv}]")
            filters.append(f"[{la}][a{k}]acrossfade=d={tdur:.3f}[{na}]")
            lv, la = nv, na
        prog.total = sum(i["duration"] for i in infos) - (len(files) - 1) * tdur
        name = next((k for k, v in TRANSITIONS.items() if v == xf), xf)
        print(f"轉場：{name}（{tdur:g} 秒）")
    else:
        filters.append(f"{concat_inputs}concat=n={len(files)}:v=1:a=1[outv][outa]")

    cmd += ["-filter_complex", ";".join(filters), "-map", "[outv]", "-map", "[outa]"]
    tail = ["-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(output)]
    print(f"輸出規格：{W}x{H} @ {FPS:g}fps")
    ok = prog.run(cmd + hwenc.h264_args(crf, preset) + tail, prog.total, lambda: [output])
    if not ok and hwenc.encoder() and not prog.stopped:
        # 硬體編碼器不接受這種規格（例如幀率、解析度太特別）：改用 CPU 編碼重來一次
        print("（硬體編碼器不支援這個輸出規格，改用 CPU 編碼重新合併…）", flush=True)
        hwenc.disable()
        ok = prog.run(cmd + hwenc.h264_args(crf, preset) + tail, prog.total, lambda: [output])
    return ok


def collect_files(args):
    files = list(args.inputs)
    if args.dir:
        d = Path(args.dir)
        if not d.is_dir():
            sys.exit(f"錯誤：資料夾不存在：{d}")
        files += sorted(str(p) for p in d.iterdir() if p.suffix.lower() in VIDEO_EXTS)
    for p in files:
        if not Path(p).is_file():
            sys.exit(f"錯誤：找不到檔案：{p}")
    if len(files) < 2:
        sys.exit("錯誤：至少需要兩個影片檔。")
    return files


# ───────────────────────────── 分割 ─────────────────────────────

def parse_time(s):
    """'90' / '1:30' / '1:02:03.5' → 秒數"""
    s = str(s).strip()
    try:
        parts = [float(p) for p in s.split(":")]
    except ValueError:
        sys.exit(f"錯誤：無法解析時間：{s}")
    if len(parts) > 3:
        sys.exit(f"錯誤：無法解析時間：{s}")
    sec = 0.0
    for p in parts:
        sec = sec * 60 + p
    return sec


def fmt_time(sec):
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"


def build_segments(args, duration):
    """依參數算出 [(start, end), ...]"""
    if args.every:
        if args.every <= 0:
            sys.exit("錯誤：--every 必須大於 0")
        cuts, t = [], args.every
        while t < duration - 0.05:
            cuts.append(t)
            t += args.every
    elif args.lengths:
        segs, t = [], 0.0
        for L in args.lengths:
            if L <= 0:
                sys.exit("錯誤：--lengths 每段長度必須大於 0")
            if t >= duration - 0.05:
                break
            segs.append((t, min(t + L, duration)))
            t += L
        if t < duration - 0.05 and not args.drop_rest:
            segs.append((t, duration))
        return segs
    elif args.parts:
        if args.parts < 2:
            sys.exit("錯誤：--parts 至少為 2")
        cuts = [duration * i / args.parts for i in range(1, args.parts)]
    elif args.at:
        cuts = sorted({parse_time(t) for t in args.at})
        bad = [t for t in cuts if t <= 0 or t >= duration]
        if bad:
            sys.exit(f"錯誤：切點超出影片範圍（長度 {fmt_time(duration)}）：{', '.join(fmt_time(b) for b in bad)}")
    elif getattr(args, "delete", None):
        # 刪除這些範圍 → 保留其餘部分
        rm = []
        for c in args.delete:
            if "-" not in c:
                sys.exit(f"錯誤：--delete 格式應為 開始-結束，例如 0:10-0:45，收到：{c}")
            a, b = c.split("-", 1)
            st, en = max(parse_time(a), 0.0), min(parse_time(b), duration)
            if st < en:
                rm.append((st, en))
        rm.sort()
        merged = []
        for st, en in rm:
            if merged and st <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], en))
            else:
                merged.append((st, en))
        keep, t = [], 0.0
        for st, en in merged:
            if st - t > 0.05:
                keep.append((t, st))
            t = max(t, en)
        if duration - t > 0.05:
            keep.append((t, duration))
        if not keep:
            sys.exit("錯誤：刪除的範圍涵蓋整支影片，沒有剩下任何內容。")
        return keep
    else:  # --clip
        segs = []
        for c in args.clip:
            if "-" not in c:
                sys.exit(f"錯誤：--clip 格式應為 開始-結束，例如 0:10-0:45，收到：{c}")
            a, b = c.split("-", 1)
            st, en = parse_time(a), min(parse_time(b), duration)
            if st >= en:
                sys.exit(f"錯誤：--clip 開始時間需小於結束時間：{c}")
            segs.append((st, en))
        return segs
    bounds = [0.0] + cuts + [duration]
    return list(zip(bounds[:-1], bounds[1:]))


def ask(prompt, conv, default=None):
    while True:
        raw = input(prompt).strip()
        if not raw and default is not None:
            return default
        try:
            return conv(raw)
        except (SystemExit, ValueError):
            print("  輸入格式不正確，請再試一次。")


def interactive_options(args, duration):
    """沒給分割參數時，用問答方式設定。"""
    print(f"影片長度：{fmt_time(duration)}（{duration:.1f} 秒）")
    print("請選擇分割方式：")
    print("  1) 每段固定長度")
    print("  2) 每段自訂長度（例如 30 60 45）")
    print("  3) 平均分成幾段")
    print("  4) 在指定時間點切開")
    choice = ask("輸入 1-4 [1]：", lambda x: x if x in "1234" and x else int("x"), "1")
    tip = "（時間可寫 90、1:30、1:02:03）"
    if choice == "1":
        args.every = ask(f"每段長度{tip}：", lambda x: parse_time(x) if parse_time(x) > 0 else int("x"))
    elif choice == "2":
        args.lengths = ask(f"依序輸入各段長度，以空白分隔{tip}：",
                           lambda x: [parse_time(t) for t in x.split()] or int("x"))
        rest = ask("剩下的部分要保留成最後一段嗎？(Y/n)：", lambda x: x.lower() in ("y", "yes"), True)
        args.drop_rest = not rest
    elif choice == "3":
        args.parts = ask("要分成幾段：", lambda x: int(x) if int(x) >= 2 else int("x"))
    else:
        args.at = ask(f"輸入切點，以空白分隔{tip}：", lambda x: x.split() or int("x"))
    if not args.accurate:
        args.accurate = ask("要精準切割嗎？（較慢，但切點準確）(y/N)：",
                            lambda x: x.lower() in ("y", "yes"), False)


def split_fast(src, segs, out_dir, stem, ext, contiguous, prog):
    """不重新編碼。連續切割用 segment muxer（不漏不重疊）；擷取片段則逐段 copy。"""
    if contiguous:
        times = ",".join(f"{e:.3f}" for _, e in segs[:-1])
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
               "-i", str(src), "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
               "-f", "segment", "-segment_times", times, "-segment_time_delta", "0.05",
               "-reset_timestamps", "1",
               str(out_dir / f"__part_%03d{ext}")]
        pattern = f"__part_[0-9][0-9][0-9]{ext}"
        if not prog.run(cmd, prog.total, lambda: out_dir.glob(pattern)):
            return None
        # segment muxer 從 000 開始編號 → 改成正式檔名（從 1 起算）
        renamed = []
        for f in sorted(out_dir.glob(pattern)):
            n = int(f.stem.rsplit("_", 1)[1]) + 1
            new = unique(out_dir / part_name(stem, n, ext))
            f.rename(new)
            renamed.append(new)
        return renamed
    outs = []
    for i, (st, en) in enumerate(segs, 1):
        out = unique(out_dir / part_name(stem, i, ext))
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
               "-ss", f"{st:.3f}", "-i", str(src), "-t", f"{en - st:.3f}",
               "-map", "0:v:0", "-map", "0:a?", "-c", "copy",
               "-avoid_negative_ts", "make_zero", str(out)]
        if not prog.run(cmd, en - st, lambda out=out: [out]):
            return None
        outs.append(out)
    return outs


def split_accurate(src, segs, out_dir, stem, ext, crf, preset, prog):
    """重新編碼，切點精準到影格。"""
    outs = []
    for i, (st, en) in enumerate(segs, 1):
        out = unique(out_dir / part_name(stem, i, ext))
        if prog.machine:
            print(f"  處理第 {i}/{len(segs)} 段：{fmt_time(st)} → {fmt_time(en)}", flush=True)
        cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
               "-ss", f"{st:.3f}", "-i", str(src), "-t", f"{en - st:.3f}",
               "-map", "0:v:0", "-map", "0:a?",
               *hwenc.h264_args(crf, preset),
               "-c:a", "aac", "-b:a", "192k", str(out)]
        if ext in (".mp4", ".mov", ".m4v"):
            cmd[-1:-1] = ["-movflags", "+faststart"]
        if not prog.run(cmd, en - st, lambda out=out: [out]):
            return None
        outs.append(out)
    return outs


def split_to_one_file(args, src, info, segs):
    """剪下多個片段後接成一個檔案（「刪除片段」或「剪下片段＋合併」）"""
    duration = info["duration"]
    stem = src.stem
    ext = src.suffix.lower() if not args.accurate else (
        src.suffix.lower() if src.suffix.lower() in (".mp4", ".mov", ".mkv", ".m4v") else ".mp4")
    label = "刪除片段" if args.delete else "剪輯"
    o = Path(args.output) if args.output else None
    if o and o.suffix:
        final = o
    else:
        final = auto_name(o or src.parent, stem, label, ext)
    final.parent.mkdir(parents=True, exist_ok=True)
    keep = sum(en - st for st, en in segs)
    print(f"來源：{src}（長度 {fmt_time(duration)}）")
    if args.delete:
        print(f"刪除 {len(args.delete)} 個範圍，保留 {len(segs)} 段（共 {fmt_time(keep)}），接成一個檔案：")
    else:
        print(f"剪下 {len(segs)} 個片段（共 {fmt_time(keep)}），接成一個檔案：")
    for i, (st, en) in enumerate(segs, 1):
        print(f"  {i:3d}. {fmt_time(st)} → {fmt_time(en)}  ({en - st:.1f}s)")
    print("模式：" + ("編碼模式（逐格精準，重新編碼）" if args.accurate else "高速模式（不重新編碼，切點對齊關鍵影格）"))
    work = Path(tempfile.mkdtemp(prefix=".videotool_parts_", dir=str(final.parent)))
    prog = Progress(keep)
    try:
        if args.accurate:
            outs = split_accurate(src, segs, work, "part", ext, args.crf, args.preset, prog)
        else:
            outs = split_fast(src, segs, work, "part", ext, False, prog)
        if not outs:
            sys.exit("剪輯失敗。")
        if len(outs) == 1:
            shutil.move(str(outs[0]), str(final))
        else:
            lst = work / "list.txt"
            lst.write_text("".join("file '" + str(Path(x).resolve()).replace("'", "'\\''") + "'\n"
                                   for x in outs), encoding="utf-8")
            r = run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-f", "concat", "-safe", "0",
                     "-i", str(lst), "-c", "copy"] +
                    (["-movflags", "+faststart"] if ext in (".mp4", ".mov", ".m4v") else []) + [str(final)])
            if r.returncode != 0 or not final.is_file():
                sys.exit("片段接合失敗。")
    finally:
        prog.finish()
        shutil.rmtree(work, ignore_errors=True)
    elapsed = time.time() - prog.start
    size = final.stat().st_size
    print(f"\n完成！輸出：{final}（{human_size(size)}，耗時 {human_eta(elapsed)}）")
    announce_output(final)
    if prog.stopped:
        verify_outputs([(final, None, None)], sources=[src])
    elif args.accurate:
        verify_outputs([(final, keep, max(1.0, keep * 0.02))], sources=[src])
    else:
        verify_outputs([(final, None, None)], sources=[src])


def cmd_split(args):
    src = Path(args.input)
    if not src.is_file():
        sys.exit(f"錯誤：找不到檔案：{src}")
    info = probe(src)
    duration = info["duration"]
    if duration <= 0:
        sys.exit("錯誤：無法取得影片長度。")

    if not any([args.every, args.parts, args.at, args.clip, args.lengths, args.delete]):
        interactive_options(args, duration)
    segs = build_segments(args, duration)
    if args.delete or (args.clip and args.merge):
        return split_to_one_file(args, src, info, segs)
    stem = src.stem
    ext = src.suffix.lower() if not args.accurate else (
        src.suffix.lower() if src.suffix.lower() in (".mp4", ".mov", ".mkv", ".m4v") else ".mp4")
    if args.output:
        out_dir = Path(args.output)
        # 指定的資料夾裡已經有同名的分割檔 → 另外建一個子資料夾，避免和上次的結果混在一起
        if (out_dir / part_name(stem, 1, ext)).exists():
            out_dir = auto_dir(out_dir, stem, "分割")
    else:
        out_dir = auto_dir(src.parent, src.stem, "分割")
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"來源：{src}（長度 {fmt_time(duration)}）")
    print(f"將切成 {len(segs)} 段 → {out_dir}/")
    for i, (st, en) in enumerate(segs, 1):
        print(f"  {i:3d}. {fmt_time(st)} → {fmt_time(en)}  ({en - st:.1f}s)")
    print("模式：" + ("精準（重新編碼）" if args.accurate else "快速（不重新編碼，切點對齊關鍵影格）"))

    prog = Progress(sum(en - st for st, en in segs))
    if args.accurate:
        outs = split_accurate(src, segs, out_dir, stem, ext, args.crf, args.preset, prog)
    else:
        outs = split_fast(src, segs, out_dir, stem, ext, not (args.clip or args.delete), prog)
    prog.finish()
    if not outs:
        sys.exit("分割失敗。")

    elapsed = time.time() - prog.start
    print(f"\n完成！共寫入 {human_size(prog.done_bytes)}，耗時 {human_eta(elapsed)}，"
          f"平均寫入速度 {human_size(prog.done_bytes / max(elapsed, 0.01))}/s")
    announce_output(out_dir)
    print(f"輸出資料夾：{out_dir}")
    if prog.stopped:
        print("（已停止，只檢查已完成的部分）")
        verify_outputs([(o, None, None) for o in outs], sources=[src])
    elif args.accurate:
        verify_outputs([(o, en - st, None) for o, (st, en) in zip(outs, segs)], sources=[src])
    else:
        # 快速模式切點會對齊關鍵影格，每段長度會有誤差 → 改檢查總長度
        total = 0.0
        for o in outs:
            try:
                total += probe(o)["duration"]
            except SystemExit:
                pass
        want = sum(en - st for st, en in segs)
        extra = None
        if not args.clip and len(outs) < len(segs):
            extra = (f"只切出 {len(outs)} 段（預期 {len(segs)} 段）：這支影片的關鍵影格間隔太大，"
                     f"快速模式切不到那麼細，請改用「精準切割」")
        elif not args.clip and abs(total - want) > max(1.5, want * 0.02):
            extra = f"各段總長度 {human_eta(total)}，和原片 {human_eta(want)} 不符"
        verify_outputs([(o, None, None) for o in outs], extra, sources=[src])


# ───────────────────────────── 主程式 ─────────────────────────────

def merge_ignore_errors(args):
    """無視錯誤模式：讀不到的檔案略過，損壞的部分照樣接上，不中斷、不檢查。"""
    files = list(args.inputs)
    if args.dir:
        files += sorted(str(p) for p in Path(args.dir).iterdir() if p.suffix.lower() in VIDEO_EXTS)
    print("【無視錯誤模式】只把檔案接在一起（不重新編碼）：讀不到的檔案會略過，損壞的片段照樣保留，不做檢查。")
    usable, total = [], 0.0
    for i, p in enumerate(files, 1):
        if not Path(p).is_file():
            print(f"  ⚠ 略過（找不到檔案）：{p}")
            continue
        out = run(["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(p)],
                  capture_output=True, text=True, timeout=60).stdout
        try:
            data = json.loads(out or "{}")
        except ValueError:
            data = {}
        if not data.get("streams"):
            print(f"  ⚠ 略過（讀不到，檔案可能嚴重損壞）：{Path(p).name}")
            continue
        d = float(data.get("format", {}).get("duration", 0) or 0)
        total += d
        usable.append(p)
        print(f"  {len(usable)}. {Path(p).name}（{human_eta(d)}）")
    if not usable:
        sys.exit("錯誤：沒有可以合併的檔案。")
    if args.output:
        out = Path(args.output)
    else:
        first = Path(usable[0])
        ext = first.suffix.lower() if first.suffix.lower() in (".mp4", ".mov", ".mkv") else ".mp4"
        out = auto_name(first.parent, first.stem, "合併", ext)
    if out.resolve() in {Path(f).resolve() for f in usable}:
        sys.exit("錯誤：輸出檔不可與輸入檔相同。")

    def made():
        return out.is_file() and out.stat().st_size > 1024

    infos = []
    for p in usable:
        try:
            infos.append(probe(p))
        except SystemExit:
            infos.append({"vcodec": None, "width": 1280, "height": 720, "fps": "30/1", "pix_fmt": None,
                          "acodec": "aac", "sample_rate": None, "channels": None, "duration": 0.0, "rotation": 0})
    same = all(i["vcodec"] for i in infos) and compatible(infos)
    if same:
        print("規格一致 → 直接串接（不重新編碼）")
    else:
        diffs = sorted({f"{i['vcodec']} {i['width']}x{i['height']} {fps_to_float(i['fps']):g}fps"
                        f"＋{i['acodec'] or '無聲音'}" + (f" {i['sample_rate']}Hz" if i.get('sample_rate') else "")
                        for i in infos})
        print("⚠ 規格不一致（" + "／".join(diffs) + "）→ 照樣直接串接，不重新編碼。")
        print("  接縫處可能出現花屏、卡頓或聲音不同步，有些播放器可能只播得出第一段；"
              "需要每段都正常播放時，請改用「重新編碼」模式。")

    def concat_copy(target):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            for p in usable:
                f.write("file '" + str(Path(p).resolve()).replace("'", "'\\''") + "'\n")
            list_file = f.name
        prog = Progress(total)
        try:
            cmd = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "fatal",
                   "-fflags", "+genpts+igndts", "-err_detect", "ignore_err",
                   "-f", "concat", "-safe", "0", "-i", list_file,
                   "-map", "0:v?", "-map", "0:a?", "-c", "copy", "-max_muxing_queue_size", "9999",
                   "-avoid_negative_ts", "make_zero"] + \
                  (["-movflags", "+faststart"] if target.suffix.lower() in (".mp4", ".mov", ".m4v") else []) + \
                  [str(target)]
            ok = prog.run(cmd, total, lambda: [target])
        finally:
            os.unlink(list_file)
        prog.finish()
        return ok, prog

    # 一律直接串接（不重新編碼），容忍錯誤
    ok, prog = concat_copy(out)
    if not made() and not prog.stopped and out.suffix.lower() != ".mkv":
        # MP4 裝不下這些編碼組合 → 改存 MKV（相容性最寬），一樣不重新編碼
        if out.exists():
            out.unlink()
        out = unique(out.with_suffix(".mkv"))
        print(f"MP4 格式無法直接裝下這些檔案，改存成 MKV（一樣不重新編碼）：{out.name}")
        ok, prog = concat_copy(out)
    if not made():
        sys.exit("合併失敗：這些檔案的格式差太多，無法不重新編碼直接接在一起。請改用「重新編碼」模式。")
    if not ok:
        print("ffmpeg 回報了錯誤，但檔案已經產生（無視錯誤）。")
    elapsed = time.time() - prog.start
    size = out.stat().st_size
    print(f"\n完成！輸出：{out}（{human_size(size)}，耗時 {human_eta(elapsed)}）")
    print("（無視錯誤模式：沒有做檔案檢查）")
    announce_output(out)


def cmd_merge(args):
    if getattr(args, "ignore_errors", False):
        return merge_ignore_errors(args)
    files = collect_files(args)
    if args.output:
        out = Path(args.output)
    else:
        first = Path(files[0])
        ext = first.suffix.lower() if first.suffix.lower() in (".mp4", ".mov", ".mkv") else ".mp4"
        out = auto_name(first.parent, first.stem, "合併", ext)
    if out.resolve() in {Path(f).resolve() for f in files}:
        sys.exit("錯誤：輸出檔不可與輸入檔相同。")

    print(f"共 {len(files)} 個影片：")
    infos = []
    for i, p in enumerate(files, 1):
        info = probe(p)
        infos.append(info)
        audio = info["acodec"] or "無音軌"
        print(f"  {i}. {p}  [{info['vcodec']} {info['width']}x{info['height']} "
              f"{fps_to_float(info['fps']):g}fps, {audio}, {info['duration']:.1f}s]")

    if args.transition and args.transition != "無":
        use_fast = False
        if args.fast:
            print("加轉場效果需要重新編碼，忽略 --fast。")
    elif args.fast:
        use_fast = True
    elif args.reencode:
        use_fast = False
    else:
        use_fast = compatible(infos)
        print("規格一致 → 使用快速模式" if use_fast else "規格不一致 → 使用重新編碼模式")

    total = sum(i["duration"] for i in infos)
    prog = Progress(total)
    ok = merge_fast(files, out, prog) if use_fast else merge_reencode(
        files, infos, out, prog, args.width, args.height, args.fps, args.crf, args.preset,
        args.transition, args.transition_duration)

    if not ok and use_fast and not args.fast:
        prog.finish()
        print("快速模式失敗，改用重新編碼…")
        prog = Progress(total)
        ok = merge_reencode(files, infos, out, prog, args.width, args.height, args.fps, args.crf, args.preset)
    prog.finish()
    if not ok:
        sys.exit("合併失敗。")
    announce_output(out)
    elapsed = time.time() - prog.start
    size = os.path.getsize(out)
    print(f"\n完成！輸出：{out}（長度 {probe(out)['duration']:.1f}s，{human_size(size)}）")
    print(f"耗時 {human_eta(elapsed)}，平均寫入速度 {human_size(size / max(elapsed, 0.01))}/s")
    verify_outputs([(out, None if prog.stopped else prog.total, max(1.5, prog.total * 0.02))], sources=files)


def cmd_op(args):
    import video_ops
    params = json.loads(args.json) if args.json else {}
    for kv in args.set:
        k, _, v = kv.partition("=")
        params[k.strip()] = v
    try:
        video_ops.run_op(args.name, params)
    except video_ops.OpError as e:
        sys.exit(f"錯誤：{e}")


def cmd_batch(args):
    import video_ops
    jobs = json.loads(Path(args.jobfile).read_text(encoding="utf-8"))
    video_ops.run_batch(jobs, os.environ.get("VIDEOTOOL_STOPFILE"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="影片工具：合併 / 分割（使用 ffmpeg）")
    sub = ap.add_subparsers(dest="command", required=True)

    m = sub.add_parser("merge", help="依序合併多個影片")
    m.add_argument("inputs", nargs="*", help="要合併的影片（依給定順序）")
    m.add_argument("-d", "--dir", help="合併此資料夾內所有影片（依檔名排序）")
    m.add_argument("-o", "--output", help="輸出檔名（預設：第一個影片的檔名加編號，例如 旅行1.mp4）")
    mode = m.add_mutually_exclusive_group()
    mode.add_argument("--fast", action="store_true", help="強制快速模式（不重新編碼）")
    mode.add_argument("--reencode", action="store_true", help="強制重新編碼")
    mode.add_argument("--ignore-errors", action="store_true",
                      help="無視錯誤：一律直接串接不重新編碼；讀不到的檔案略過、損壞的片段照樣保留、不檢查")
    m.add_argument("--width", type=int, help="重新編碼時的輸出寬度")
    m.add_argument("--height", type=int, help="重新編碼時的輸出高度")
    m.add_argument("--fps", type=float, help="重新編碼時的輸出幀率")
    m.add_argument("--crf", type=int, default=20, help="畫質 (0-51，越小越好，預設 20)")
    m.add_argument("--preset", default="veryfast", help="編碼速度 (ultrafast…veryslow，預設 veryfast)")
    m.add_argument("--transition", help="片段之間的轉場效果：" + "、".join(TRANSITIONS))
    m.add_argument("--transition-duration", type=float, default=1.0, help="轉場秒數（預設 1）")
    m.set_defaults(func=cmd_merge)

    s = sub.add_parser("split", help="分割影片")
    s.add_argument("input", help="要分割的影片")
    how = s.add_mutually_exclusive_group()
    how.add_argument("--every", type=parse_time, metavar="時間", help="每隔多久切一段，例如 60 或 1:00")
    how.add_argument("--lengths", nargs="+", type=parse_time, metavar="長度",
                     help="依序指定每段長度，例如 --lengths 30 1:00 45（剩餘部分自成最後一段）")
    how.add_argument("--parts", type=int, metavar="N", help="平均切成 N 段")
    how.add_argument("--at", nargs="+", metavar="時間", help="在指定時間點切開，例如 --at 1:30 5:00")
    how.add_argument("--clip", nargs="+", metavar="開始-結束", help="擷取指定片段，例如 --clip 0:10-0:45 2:00-2:30")
    how.add_argument("--delete", nargs="+", metavar="開始-結束",
                     help="刪除指定片段、其餘接成一個檔案，例如 --delete 0:00-0:05 1:00-1:30")
    s.add_argument("--merge", action="store_true", help="搭配 --clip：把擷取的片段接成一個檔案")
    s.add_argument("--drop-rest", action="store_true", help="搭配 --lengths：捨棄剩餘部分")
    s.add_argument("-o", "--output", help="輸出資料夾（預設：原檔名_分割）")
    s.add_argument("--accurate", action="store_true", help="精準切割（重新編碼，較慢）")
    s.add_argument("--crf", type=int, default=20, help="精準模式畫質 (預設 20)")
    s.add_argument("--preset", default="veryfast", help="精準模式編碼速度 (預設 veryfast)")
    s.set_defaults(func=cmd_split)

    o = sub.add_parser("op", help="更多功能（用 ops 查看清單）")
    o.add_argument("name", help="功能代號，例如 compress、gif、watermark")
    o.add_argument("--set", action="append", default=[], metavar="欄位=值", help="設定欄位，可重複")
    o.add_argument("--json", help="以 JSON 一次給所有欄位")
    o.set_defaults(func=cmd_op)
    b = sub.add_parser("batch", help="依序執行多個功能（JSON 檔：[{\"op\":…, \"params\":{…}}, …]）")
    b.add_argument("jobfile", help="工作清單 JSON 檔")
    b.set_defaults(func=cmd_batch)
    ol = sub.add_parser("ops", help="列出所有更多功能與欄位")
    ol.set_defaults(func=lambda a: __import__("video_ops").print_ops(), noffmpeg=True)

    args = ap.parse_args(argv)
    if not getattr(args, "noffmpeg", False):
        check_ffmpeg()
    args.func(args)


if __name__ == "__main__":
    main()
