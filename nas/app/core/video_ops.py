"""
奇奇828 影片工具 — 更多功能 (video_ops.py)

每個功能 = 一組欄位定義 (fields) + 一個執行函式 (run)。
GUI 會依欄位定義自動產生表單；命令列也能用：
  python video_tool.py op 功能代號 --set 欄位=值 --set 欄位=值 ...
  python video_tool.py ops            # 列出所有功能與欄位
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import video_tool as vt
import hwenc

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".gif", ".tif", ".tiff"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma", ".ac3"}
SUB_EXTS = {".srt", ".vtt"}


# ───────────────────────────── 欄位定義 ─────────────────────────────

def F(key, label, kind, default=None, options=None, hint="", show=None, lo=None, hi=None, step=None):
    """kind：video image audio subtitle images output outdir choice int float text url check time
             device_video device_audio"""
    return {"key": key, "label": label, "kind": kind, "default": default, "options": options or [],
            "hint": hint, "show": show, "lo": lo, "hi": hi, "step": step}


OUT = F("output", "輸出檔案", "output", "", hint="留空＝自動命名，存在原檔旁邊")
OUTDIR = F("output", "輸出資料夾", "outdir", "", hint="留空＝自動建立資料夾，放在原檔旁邊")


# ───────────────────────────── 共用工具 ─────────────────────────────

class OpError(Exception):
    pass


def need(p, key, what):
    v = p.get(key)
    if v in (None, "", []):
        raise OpError(f"請先選擇{what}。")
    if isinstance(v, str) and key not in ("url", "text") and not Path(v).exists():
        raise OpError(f"找不到檔案：{v}")
    return v


def num(p, key, default, cast=float):
    v = p.get(key, default)
    if v in (None, ""):
        return default
    try:
        return cast(v)
    except (TypeError, ValueError):
        raise OpError(f"「{key}」必須是數字：{v}")


def secs(p, key, default=0.0):
    v = p.get(key, default)
    if v in (None, ""):
        return default
    try:
        return vt.parse_time(v) if isinstance(v, str) else float(v)
    except SystemExit:
        raise OpError(f"時間格式不正確：{v}")


def even(x):
    x = int(round(x))
    return x - x % 2


unique = vt.unique


def out_path(p, src, suffix, ext):
    """使用者有指定就用指定的，否則：原檔名_suffix.ext（不覆蓋既有檔案）"""
    o = (p.get("output") or "").strip()
    if o:
        o = Path(o)
        if not o.suffix:
            o = o.with_suffix(ext)
    else:
        base = Path(src) if src else Path(default_save_dir()) / "output"
        folder = Path(p["output_dir"]) if p.get("output_dir") else base.parent
        folder.mkdir(parents=True, exist_ok=True)
        o = vt.auto_name(folder, base.stem, suffix, ext)
    if src and o.resolve() == Path(src).resolve():
        raise OpError("輸出檔不可以和輸入檔相同。")
    o.parent.mkdir(parents=True, exist_ok=True)
    return o


def out_dir(p, src, suffix):
    o = (p.get("output") or "").strip()
    if o:
        d = Path(o)
    else:
        base = Path(src)
        d = vt.auto_dir(base.parent, base.stem, suffix)
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_save_dir():
    home = Path.home()
    for name in ("Videos", "影片", "Movies"):
        if (home / name).is_dir():
            return home / name
    return home


def stamp():
    return time.strftime("%Y%m%d_%H%M%S")


def mux_args(out):
    return ["-movflags", "+faststart"] if Path(out).suffix.lower() in (".mp4", ".mov", ".m4v") else []


_ENC = None


def has_encoder(name):
    global _ENC
    if _ENC is None:
        try:
            _ENC = vt.run([vt.FFMPEG, "-hide_banner", "-encoders"],
                          capture_output=True, text=True).stdout
        except Exception:
            _ENC = ""
    return f" {name} " in _ENC


_VER = None


def ffmpeg_major():
    global _VER
    if _VER is None:
        try:
            out = vt.run([vt.FFMPEG, "-version"], capture_output=True, text=True).stdout
            m = re.search(r"version n?(\d+)\.", out)
            _VER = int(m.group(1)) if m else 7
        except Exception:
            _VER = 7
    return _VER


def script_arg(kind, graph, workdir):
    """很長的濾鏡寫成檔案，避免命令列太長。kind: filter_complex / vf / af"""
    f = Path(workdir) / f"{kind}.txt"
    f.write_text(graph, encoding="utf-8")
    if ffmpeg_major() >= 7:
        return [f"-/{kind}", str(f)]
    return {"filter_complex": ["-filter_complex_script", str(f)],
            "vf": ["-filter_script:v", str(f)], "af": ["-filter_script:a", str(f)]}[kind]


def esc_path(p):
    """給濾鏡參數用的路徑（例如 fontfile=...）"""
    s = str(Path(p).resolve()).replace("\\", "/")
    if "'" in s:
        raise OpError(f"路徑不能含有單引號 '：{s}")
    return "'" + s.replace(":", "\\:") + "'"


def q(s):
    """ffmpeg 單引號跳脫（給 sendcmd / 選項字串用）"""
    return "'" + s.replace("'", "'\\''") + "'"


def venc(ext, codec="h264", crf=None, preset="veryfast"):
    ext = ext.lower()
    if ext == ".webm":
        if has_encoder("libsvtav1"):
            return ["-c:v", "libsvtav1", "-crf", str(crf or 35), "-preset", "8", "-pix_fmt", "yuv420p"]
        if has_encoder("libvpx-vp9"):
            return ["-c:v", "libvpx-vp9", "-crf", str(crf or 32), "-b:v", "0", "-row-mt", "1",
                    "-deadline", "realtime", "-cpu-used", "8"]
        return ["-c:v", "libaom-av1", "-crf", str(crf or 35), "-cpu-used", "8", "-row-mt", "1"]
    if codec == "h265":
        args = ["-c:v", "libx265", "-crf", str(crf or 26), "-preset", preset, "-pix_fmt", "yuv420p",
                "-x265-params", "log-level=error"]
        if ext in (".mp4", ".mov", ".m4v"):
            args += ["-tag:v", "hvc1"]
        return args
    return hwenc.h264_args(crf or 20, preset)


def aenc(ext, bitrate="192k"):
    ext = ext.lower()
    if ext == ".webm":
        return ["-c:a", "libopus", "-b:a", "128k"]
    if ext == ".avi":
        return ["-c:a", "libmp3lame", "-b:a", bitrate]
    return ["-c:a", "aac", "-b:a", bitrate]


def info_of(path):
    info = vt.probe(path)
    info["disp_w"], info["disp_h"] = vt.display_size(info)
    return info


def media_duration(path):
    try:
        out = vt.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                      "-of", "default=nw=1:nk=1", str(path)],
                     capture_output=True, text=True, timeout=600).stdout.strip()
        d = float(out)
        if d > 0:
            return d
    except Exception:
        pass
    return vt.scan_duration(path)


LAST = {"expect": None}


def ffrun(cmd, total, outputs, cwd=None):
    """執行 ffmpeg 並顯示進度；outputs 為輸出檔清單或回傳清單的函式"""
    prog = vt.Progress(total)
    LAST["expect"] = None
    fn = outputs if callable(outputs) else (lambda: outputs)
    ok = prog.run(cmd, total, fn, cwd=cwd)
    prog.finish()
    if prog.stopped:
        print("已停止（已寫入的部分會保留）。", flush=True)
    if not ok:
        raise OpError("ffmpeg 執行失敗，請查看上方的錯誤訊息。")
    LAST["expect"] = total if (total and total > 0 and not prog.stopped) else None
    LAST["stopped"] = prog.stopped
    return prog


def base_cmd():
    return ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error"]


SOURCES = []


def done(out, prog=None):
    out = Path(out)
    extra = ""
    if out.is_file():
        extra = f"（{vt.human_size(out.stat().st_size)}）"
    elif out.is_dir():
        n = sum(1 for _ in out.iterdir())
        extra = f"（共 {n} 個檔案）"
    print(f"\n完成！輸出：{out}{extra}", flush=True)
    vt.announce_output(out)
    if out.is_dir():
        files = sorted(x for x in out.iterdir() if x.is_file())
        vt.verify_outputs([(x, None, None) for x in files], sources=SOURCES)
    else:
        exp = LAST["expect"] if out.suffix.lower() not in vt.IMAGE_OUT else None
        vt.verify_outputs([(out, exp, None)], sources=SOURCES)


def find_font():
    """找一個能顯示中文的字型"""
    cands = []
    if os.name == "nt":
        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        cands += [fonts / n for n in ("msjh.ttc", "msjhbd.ttc", "msyh.ttc", "mingliu.ttc",
                                      "simsun.ttc", "arialuni.ttf", "arial.ttf")]
    cands += sorted((vt._app_dir() / "fonts").glob("*.tt[fc]")) + sorted((vt._app_dir() / "fonts").glob("*.otf"))
    cands += [Path("/System/Library/Fonts/PingFang.ttc"), Path("/Library/Fonts/Arial Unicode.ttf")]
    for c in cands:
        if c.is_file():
            return c
    if shutil.which("fc-match"):
        try:
            out = subprocess.run(["fc-match", "-f", "%{file}", ":lang=zh-tw"],
                                 capture_output=True, text=True, timeout=10).stdout.strip()
            if out and Path(out).is_file():
                return Path(out)
        except Exception:
            pass
    for d in ("/usr/share/fonts", "/usr/local/share/fonts"):
        for f in Path(d).rglob("*CJK*") if Path(d).is_dir() else []:
            if f.suffix.lower() in (".ttc", ".ttf", ".otf"):
                return f
    raise OpError("找不到可以顯示中文的字型。請在程式旁建立 fonts 資料夾並放入 .ttf/.ttc 字型。")


COLORS = {"白色": "white", "黑色": "black", "黃色": "yellow", "紅色": "red", "藍色": "0x2196F3",
          "綠色": "0x4CAF50"}
POSITIONS = ["右下", "左下", "右上", "左上", "置中", "底部置中", "頂部置中"]


def pos_expr(pos, margin, ow="w", oh="h", tw="tw", th="th"):
    """回傳 (x, y) 運算式"""
    m = margin
    xs = {"左": f"{m}", "右": f"{ow}-{tw}-{m}", "中": f"({ow}-{tw})/2"}
    ys = {"上": f"{m}", "下": f"{oh}-{th}-{m}", "中": f"({oh}-{th})/2"}
    table = {"右下": ("右", "下"), "左下": ("左", "下"), "右上": ("右", "上"), "左上": ("左", "上"),
             "置中": ("中", "中"), "底部置中": ("中", "下"), "頂部置中": ("中", "上")}
    hx, vy = table.get(pos, ("右", "下"))
    return xs[hx], ys[vy]


# ───────────────────────────── 1. 轉檔與壓縮 ─────────────────────────────

FORMATS = {"MP4": ".mp4", "MKV": ".mkv", "MOV": ".mov", "WebM": ".webm", "AVI": ".avi"}


def op_convert(p):
    src = need(p, "input", "影片")
    ext = FORMATS.get(p.get("format"), ".mp4")
    info = info_of(src)
    out = out_path(p, src, "轉檔", ext)
    mode = p.get("mode", "自動")
    copy_ok = {
        ".mp4": ({"h264", "hevc", "av1", "mpeg4"}, {"aac", "mp3", "ac3", "alac", "opus", None}),
        ".mov": ({"h264", "hevc", "mpeg4", "prores", "mjpeg"}, {"aac", "mp3", "alac", "pcm_s16le", None}),
        ".mkv": (None, None),
        ".webm": ({"vp8", "vp9", "av1"}, {"opus", "vorbis", None}),
        ".avi": ({"mpeg4", "h264", "mjpeg", "msmpeg4v3"}, {"mp3", "ac3", "pcm_s16le", None}),
    }[ext]
    can_copy = (copy_ok[0] is None or info["vcodec"] in copy_ok[0]) and \
               (copy_ok[1] is None or info["acodec"] in copy_ok[1])
    total = info["duration"]
    common = base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?"]
    if mode == "自動" and can_copy:
        print("編碼相容 → 直接換容器（不重新編碼，速度很快）", flush=True)
        try:
            ffrun(common + ["-c", "copy"] + mux_args(out) + [str(out)], total, [out])
            return done(out)
        except OpError:
            print("直接換容器失敗，改用重新編碼…", flush=True)
    print("重新編碼中…", flush=True)
    ffrun(common + venc(ext) + aenc(ext) + mux_args(out) + [str(out)], total, [out])
    done(out)


QUALITY = {"高畫質（檔案較大）": (20, 23), "標準": (23, 27), "小檔案": (28, 31), "極小檔案": (32, 35)}
RES = {"原始大小": None, "4K (2160p)": 2160, "2K (1440p)": 1440, "1080p": 1080, "720p": 720,
       "480p": 480, "360p": 360}


def scale_filter(info, target_h):
    """把短邊縮到 target_h（直式影片也正確），不放大"""
    if not target_h:
        return None
    w, h = info["disp_w"], info["disp_h"]
    if min(w, h) <= target_h:
        return None
    return f"scale=-2:{target_h}" if w >= h else f"scale={target_h}:-2"


def op_compress(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    codec = "h265" if "H.265" in p.get("codec", "") else "h264"
    crf = QUALITY.get(p.get("quality"), (23, 27))[1 if codec == "h265" else 0]
    out = out_path(p, src, "壓縮", ".mp4")
    vf = scale_filter(info, RES.get(p.get("resolution")))
    target = num(p, "target_mb", 0.0)
    cmd = base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?"]
    if vf:
        cmd += ["-vf", vf]
    abit = p.get("audio_bitrate", "128k")
    if target > 0:
        total_kbit = target * 8 * 1024
        vkbps = int(total_kbit / max(info["duration"], 1) - int(abit.rstrip("k")))
        if vkbps < 100:
            raise OpError(f"目標大小 {target} MB 對這支影片太小了（影片長 {info['duration']:.0f} 秒），請調大。")
        print(f"目標 {target} MB → 影像位元率約 {vkbps} kbps", flush=True)
        enc = venc(".mp4", codec)
        i = enc.index("-crf")
        del enc[i:i + 2]
        cmd += enc + ["-b:v", f"{vkbps}k", "-maxrate", f"{int(vkbps * 1.5)}k", "-bufsize", f"{vkbps * 2}k"]
    else:
        cmd += venc(".mp4", codec, crf)
    cmd += ["-c:a", "aac", "-b:a", abit] + mux_args(out) + [str(out)]
    ffrun(cmd, info["duration"], [out])
    if compress_result(src, out, p):
        done(out)


def compress_result(src, out, p):
    """印出壓縮前後大小；壓縮後沒變小且設定要保留原檔時，刪掉輸出檔。回傳是否保留輸出檔。"""
    machine = os.environ.get("VIDEOTOOL_PROGRESS") == "machine"
    if LAST.get("stopped"):
        Path(out).unlink(missing_ok=True)
        print("已停止：刪除還沒壓縮完的檔案。", flush=True)
        if machine:
            print("@@RESULT stopped 0 0 -", flush=True)
        return False
    before = Path(src).stat().st_size
    after = Path(out).stat().st_size
    pct = after / before * 100 if before else 0
    keep_orig = p.get("skip_if_larger", False) in (True, "1", "true", "True")
    if after >= before and keep_orig:
        Path(out).unlink(missing_ok=True)
        print(f"⚠ 壓縮後 {vt.human_size(after)} 沒有比原檔 {vt.human_size(before)} 小，已刪除壓縮檔、保留原檔。"
              f"（可以改用較低的畫質／位元率）", flush=True)
        if os.environ.get("VIDEOTOOL_PROGRESS") == "machine":
            print(f"@@RESULT bigger {before} {after} -", flush=True)
        return False
    print(f"原始 {vt.human_size(before)} → 壓縮後 {vt.human_size(after)}（{pct:.0f}%，"
          f"{'省下 ' + vt.human_size(before - after) if after < before else '變大了'}）", flush=True)
    if os.environ.get("VIDEOTOOL_PROGRESS") == "machine":
        print(f"@@RESULT ok {before} {after} {out}", flush=True)
    return True


AUDIO_FMT = {"MP3（相容性最好）": (".mp3", "libmp3lame"), "M4A／AAC（同音質檔案較小）": (".m4a", "aac"),
             "Opus（檔案最小，新裝置才能播）": (".opus", "libopus")}
KEEP_FMT = {".mp3": "libmp3lame", ".m4a": "aac", ".aac": "aac", ".opus": "libopus", ".ogg": "libvorbis",
            ".wma": "wmav2"}


def op_compress_audio(p):
    src = need(p, "input", "音訊檔")
    d = media_duration(src)
    if d <= 0:
        raise OpError("無法讀取音訊長度，檔案可能損壞。")
    fmt = p.get("format", "MP3（相容性最好）")
    if fmt.startswith("維持"):
        ext = Path(src).suffix.lower()
        if ext not in KEEP_FMT:
            print(f"{ext} 無法維持原格式壓縮（無損或不支援），改存成 M4A。", flush=True)
            ext = ".m4a"
        codec = KEEP_FMT[ext]
    else:
        ext, codec = AUDIO_FMT.get(fmt, (".mp3", "libmp3lame"))
    target = num(p, "target_mb", 0.0)
    if target > 0:
        kbps = int(target * 8 * 1024 / d)
        if kbps < 8:
            raise OpError(f"目標大小 {target} MB 對這個檔案太小了（長 {vt.human_eta(d)}），請調大。")
        kbps = min(kbps, 320)
        bitrate = f"{kbps}k"
        print(f"目標 {target} MB → 位元率約 {bitrate}", flush=True)
    else:
        bitrate = p.get("bitrate", "128k")
    out = out_path(p, src, "壓縮", ext)
    cmd = base_cmd() + ["-i", src, "-map", "0:a:0", "-vn", "-map_metadata", "0", "-c:a", codec, "-b:a", bitrate]
    if p.get("channels", "").startswith("單聲道"):
        cmd += ["-ac", "1"]
    sr = p.get("samplerate", "維持原本")
    if sr[:5].isdigit():
        rate = int(sr[:5])
        if codec == "libopus" and rate not in (48000, 24000, 16000, 12000, 8000):
            pass  # Opus 只接受特定取樣率，維持預設
        else:
            cmd += ["-ar", str(rate)]
    ffrun(cmd + [str(out)], d, [out])
    if compress_result(src, out, p):
        done(out)


def run_batch(jobs, stopfile=None):
    """依序執行多個功能。jobs: [{"op": 名稱, "params": {...}}, ...]"""
    machine = os.environ.get("VIDEOTOOL_PROGRESS") == "machine"
    n = len(jobs)
    ok = fail = bigger = 0
    t0 = time.time()
    for i, job in enumerate(jobs, 1):
        if stopfile and os.path.exists(stopfile):
            print("已停止，剩下的檔案不處理。", flush=True)
            break
        name = Path(job["params"].get("input", f"第 {i} 個")).name
        print(f"\n━━━ 第 {i}/{n} 個：{name} ━━━", flush=True)
        if machine:
            print(f"@@BATCH {i} {n}", flush=True)
        try:
            run_op(job["op"], job["params"])
            ok += 1
        except (OpError, SystemExit) as e:
            msg = str(e) if str(e) else "處理失敗"
            print(f"✘ {name}：{msg}", flush=True)
            if machine:
                print(f"@@RESULT fail 0 0 -", flush=True)
            fail += 1
    print(f"\n全部完成：成功 {ok} 個" + (f"，失敗 {fail} 個" if fail else "") +
          f"，耗時 {vt.human_eta(time.time() - t0)}", flush=True)
    if fail:
        raise SystemExit(1)


def op_h265(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    out = out_path(p, src, "H265", ".mp4")
    a = ["-c:a", "copy"] if info["acodec"] == "aac" else ["-c:a", "aac", "-b:a", "192k"]
    before = Path(src).stat().st_size
    ffrun(base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?"] +
          venc(".mp4", "h265", num(p, "crf", 26, int), p.get("preset", "medium")) + a +
          mux_args(out) + [str(out)], info["duration"], [out])
    after = out.stat().st_size
    print(f"原始 {vt.human_size(before)} → {vt.human_size(after)}（{after / before * 100:.0f}%）", flush=True)
    done(out)


def op_resize(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    out = out_path(p, src, "解析度", Path(src).suffix.lower() if Path(src).suffix.lower() in (".mp4", ".mkv", ".mov") else ".mp4")
    choice = p.get("resolution", "1080p")
    if choice == "自訂":
        w, h = num(p, "width", 0, int), num(p, "height", 0, int)
        if w <= 0 and h <= 0:
            raise OpError("請輸入寬度或高度。")
        if w > 0 and h > 0:
            if p.get("keep_ratio", True) in (True, "1", "true", "True"):
                vf = f"scale={even(w)}:{even(h)}:force_original_aspect_ratio=decrease,pad={even(w)}:{even(h)}:(ow-iw)/2:(oh-ih)/2,setsar=1"
            else:
                vf = f"scale={even(w)}:{even(h)},setsar=1"
        else:
            vf = f"scale={even(w) if w > 0 else -2}:{even(h) if h > 0 else -2}"
    else:
        target = RES.get(choice)
        if not target:
            raise OpError("請選擇解析度。")
        w0, h0 = info["disp_w"], info["disp_h"]
        vf = f"scale=-2:{target}" if w0 >= h0 else f"scale={target}:-2"
    ffrun(base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?", "-vf", vf] +
          venc(out.suffix) + ["-c:a", "copy"] + mux_args(out) + [str(out)], info["duration"], [out])
    done(out)


def op_fps(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    fps = p.get("fps", "30")
    fps = num(p, "custom_fps", 30) if fps == "自訂" else float(fps)
    out = out_path(p, src, f"{fps:g}fps", ".mp4")
    vf = f"minterpolate=fps={fps:g}:mi_mode=mci:mc_mode=aobmc:vsbmc=1" if p.get("smooth") in (True, "1", "true", "True") else f"fps={fps:g}"
    if "minterpolate" in vf:
        print("平滑補幀運算量很大，會比較慢。", flush=True)
    ffrun(base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?", "-vf", vf] +
          venc(".mp4") + ["-c:a", "copy"] + mux_args(out) + [str(out)], info["duration"], [out])
    done(out)


# ───────────────────────────── 2. 剪輯與畫面 ─────────────────────────────

RATIOS = {"9:16 直式（Reels / Shorts / TikTok）": (9, 16), "1:1 正方形": (1, 1), "4:5 （IG 貼文）": (4, 5),
          "16:9 橫式": (16, 9), "4:3": (4, 3), "21:9 寬銀幕": (21, 9)}


def op_crop(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    W, H = info["disp_w"], info["disp_h"]
    ratio = p.get("ratio", "9:16 直式（Reels / Shorts / TikTok）")
    if ratio == "自訂範圍":
        cw, ch = even(num(p, "w", W, int)), even(num(p, "h", H, int))
        x, y = num(p, "x", 0, int), num(p, "y", 0, int)
        if cw <= 0 or ch <= 0 or x + cw > W or y + ch > H:
            raise OpError(f"裁切範圍超出畫面（影片是 {W}x{H}）。")
    else:
        a, b = RATIOS[ratio]
        if W / H > a / b:
            ch, cw = even(H), even(H * a / b)
        else:
            cw, ch = even(W), even(W * b / a)
        pos = p.get("position", "置中")
        x = {"靠左／靠上": 0, "置中": (W - cw) // 2, "靠右／靠下": W - cw}[pos]
        y = {"靠左／靠上": 0, "置中": (H - ch) // 2, "靠右／靠下": H - ch}[pos]
    print(f"原始畫面 {W}x{H} → 裁切 {cw}x{ch}（從 {x},{y} 開始）", flush=True)
    out = out_path(p, src, "裁切", ".mp4")
    ffrun(base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?", "-vf", f"crop={cw}:{ch}:{x}:{y}"] +
          venc(".mp4") + ["-c:a", "copy"] + mux_args(out) + [str(out)], info["duration"], [out])
    done(out)


ROTATE = {"順時針 90°": "transpose=1", "逆時針 90°": "transpose=2", "180°": "transpose=1,transpose=1",
          "水平翻轉（鏡像）": "hflip", "垂直翻轉（上下顛倒）": "vflip"}


def op_rotate(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    vf = ROTATE.get(p.get("action"), "transpose=1")
    out = out_path(p, src, "旋轉", ".mp4")
    ffrun(base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?", "-vf", vf] +
          venc(".mp4") + ["-c:a", "copy"] + mux_args(out) + [str(out)], info["duration"], [out])
    done(out)


def atempo_chain(f):
    parts = []
    while f > 2.0:
        parts.append("atempo=2.0")
        f /= 2.0
    while f < 0.5:
        parts.append("atempo=0.5")
        f /= 0.5
    parts.append(f"atempo={f:.6f}")
    return ",".join(parts)


def op_speed(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    f = p.get("factor", "2")
    f = num(p, "custom", 1.5) if f == "自訂" else float(f.rstrip("x倍"))
    if not 0.1 <= f <= 16:
        raise OpError("速度倍率請介於 0.1 ~ 16。")
    out = out_path(p, src, f"{f:g}倍速", ".mp4")
    cmd = base_cmd() + ["-i", src]
    keep_audio = p.get("audio", True) in (True, "1", "true", "True") and info["acodec"]
    if keep_audio:
        cmd += ["-filter_complex", f"[0:v:0]setpts=PTS/{f}[v];[0:a:0]{atempo_chain(f)}[a]",
                "-map", "[v]", "-map", "[a]"] + venc(".mp4") + aenc(".mp4")
    else:
        cmd += ["-map", "0:v:0", "-vf", f"setpts=PTS/{f}", "-an"] + venc(".mp4")
    ffrun(cmd + mux_args(out) + [str(out)], info["duration"] / f, [out])
    done(out)


def op_reverse(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    if info["duration"] > 120:
        print("提醒：倒轉需要把整段影片載入記憶體，影片超過 2 分鐘可能很慢或記憶體不足，"
              "建議先用「分割」切成短段。", flush=True)
    out = out_path(p, src, "倒轉", ".mp4")
    cmd = base_cmd() + ["-i", src, "-map", "0:v:0", "-vf", "reverse"]
    if info["acodec"] and p.get("audio", True) in (True, "1", "true", "True"):
        cmd += ["-map", "0:a:0", "-af", "areverse"] + aenc(".mp4")
    else:
        cmd += ["-an"]
    ffrun(cmd + venc(".mp4") + mux_args(out) + [str(out)], info["duration"], [out])
    done(out)


def op_color(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    b = num(p, "brightness", 0.0)
    c = num(p, "contrast", 1.0)
    s = num(p, "saturation", 1.0)
    g = num(p, "gamma", 1.0)
    if p.get("grayscale") in (True, "1", "true", "True"):
        s = 0.0
    vf = f"eq=brightness={b:g}:contrast={c:g}:saturation={s:g}:gamma={g:g}"
    if num(p, "sharpen", 0.0) > 0:
        vf += f",unsharp=5:5:{num(p, 'sharpen', 0.0):g}"
    out = out_path(p, src, "調色", ".mp4")
    ffrun(base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?", "-vf", vf] +
          venc(".mp4") + ["-c:a", "copy"] + mux_args(out) + [str(out)], info["duration"], [out])
    done(out)


def op_watermark(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    W, H = info["disp_w"], info["disp_h"]
    out = out_path(p, src, "浮水印", ".mp4")
    pos = p.get("position", "右下")
    opacity = min(max(num(p, "opacity", 0.8), 0.05), 1.0)
    margin = int(min(W, H) * 0.03)
    work = tempfile.mkdtemp(prefix="videotool_")
    try:
        if p.get("mode", "文字") == "文字":
            text = (p.get("text") or "").strip()
            if not text:
                raise OpError("請輸入浮水印文字。")
            tf = Path(work) / "wm.txt"
            tf.write_text(text, encoding="utf-8")
            size = num(p, "font_size", 0, int) or max(int(min(W, H) / 18), 12)
            color = COLORS.get(p.get("color", "白色"), "white")
            x, y = pos_expr(pos, margin)
            vf = (f"drawtext=fontfile={esc_path(find_font())}:textfile={esc_path(tf)}:expansion=none:"
                  f"fontsize={size}:fontcolor={color}@{opacity:g}:borderw={max(size // 16, 1)}:"
                  f"bordercolor=black@{opacity * 0.6:g}:x={x}:y={y}")
            cmd = base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?", "-vf", vf]
        else:
            img = need(p, "image", "浮水印圖片")
            pct = min(max(num(p, "image_size", 15), 1), 100)
            iw = even(W * pct / 100)
            x, y = pos_expr(pos, margin, "main_w", "main_h", "overlay_w", "overlay_h")
            fc = (f"[1:v]scale={iw}:-1,format=rgba,colorchannelmixer=aa={opacity:g}[wm];"
                  f"[0:v:0][wm]overlay=x={x}:y={y}:format=auto[v]")
            cmd = base_cmd() + ["-i", src, "-i", img, "-filter_complex", fc, "-map", "[v]", "-map", "0:a?"]
        ffrun(cmd + venc(".mp4") + ["-c:a", "copy"] + mux_args(out) + [str(out)], info["duration"], [out])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    done(out)


def op_fade(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    d = info["duration"]
    fi, fo = num(p, "fade_in", 1.0), num(p, "fade_out", 1.0)
    if fi + fo > d:
        raise OpError(f"淡入＋淡出時間（{fi + fo:g} 秒）超過影片長度（{d:.1f} 秒）。")
    color = "white" if p.get("color") == "白色" else "black"
    vf, af = [], []
    if fi > 0:
        vf.append(f"fade=t=in:st=0:d={fi:g}:color={color}")
        af.append(f"afade=t=in:st=0:d={fi:g}")
    if fo > 0:
        vf.append(f"fade=t=out:st={d - fo:.3f}:d={fo:g}:color={color}")
        af.append(f"afade=t=out:st={d - fo:.3f}:d={fo:g}")
    if not vf:
        raise OpError("淡入和淡出時間不能都是 0。")
    out = out_path(p, src, "淡入淡出", ".mp4")
    cmd = base_cmd() + ["-i", src, "-map", "0:v:0", "-vf", ",".join(vf)] + venc(".mp4")
    if info["acodec"]:
        cmd += ["-map", "0:a:0"]
        cmd += (["-af", ",".join(af)] + aenc(".mp4")) if p.get("audio", True) in (True, "1", "true", "True") else ["-c:a", "copy"]
    ffrun(cmd + mux_args(out) + [str(out)], d, [out])
    done(out)


# ───────────────────────────── 3. 聲音 ─────────────────────────────

AFORMATS = {"MP3": (".mp3", ["-c:a", "libmp3lame"]), "M4A (AAC)": (".m4a", ["-c:a", "aac"]),
            "WAV（無損，很大）": (".wav", ["-c:a", "pcm_s16le"]), "FLAC（無損壓縮）": (".flac", ["-c:a", "flac"]),
            "OPUS": (".opus", ["-c:a", "libopus"])}
COPY_EXT = {"aac": ".m4a", "mp3": ".mp3", "opus": ".opus", "vorbis": ".ogg", "flac": ".flac",
            "ac3": ".ac3", "alac": ".m4a"}


def op_extract_audio(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    if not info["acodec"]:
        raise OpError("這支影片沒有聲音。")
    fmt = p.get("format", "MP3")
    if fmt == "原始音訊（不轉碼，最快）":
        ext = COPY_EXT.get(info["acodec"], ".mka")
        codec = ["-c:a", "copy"]
    else:
        ext, codec = AFORMATS[fmt]
        if ext in (".mp3", ".m4a", ".opus"):
            codec = codec + ["-b:a", p.get("bitrate", "192k")]
    out = out_path(p, src, "音訊", ext)
    ffrun(base_cmd() + ["-i", src, "-map", "0:a:0", "-vn"] + codec + [str(out)], info["duration"], [out])
    done(out)


def op_audio_replace(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    mode = p.get("mode", "消音（移除聲音）")
    ext = Path(src).suffix.lower() if Path(src).suffix.lower() in (".mp4", ".mkv", ".mov") else ".mp4"
    d = info["duration"]
    if mode.startswith("消音"):
        out = out_path(p, src, "消音", ext)
        ffrun(base_cmd() + ["-i", src, "-map", "0:v:0", "-c:v", "copy", "-an"] + mux_args(out) + [str(out)],
              d, [out])
        return done(out)
    music = need(p, "music", "背景音樂")
    mv = num(p, "music_volume", 1.0)
    loop = p.get("loop", True) in (True, "1", "true", "True")
    fade = num(p, "fade_out", 2.0)
    cmd = base_cmd() + ["-i", src] + (["-stream_loop", "-1"] if loop else []) + ["-i", music]
    mchain = f"volume={mv:g}"
    if fade > 0 and d > fade:
        mchain += f",afade=t=out:st={d - fade:.3f}:d={fade:g}"
    if mode.startswith("換成") or not info["acodec"]:
        fc = f"[1:a:0]{mchain},atrim=0:{d:.3f}[a]"
        suffix = "換音樂"
    else:
        ov = num(p, "orig_volume", 1.0)
        fc = (f"[0:a:0]volume={ov:g}[a0];[1:a:0]{mchain},atrim=0:{d:.3f}[a1];"
              f"[a0][a1]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
        suffix = "加音樂"
    out = out_path(p, src, suffix, ext)
    cmd += ["-filter_complex", fc, "-map", "0:v:0", "-map", "[a]", "-c:v", "copy"] + aenc(ext) + \
           ["-t", f"{d:.3f}"] + mux_args(out) + [str(out)]
    ffrun(cmd, d, [out])
    done(out)


def op_volume(p):
    src = need(p, "input", "影片或音訊")
    is_audio = Path(src).suffix.lower() in AUDIO_EXTS
    d = media_duration(src)
    mode = p.get("mode", "調整倍率")
    if mode.startswith("自動"):
        af = "loudnorm=I=-16:TP=-1.5:LRA=11"
        suffix = "音量平衡"
    else:
        f = num(p, "factor", 1.5)
        af = f"volume={f:g}"
        suffix = f"音量{f:g}倍"
    ext = Path(src).suffix.lower()
    if is_audio:
        out = out_path(p, src, suffix, ext if ext in (".mp3", ".m4a", ".wav", ".flac") else ".m4a")
        codec = {".mp3": ["-c:a", "libmp3lame", "-b:a", "192k"], ".wav": ["-c:a", "pcm_s16le"],
                 ".flac": ["-c:a", "flac"]}.get(out.suffix, ["-c:a", "aac", "-b:a", "192k"])
        cmd = base_cmd() + ["-i", src, "-map", "0:a:0", "-af", af] + codec + [str(out)]
    else:
        if not info_of(src)["acodec"]:
            raise OpError("這支影片沒有聲音。")
        out = out_path(p, src, suffix, ext if ext in (".mp4", ".mkv", ".mov") else ".mp4")
        cmd = base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-af", af] + \
              aenc(out.suffix) + mux_args(out) + [str(out)]
    ffrun(cmd, d, [out])
    done(out)


def op_image_audio(p):
    img = need(p, "image", "圖片")
    music = need(p, "audio", "音訊")
    d = media_duration(music)
    if d <= 0:
        raise OpError("無法讀取音訊長度。")
    res = RES.get(p.get("resolution"), None)
    vf = "scale=trunc(iw/2)*2:trunc(ih/2)*2,format=yuv420p"
    if res:
        vf = f"scale=-2:{res}," + vf
    out = out_path(p, music, "影片", ".mp4")
    ffrun(base_cmd() + ["-loop", "1", "-framerate", "25", "-i", img, "-i", music,
                        "-map", "0:v", "-map", "1:a:0", "-vf", vf, "-c:v", "libx264", "-tune", "stillimage",
                        "-preset", "veryfast", "-crf", "23", "-c:a", "aac", "-b:a", "192k",
                        "-t", f"{d:.3f}"] + mux_args(out) + [str(out)], d, [out])
    done(out)


# ───────────────────────────── 4. 圖片與動圖 ─────────────────────────────

def op_snapshot(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    d = info["duration"]
    fmt = ".png" if p.get("format") == "PNG（無損）" else ".jpg"
    q_args = ["-q:v", "2"] if fmt == ".jpg" else []
    mode = p.get("mode", "指定時間截一張")
    if mode == "指定時間截一張":
        t = secs(p, "time", 0.0)
        if t >= d:
            raise OpError(f"時間超出影片長度（{vt.fmt_time(d)}）。")
        out = out_path(p, src, "截圖", fmt)
        ffrun(base_cmd() + ["-ss", f"{t:.3f}", "-i", src, "-frames:v", "1"] + q_args + [str(out)], 0, [out])
        return done(out)
    folder = out_dir(p, src, "截圖")
    if mode == "每隔幾秒截一張":
        iv = num(p, "interval", 5.0)
        vf = f"fps=1/{iv:g}"
    else:
        n = num(p, "count", 10, int)
        vf = f"fps={n}/{d:.3f}"
    pattern = folder / vt.part_pattern(Path(src).stem, fmt)
    ffrun(base_cmd() + ["-i", src, "-vf", vf] + q_args + [str(pattern)], d,
          lambda: folder.glob(f"*{fmt}"))
    done(folder)


def op_gif(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    st = secs(p, "start", 0.0)
    dur = secs(p, "duration", 5.0)
    if st >= info["duration"]:
        raise OpError("開始時間超出影片長度。")
    dur = min(dur, info["duration"] - st)
    width = p.get("width", "480")
    fps = num(p, "fps", 12, int)
    scale = f",scale={int(width)}:-1:flags=lanczos" if width != "原始" else ""
    out = out_path(p, src, "動圖", ".gif")
    fc = (f"[0:v:0]fps={fps}{scale},split[a][b];[a]palettegen=stats_mode=diff[pal];"
          f"[b][pal]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle")
    loop = "0" if p.get("loop", True) in (True, "1", "true", "True") else "-1"
    ffrun(base_cmd() + ["-ss", f"{st:.3f}", "-t", f"{dur:.3f}", "-i", src, "-filter_complex", fc,
                        "-loop", loop, str(out)], dur, [out])
    done(out)


def op_contact_sheet(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    d = info["duration"]
    cols, rows = num(p, "cols", 4, int), num(p, "rows", 4, int)
    n = cols * rows
    total_w = num(p, "width", 1600, int)
    tw = even((total_w - (cols + 1) * 6) / cols)
    out = out_path(p, src, "縮圖牆", ".jpg")
    vf = f"fps={n}/{d:.3f},scale={tw}:-2"
    if p.get("timestamp", True) in (True, "1", "true", "True"):
        try:
            font = esc_path(sub_font(p.get("font")))
            fs = max(tw // 14, 10)
            vf += (f",drawtext=fontfile={font}:text='%{{pts\\:hms}}':fontsize={fs}:fontcolor=white:"
                   f"box=1:boxcolor=black@0.55:boxborderw=4:x=w-tw-6:y=h-th-6")
        except OpError:
            pass
    vf += f",tile={cols}x{rows}:padding=6:margin=6:color=white"
    ffrun(base_cmd() + ["-i", src, "-vf", vf, "-frames:v", "1", "-q:v", "2", str(out)], d, [out])
    done(out)


SLIDE_RES = {"1920x1080 橫式": (1920, 1080), "1280x720 橫式": (1280, 720),
             "1080x1920 直式": (1080, 1920), "1080x1080 正方形": (1080, 1080)}


def op_slideshow(p):
    imgs = p.get("images") or []
    if isinstance(imgs, str):
        imgs = [imgs]
    files = []
    for it in imgs:
        it = Path(it)
        if it.is_dir():
            files += sorted(x for x in it.iterdir() if x.suffix.lower() in IMAGE_EXTS)
        elif it.is_file():
            files.append(it)
    if not files:
        raise OpError("請先選擇圖片（可以選多張或整個資料夾）。")
    sec = max(num(p, "seconds", 3.0), 0.5)
    W, H = SLIDE_RES.get(p.get("resolution"), (1920, 1080))
    trans = p.get("transition", "淡入淡出")
    td = 0.0 if trans == "無" or len(files) < 2 else min(num(p, "transition_duration", 0.8), sec / 2)
    xf = {"淡入淡出": "fade", "溶解": "dissolve", "向左滑動": "slideleft", "向上滑動": "slideup",
          "圓形展開": "circleopen", "擦除": "wipeleft"}.get(trans, "fade")
    total = len(files) * sec - (len(files) - 1) * td
    work = tempfile.mkdtemp(prefix="videotool_")
    out = out_path(p, str(files[0].parent / "幻燈片"), "影片", ".mp4")
    try:
        cmd = base_cmd()
        for f in files:
            cmd += ["-loop", "1", "-framerate", "25", "-t", f"{sec:.3f}", "-i", str(f)]
        music = p.get("music")
        if music:
            cmd += ["-stream_loop", "-1", "-i", music]
        parts = []
        for i in range(len(files)):
            parts.append(f"[{i}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                         f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1,fps=25,format=yuv420p,"
                         f"settb=AVTB[s{i}]")
        if td > 0:
            last = "s0"
            for i in range(1, len(files)):
                off = i * (sec - td)
                parts.append(f"[{last}][s{i}]xfade=transition={xf}:duration={td:.3f}:offset={off:.3f}[x{i}]")
                last = f"x{i}"
            vout = last
        else:
            parts.append("".join(f"[s{i}]" for i in range(len(files))) + f"concat=n={len(files)}:v=1:a=0[cat]")
            vout = "cat"
        maps = ["-map", f"[{vout}]"]
        if music:
            parts.append(f"[{len(files)}:a:0]atrim=0:{total:.3f},afade=t=out:st={max(total - 2, 0):.3f}:d=2[a]")
            maps += ["-map", "[a]", "-c:a", "aac", "-b:a", "192k"]
        cmd += script_arg("filter_complex", ";".join(parts), work) + maps + \
               hwenc.h264_args(20, "veryfast") + ["-t", f"{total:.3f}"] + mux_args(out) + [str(out)]
        print(f"共 {len(files)} 張圖片，每張 {sec:g} 秒，影片長度約 {vt.fmt_time(total)}", flush=True)
        ffrun(cmd, total, [out])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    done(out)


# ───────────────────────────── 5. 字幕 ─────────────────────────────

def parse_subs(path):
    """讀 SRT / VTT，回傳 [(開始秒, 結束秒, [行...]), ...]"""
    return parse_subs_text(decode_text(Path(path).read_bytes()))


def decode_text(raw):
    """判斷文字檔編碼。UTF-16 只在有 BOM 時才用（否則任何資料都能「解碼成功」變成亂碼）；
    幾乎是 UTF-8、只有少數壞字（whisper 偶爾把中文字切一半）時仍當 UTF-8 讀。"""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    for enc in ("utf-8-sig", "cp950", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    u = raw.decode("utf-8-sig", "replace")
    if u.count("\ufffd") <= max(len(u) // 200, 3):
        return u
    return raw.decode("latin-1")


def parse_subs_text(text):
    text = text.replace("\ufffd", "").replace("\r\n", "\n").replace("\r", "\n")
    cues = []
    tre = re.compile(r"(\d+:)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(\d+:)?(\d{1,2}):(\d{2})[.,](\d{1,3})")

    def tosec(h, m, s, ms):
        return (int(h[:-1]) if h else 0) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000

    for block in re.split(r"\n\s*\n", text):
        lines = [l for l in block.split("\n")]
        for i, line in enumerate(lines):
            m = tre.search(line)
            if m:
                st = tosec(*m.group(1, 2, 3, 4))
                en = tosec(*m.group(5, 6, 7, 8))
                body = [re.sub(r"<[^>]+>|\{[^}]*\}", "", l).strip() for l in lines[i + 1:]]
                body = [l for l in body if l]
                if body and en > st:
                    cues.append((st, en, body))
                break
    return sorted(cues)


def op_subtitle_burn(p):
    src = need(p, "input", "影片")
    sub = need(p, "subtitle", "字幕檔")
    info = info_of(src)
    W, H = info["disp_w"], info["disp_h"]
    cues = parse_subs(sub)
    if not cues:
        raise OpError("字幕檔裡沒有讀到任何字幕（支援 .srt / .vtt）。")
    size = num(p, "font_size", 0, int) or max(int(H / 18), 14)
    color = COLORS.get(p.get("color", "白色"), "white")
    style = p.get("style", "半透明黑底")
    box = style == "半透明黑底" if "style" in p else p.get("box", True) in (True, "1", "true", "True")
    top = p.get("position") == "頂部"
    margin = int(H * num(p, "margin", 5) / 100)
    ocol = COLORS.get(p.get("outline_color", "黑色"), "black")
    ow = num(p, "outline", 0, int) or max(size // 12, 2)
    lh = int(size * 1.45)
    nlines = 3
    work = tempfile.mkdtemp(prefix="videotool_")
    try:
        font = esc_path(find_font())
        cmds = []
        for st, en, lines in cues:
            if len(lines) > nlines:
                lines = lines[:nlines - 1] + [" ".join(lines[nlines - 1:])]
            enter, leave = [], []
            n = len(lines)
            for slot in range(nlines):
                # 底部對齊：slot 0 是最下面一行
                idx = (n - 1 - slot) if not top else slot
                t = lines[idx] if 0 <= idx < n else " "
                a = 1 if 0 <= idx < n else 0
                enter.append(f"drawtext@l{slot} reinit {q('text=' + q(t) + f':alpha={a}')}")
                leave.append(f"drawtext@l{slot} reinit {q('text=' + q(' ') + ':alpha=0')}")
            cmds.append(f"{st:.3f}-{en:.3f} " + ", ".join("[enter] " + e for e in enter) + ", " +
                        ", ".join("[leave] " + l for l in leave) + ";")
        cf = Path(work) / "subs_cmd.txt"
        cf.write_text("\n".join(cmds) + "\n", encoding="utf-8")
        chain = [f"sendcmd=f={esc_path(cf)}"]
        for slot in range(nlines):
            y = f"{margin + slot * lh}" if top else f"h-{margin}-{(slot + 1) * lh}+({lh}-th)/2"
            if box:
                boxp = f":box=1:boxcolor=black@0.55:boxborderw={max(size // 5, 3)}"
            elif style == "陰影":
                boxp = f":shadowx={max(size // 16, 2)}:shadowy={max(size // 16, 2)}:shadowcolor=black@0.7"
            elif style == "沒有外框":
                boxp = ""
            else:
                boxp = f":borderw={ow}:bordercolor={ocol}"
            chain.append(f"drawtext@l{slot}=fontfile={font}:text=' ':expansion=none:alpha=0:"
                         f"fontsize={size}:fontcolor={color}{boxp}:x=(w-tw)/2:y={y}")
        graph = ",".join(chain)
        if p.get("make") == "只做預覽圖":
            # 預覽：找指定時間（或第一句）的字幕，輸出一張 PNG
            t = secs(p, "preview_time", 0.0)
            hit = next((c for c in cues if c[0] <= t <= c[1]), None) or cues[0]
            t = t if hit[0] <= t <= hit[1] else (hit[0] + hit[1]) / 2
            dur = info.get("duration") or 0
            if dur and t > dur - 0.2:                 # 影片比預覽時間短：改抓結尾前一點的畫面
                t = max(0.0, dur - 0.5)
            out = out_path(p, src, "字幕預覽", ".png")
            # -copyts：跳到指定時間但保留原本的時間碼，字幕的出現時間才會對
            vt.run(base_cmd() + ["-ss", f"{t:.3f}", "-copyts", "-i", src] + script_arg("vf", graph, work) +
                   ["-frames:v", "1", "-update", "1", str(out)], capture_output=True)
            if not Path(out).is_file():
                raise OpError("產生預覽圖失敗。")
            print(f"預覽時間 {vt.fmt_time(t)}：{' '.join(hit[2])}", flush=True)
            print("看起來不錯的話，把「要做什麼」改成「完整影片」再按開始。", flush=True)
            done(out)
            try:
                if os.name == "nt":
                    os.startfile(str(out))
            except OSError:
                pass
            return
        out = out_path(p, src, "字幕", ".mp4")
        print(f"共 {len(cues)} 句字幕", flush=True)
        ffrun(base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?"] + script_arg("vf", graph, work) +
              venc(".mp4") + ["-c:a", "copy"] + mux_args(out) + [str(out)], info["duration"], [out])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    done(out)


SUB_FONTS = {"微軟正黑體": "msjh.ttc", "微軟正黑體（粗）": "msjhbd.ttc", "標楷體": "kaiu.ttf", "新細明體": "mingliu.ttc",
             "微軟雅黑（簡體）": "msyh.ttc", "Arial（英文）": "arial.ttf"}
SUB_STYLES = ["半透明黑底", "外框", "陰影", "沒有外框"]


def sub_font(name):
    """字幕字型：Windows 字型資料夾或程式旁的 fonts 資料夾；找不到就用預設中文字型"""
    if name and name not in SUB_FONTS:          # 自訂：fonts 資料夾裡的檔名
        for d in (vt._app_dir() / "fonts",):
            f = d / name
            if f.is_file():
                return f
    fn = SUB_FONTS.get(name)
    if fn and os.name == "nt":
        f = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / fn
        if f.is_file():
            return f
        f = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts" / fn
        if f.is_file():
            return f
    return find_font()


def font_choices():
    extra = []
    d = vt._app_dir() / "fonts"
    if d.is_dir():
        extra = sorted(f.name for f in d.iterdir() if f.suffix.lower() in (".ttf", ".ttc", ".otf"))
    return list(SUB_FONTS) + extra


LANGS = {"中文": "chi", "英文": "eng", "日文": "jpn", "韓文": "kor"}


def op_subtitle_track(p):
    src = need(p, "input", "影片")
    sub = need(p, "subtitle", "字幕檔")
    info = info_of(src)
    ext = Path(src).suffix.lower()
    ext = ext if ext in (".mp4", ".mkv", ".mov") else ".mkv"
    out = out_path(p, src, "含字幕", ext)
    scodec = "mov_text" if ext in (".mp4", ".mov") else "srt"
    lang = LANGS.get(p.get("language", "中文"), "chi")
    # 字幕檔可能是 Big5 等編碼，先轉成 UTF-8
    work = tempfile.mkdtemp(prefix="videotool_")
    try:
        raw = Path(sub).read_bytes()
        for enc in ("utf-8-sig", "utf-16", "cp950", "gb18030", "latin-1"):
            try:
                txt = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        sub_utf8 = Path(work) / ("sub" + Path(sub).suffix.lower())
        sub_utf8.write_text(txt, encoding="utf-8")
        cmd = base_cmd() + ["-i", src, "-i", str(sub_utf8), "-map", "0:v", "-map", "0:a?", "-map", "1:0",
                            "-c:v", "copy", "-c:a", "copy", "-c:s", scodec, "-metadata:s:s:0", f"language={lang}"]
        if p.get("default", True) in (True, "1", "true", "True"):
            cmd += ["-disposition:s:0", "default"]
        ffrun(cmd + mux_args(out) + [str(out)], info["duration"], [out])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("提示：播放時在播放器的「字幕」選單開啟。", flush=True)
    done(out)


def op_translate_subs(p):
    import sub_translate as st
    src = need(p, "input", "字幕檔")
    cues = st.load_subs(src)
    if not cues:
        raise OpError("字幕檔裡沒有讀到任何字幕（請確認是 SRT 或 VTT）。")
    target = st.TARGETS.get(p.get("target"), "zh-TW")
    source = st.SOURCES.get(p.get("source"), "auto")
    layout = p.get("layout") or st.LAYOUTS[0]
    ext = ".vtt" if Path(src).suffix.lower() == ".vtt" else ".srt"
    if (p.get("output") or "").strip():
        out = out_path(p, src, st.lang_suffix(target), ext)
    else:                       # 影片.srt → 影片.zh-TW.srt（播放器會認得語言）
        folder = Path(p["output_dir"]) if p.get("output_dir") else Path(src).parent
        base = Path(src).stem.split(".")[0]
        out = folder / f"{base}.{st.lang_suffix(target)}{ext}"
        k = 2
        while out.exists():
            out = folder / f"{base}.{st.lang_suffix(target)}.{k}{ext}"
            k += 1
    print(f"字幕：{Path(src).name}（{len(cues)} 句）")
    print(f"翻譯成：{p.get('target')}　｜　{layout}")
    print("提示：使用 Google 翻譯，字幕文字會傳送到 Google；需要網路。", flush=True)
    sf = os.environ.get("VIDEOTOOL_STOPFILE")
    t0 = time.time()

    def prog(done, total):
        pct = done / max(total, 1) * 100
        el = time.time() - t0
        eta = el / max(done, 1) * (total - done)
        print(f"@@PROGRESS {pct:.1f} 0 0 {eta:.0f} - 0", flush=True)
        print(f"已翻譯 {done}/{total} 句", flush=True)
    try:
        res = st.translate_cues(cues, target, source, layout, prog, lambda: bool(sf and os.path.exists(sf)))
    except RuntimeError as e:
        raise OpError(str(e) + "\n請確認網路正常；翻譯太多次被暫時限制時，等幾分鐘再試。")
    st.save_subs(out, res)
    print("\n預覽前 3 句：")
    for c in res[:3]:
        print("  " + c[2].replace("\n", "　／　"))
    print(f"\n完成！字幕檔：{out}（共 {len(res)} 句，用時 {time_text(time.time() - t0)}）", flush=True)
    vt.announce_output(out)


SPEECH_LANGS = {"自動偵測": "auto", "中文（國語）": "zh", "英文": "en", "日文": "ja", "韓文": "ko",
                "粵語": "yue", "台語／閩南語（以中文字輸出，準確度有限）": "zh", "泰文": "th", "越南文": "vi",
                "印尼文": "id", "西班牙文": "es", "法文": "fr", "德文": "de", "俄文": "ru"}
SUB_FMTS = {"SRT（最通用）": "srt", "VTT（網頁用）": "vtt", "TXT（純文字，沒有時間）": "txt", "LRC（歌詞）": "lrc"}
ZH_OUT = ["繁體中文（台灣用語）", "不轉換（照辨識結果）"]
SPEED_MODES = ["快速（建議，比最準確模式快 2~4 倍）", "最準確（較慢）"]
SUB_AFTER = ["只產生字幕檔", "同時加入字幕軌到影片（可開關，很快）", "同時把字幕燒進畫面（要重新編碼）"]


def prompt_echoed(text, prompt):
    """whisper 聽不清楚時常會把提示詞原封不動吐出來"""
    norm = lambda x: re.sub(r"[\s，。、,.!?！？:：;；\-\d>]+", "", x)
    pr = norm(prompt)
    body = norm(re.sub(r"\d+:\d+:\d+[.,]\d+", "", text))
    if not pr or not body:
        return False
    frags = {pr[i:i + 5] for i in range(0, max(len(pr) - 4, 1))}
    return any(f in body for f in frags)


_CJK = "\u3400-\u9fff\uf900-\ufaff"


def zh_punct(text):
    """中文字之間的半形標點改成全形"""
    for a, b in ((",", "，"), ("?", "？"), ("!", "！"), (";", "；"), (":", "：")):
        text = re.sub(rf"(?<=[{_CJK}])\s*{re.escape(a)}\s*", b, text)
    text = re.sub(rf"(?<=[{_CJK}])\.(?=\s|$)", "。", text, flags=re.M)
    return text


# whisper 在靜音、音樂或結尾時常「幻聽」出的固定句子（來自訓練資料裡的字幕署名）
HALLU = [r"字幕由\s*Amara\.org\s*社(區|群)提供", r"(請|请)不吝(點|点)(贊|赞)", r"明(鏡|镜)與(點點|点点)(欄|栏)目",
         r"(優優|优优)(獨|独)播(劇|剧)場", r"字幕(志願者|志愿者)", r"中文字幕\s*[-—]+\s*by", r"^\s*字幕\s*by",
         r"Subtitles by the Amara\.org community", r"^\s*\(?字幕[：:].{0,20}\)?\s*$"]
_HALLU_RE = re.compile("|".join(HALLU), re.I)


def drop_hallucinations(cues):
    out, dropped, warn = [], 0, []
    for i, (st, en, t) in enumerate(cues):
        if _HALLU_RE.search(t):
            dropped += 1
            continue
        out.append((st, en, t))
    if dropped:
        print(f"已移除 {dropped} 句 AI 誤判的字幕署名文字。", flush=True)
    if warn:
        print(f"⚠ 這些時間的字幕很短卻持續很久，可能是辨識錯誤，請檢查：{'、'.join(warn[:10])}", flush=True)
    return out


def fix_long_cues(cues, cjk):
    """whisper 在長時間音樂／靜音後，常把句子開頭時間拉到很早（例如一句話顯示 11 分鐘）。
    真正說話通常在結尾附近，所以把太長的字幕縮短、對齊到結尾。"""
    out, n = [], 0
    for st, en, t in cues:
        need = (len(t) * (0.3 if cjk else 0.07)) + 1.5
        cap = max(need * 2.5, 8)
        if en - st > cap:
            st = en - min(need + 1, cap)
            n += 1
        out.append((st, en, t))
    if n:
        print(f"已修正 {n} 句時間過長的字幕（通常是前面有長時間音樂或沒人說話）。", flush=True)
    return out


def resegment(cues, limit, cjk):
    """太長的句子在標點處切開，時間依字數比例分配"""
    out = []
    brk = re.compile(r"(?<=[，。？！、；：,.?!;:])\s*") if cjk else re.compile(r"(?<=[,.?!;:])\s+")
    for st, en, t in cues:
        if len(t) <= limit:
            out.append((st, en, t))
            continue
        parts = [x for x in brk.split(t) if x.strip()]
        # 沒有標點可切、又太長的片段：平均切成幾段（中文依字數、英文依單字）
        pieces = []
        for x in parts:
            if len(x) <= limit:
                pieces.append(x)
                continue
            n = -(-len(x) // limit)
            if cjk:
                step = -(-len(x) // n)
                pieces += [x[i:i + step] for i in range(0, len(x), step)]
            else:
                words, cur, target = x.split(), [], len(x) / n
                for w in words:
                    if cur and len(" ".join(cur + [w])) > target * 1.1:
                        pieces.append(" ".join(cur))
                        cur = []
                    cur.append(w)
                if cur:
                    pieces.append(" ".join(cur))
        chunks, cur = [], ""
        for x in pieces:
            if cur and len(cur) + len(x) > limit:
                chunks.append(cur)
                cur = x
            else:
                cur = (cur + ("" if cjk else " ") + x).strip() if cur else x
        if cur:
            chunks.append(cur)
        total = sum(len(c) for c in chunks) or 1
        t0 = st
        for c in chunks:
            t1 = t0 + (en - st) * len(c) / total
            out.append((t0, t1, c.strip()))
            t0 = t1
    return out


def _ts(sec, sep=","):
    ms = int(round(sec * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s_, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s_:02d}{sep}{ms:03d}"


def write_subs(cues, fmt, trim_punct=False):
    def clean(t):
        if trim_punct:
            t = re.sub(r"[，、。；：]+$", "", t)   # 台灣字幕習慣：句尾不加逗號、句號
        return t
    if fmt == "srt":
        return "".join(f"{i}\n{_ts(a)} --> {_ts(b)}\n{clean(t)}\n\n" for i, (a, b, t) in enumerate(cues, 1))
    if fmt == "vtt":
        return "WEBVTT\n\n" + "".join(f"{_ts(a, '.')} --> {_ts(b, '.')}\n{clean(t)}\n\n" for a, b, t in cues)
    if fmt == "lrc":
        return "".join(f"[{int(a // 60):02d}:{a % 60:05.2f}]{clean(t)}\n" for a, b, t in cues)
    return "".join(f"{t}\n" for a, b, t in cues)


def op_model_download(p):
    """下載語音辨識模型與靜音偵測模型（只在按「下載模型」時執行）"""
    import whisper_engine as we
    if p.get("model") == we.CUSTOM_MODEL:
        raise OpError("自訂模型不需要下載。")
    if p.get("model") == we.GPU_NAME:
        try:
            we.install_gpu_pack()
        except we.WhisperError as e:
            raise OpError(str(e))
        print("\n完成！之後用 Whisper／Breeze 模型轉字幕時會自動使用顯示卡。", flush=True)
        return
    try:
        model = we.ensure_model(p.get("model"))
    except we.WhisperError as e:
        raise OpError(str(e))
    print(f"模型已就緒：{model}", flush=True)
    if we.spec(p.get("model"))["engine"] == "whisper" and we.ensure_vad() is not None:
        print("靜音偵測模型已就緒。", flush=True)
    print("\n完成！現在可以開始語音轉字幕了。", flush=True)


def guess_lang(text):
    """沒有偵測結果時（SenseVoice / Qwen3），從文字判斷是不是中文"""
    if not text:
        return None
    kana = len(re.findall(r"[\u3040-\u30ff]", text))
    hangul = len(re.findall(r"[\uac00-\ud7af]", text))
    han = len(re.findall(r"[\u4e00-\u9fff]", text))
    if kana > len(text) * 0.05:
        return "ja"
    if hangul > len(text) * 0.05:
        return "ko"
    if han > len(text) * 0.1:
        return "zh"
    return "en"


def op_transcribe(p):
    """一個或多個檔案（批次）轉字幕"""
    files = [f for f in (p.get("inputs") or []) if str(f).strip()]
    if not files:
        return _transcribe_one(p)
    n = len(files)
    ok = fail = 0
    failed = []
    t_all = time.time()
    summary = []   # (檔名, 結果, 用時)
    sf = os.environ.get("VIDEOTOOL_STOPFILE")
    if n > 1:
        print(f"批次轉字幕：共 {n} 個檔案", flush=True)
    for i, f in enumerate(files, 1):
        if sf and os.path.exists(sf):
            break
        if n > 1:
            print(f"\n━━━━ 第 {i}/{n} 個：{Path(f).name} ━━━━", flush=True)
        print(f"@@SBATCH {i} {n}", flush=True)
        t_one = time.time()
        try:
            res = _transcribe_one(dict(p, input=f, output=""))
        except (OpError, OSError, Exception) as e:   # 一個失敗不影響其他檔案
            fail += 1
            failed.append(Path(f).name)
            print(f"✘ {Path(f).name}：{e}", flush=True)
            summary.append((Path(f).name, "✘ 失敗", time.time() - t_one))
            print(f"@@SRESULT {i} fail 0 {time.time() - t_one:.1f} {json.dumps(str(e)[:120], ensure_ascii=True)}", flush=True)
            continue
        if res is None:
            summary.append((Path(f).name, "■ 已停止", time.time() - t_one))
            print(f"@@SRESULT {i} stopped 0 {time.time() - t_one:.1f} -", flush=True)
            break
        out, cnt = res
        ok += 1
        summary.append((Path(f).name, f"✔ {cnt} 句", time.time() - t_one))
        print(f"@@SRESULT {i} ok {cnt} {time.time() - t_one:.1f} {json.dumps(str(out), ensure_ascii=True)}", flush=True)
    if n > 1:
        print(f"\n批次完成：成功 {ok} 個" + (f"，失敗 {fail} 個（{'、'.join(failed[:10])}）" if fail else ""), flush=True)
        print("\n各檔案用時：", flush=True)
        for name, res_txt, el in summary:
            print(f"  {name}　{res_txt}　用時 {time_text(el)}", flush=True)
        print(f"全部用時：{time_text(time.time() - t_all)}", flush=True)
    if fail and not ok:
        raise OpError("所有檔案都轉換失敗。" if n > 1 else "轉換失敗。")


def time_text(el, dur=0):
    """用時 3 分 12 秒（影片長度 22 分 5 秒，速度 6.9 倍）"""
    def hm(t):
        t = int(round(t))
        h, r = divmod(t, 3600)
        m, sec = divmod(r, 60)
        return (f"{h} 小時 " if h else "") + (f"{m} 分 " if h or m else "") + f"{sec} 秒"
    txt = hm(el)
    if dur > 0 and el > 0:
        txt += f"（影片長度 {hm(dur)}，速度 {dur / el:.1f} 倍）"
    return txt


def _transcribe_one(p):
    """轉一個檔案；成功回傳 (字幕檔, 句數)，被停止回傳 None"""
    import whisper_engine as we
    import zh_convert
    t_start = time.time()
    src = need(p, "input", "影片或音訊")
    d = media_duration(src)
    if d <= 0:
        raise OpError("無法讀取長度：掃描整個檔案也找不到聲音或影像，檔案可能損壞、沒有聲音，或還在錄影中。")
    try:
        out_j = vt.run(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(src)],
                       capture_output=True, text=True, timeout=60).stdout
        streams = json.loads(out_j or "{}").get("streams", [])
    except Exception:
        streams = []
    if streams and not any(s.get("codec_type") == "audio" for s in streams):
        raise OpError("這個檔案沒有聲音，無法轉成字幕。")
    fmt = SUB_FMTS.get(p.get("format"), "srt")
    lang_name = p.get("language", "自動偵測")
    lang = SPEECH_LANGS.get(lang_name, "auto")
    translate = p.get("translate", False) in (True, "1", "true", "True")
    to_trad = p.get("zh_output", ZH_OUT[0]) == ZH_OUT[0] and not translate
    try:
        mspec, model = we.require_model(p.get("model"), p.get("model_file"))
    except we.WhisperError as e:
        raise OpError(str(e))
    sherpa = mspec["engine"] == "sherpa"
    if sherpa and translate:
        print("⚠ 這個模型不支援翻譯成英文，會輸出原本的語言。（要翻譯請改用 Whisper 模型）", flush=True)
        translate = False
        to_trad = p.get("zh_output", ZH_OUT[0]) == ZH_OUT[0]
    vad = None
    if not sherpa and p.get("vad", True) in (True, "1", "true", "True"):
        vad = we.ensure_vad_optional()
        if vad is None:
            print("⚠ 尚未下載靜音偵測模型，本次不使用靜音偵測（可按「下載模型」下載）。", flush=True)
    print(f"模型：{p.get('model') if not p.get('model_file') else model.name}　語言：{lang_name}{'　→ 翻譯成英文' if translate else ''}", flush=True)
    work = tempfile.mkdtemp(prefix="videotool_stt_")
    try:
        wav = Path(work) / "audio.wav"
        print("① 取出聲音（16 kHz 單聲道）…", flush=True)
        ffrun(base_cmd() + ["-i", src, "-map", "0:a:0", "-vn", "-ac", "1", "-ar", "16000",
                            "-c:a", "pcm_s16le", str(wav)], d, [wav])
        if LAST.get("stopped"):
            return None
        print("② 語音辨識中（在" + ("NAS" if os.environ.get("VT_PLATFORM") == "nas" else "你的電腦") + "上執行，不會上傳）…", flush=True)
        prompt = (p.get("prompt") or "").strip()
        show = p.get("show_text", True) in (True, "1", "true", "True")

        printed = []

        def seg(line):
            printed.append(line)
            if show:
                print("  " + (zh_convert.s2twp(zh_punct(line)) if to_trad else line), flush=True)
        def run_once(pr):
            if sherpa:
                try:
                    found, stp = we.transcribe_sherpa(wav, mspec, model, d, language=lang, prompt=pr,
                                                      on_segment=seg, work=work)
                except we.WhisperError as e:
                    raise OpError(str(e))
                res = Path(work) / "result.srt"
                res.write_text(write_subs(found, "srt"), encoding="utf-8")
                return res, None, stp
            try:
                return we.transcribe_multi(wav, model, Path(work) / "result", d, language=lang,
                                           translate=translate, prompt=pr, vad_model=vad, on_segment=seg,
                                           fast=p.get("speed", SPEED_MODES[0]) != SPEED_MODES[1],
                                           gpu=p.get("gpu", True) in (True, "1", "true", "True"),
                                           work=Path(work) / "par")
            except we.WhisperError as e:
                raise OpError(str(e))
        res, detected, stopped = run_once(prompt)
        if not stopped and prompt and not sherpa and prompt_echoed(res.read_text(encoding="utf-8", errors="replace"), prompt):
            print("⚠ 辨識結果不正常（一直重複提示詞），改用不加提示詞的方式重新辨識…", flush=True)
            res, detected, stopped = run_once("")
        if stopped:
            print("已停止，沒有產生字幕檔。", flush=True)
            return None
        if lang == "auto" and detected:
            print(f"偵測到的語言：{detected}", flush=True)
        cues = parse_subs_text(res.read_bytes().decode("utf-8", "replace"))
        if not cues and printed:
            # 保險：字幕檔讀不到時，改用辨識過程中輸出的每一句
            cues = parse_subs_text("\n\n".join(
                re.sub(r"^\[(\S+) --> (\S+)\]\s*", r"\1 --> \2\n", l) for l in printed))
        if lang == "auto" and not detected:
            detected = guess_lang(" ".join(" ".join(c[2]) for c in cues))
        is_zh = (lang in ("zh", "yue") or (lang == "auto" and detected in ("zh", "yue"))) and not translate
        cjk = is_zh or lang in ("ja", "ko") or detected in ("ja", "ko")
        conv = []
        for st, en, lines in cues:
            t = " ".join(lines).strip()
            if is_zh:
                t = zh_punct(t)
                if to_trad:
                    t = zh_convert.s2twp(t)
            if t:
                conv.append((st, en, t))
        conv = drop_hallucinations(conv)
        conv = fix_long_cues(conv, cjk)
        limit = num(p, "max_len", 0, int) or (18 if cjk else 42)
        cues = resegment(conv, limit, cjk)
        text = write_subs(cues, fmt, trim_punct=is_zh and p.get("trim_punct", True) in (True, "1", "true", "True"))
        n = len(cues)
        same = p.get("same_name", True) in (True, "1", "true", "True") and not (p.get("output") or "").strip()
        cand = Path(src).with_suffix("." + fmt)
        if p.get("output_dir"):
            cand = Path(p["output_dir"]) / cand.name
        out = cand if same and not cand.exists() else out_path(p, src, "字幕", "." + fmt)
        out.parent.mkdir(parents=True, exist_ok=True)
        # SRT 用 UTF-8 加 BOM，舊播放器（例如部分電視、PotPlayer 舊版）才不會亂碼
        out.write_text(text, encoding="utf-8-sig" if fmt in ("srt", "lrc", "txt") else "utf-8", newline="\r\n")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if fmt in ("srt", "vtt") and n == 0:
        print("⚠ 沒有辨識到任何語音（可能沒有人聲，或語言選錯）。", flush=True)
    else:
        print(f"共 {n} 句字幕" if fmt in ("srt", "vtt") else "", flush=True)
    print(f"\n完成！字幕檔：{out}（{vt.human_size(out.stat().st_size)}）", flush=True)
    print(f"轉字幕用時：{time_text(time.time() - t_start, d)}", flush=True)
    vt.announce_output(out)
    if p.get("summary") in (True, "1", "true", "True") and fmt in ("srt", "vtt"):
        try:
            import more_ops
            so, pts = more_ops.write_summary(str(out), 8, True)
            print(f"重點摘要：{so.name}（{len(pts)} 個重點）", flush=True)
        except Exception as e:
            print(f"（重點摘要失敗：{e}）", flush=True)
    after = p.get("after", SUB_AFTER[0])
    has_video = any(s.get("codec_type") == "video" and s.get("disposition", {}).get("attached_pic", 0) == 0
                    for s in streams) if streams else Path(src).suffix.lower() in vt.VIDEO_EXTS
    if after != SUB_AFTER[0] and fmt in ("srt", "vtt"):
        if not has_video:
            print("（來源是音訊檔，不需要合成到影片。）", flush=True)
            return out, n
        q2 = {"input": src, "subtitle": str(out), "output": "", "output_dir": p.get("output_dir")}
        if after == SUB_AFTER[1]:
            q2.update(language="中文" if lang in ("zh", "yue") or detected == "zh" else
                      {"en": "英文", "ja": "日文", "ko": "韓文"}.get(detected or lang, "中文"), default=True)
            print("\n③ 加入字幕軌…", flush=True)
            op_subtitle_track(q2)
        else:
            q2.update(color="白色", position="底部", box=True, font_size=0)
            print("\n③ 把字幕燒進畫面…", flush=True)
            op_subtitle_burn(q2)
    return out, n


# ───────────────────────────── 6. 錄影與其他 ─────────────────────────────

_DEV_CACHE = None


def list_devices(refresh=False):
    """回傳 {"video": [...], "audio": [...]}"""
    global _DEV_CACHE
    if _DEV_CACHE is not None and not refresh:
        return _DEV_CACHE
    res = {"video": [], "audio": []}
    if os.name == "nt":
        try:
            err = vt.run([vt.FFMPEG, "-hide_banner", "-list_devices", "true", "-f", "dshow", "-i", "dummy"],
                         capture_output=True, text=True, timeout=20).stderr
        except Exception:
            err = ""
        section = None
        for line in err.splitlines():
            if "Alternative name" in line:
                continue
            if "DirectShow video devices" in line:
                section = "video"
            elif "DirectShow audio devices" in line:
                section = "audio"
            m = re.search(r'"(.+?)"\s*(?:\((video|audio|none)\))?\s*$', line)
            if m:
                kind = m.group(2) or section
                if kind in res and m.group(1) not in res[kind]:
                    res[kind].append(m.group(1))
    elif sys.platform.startswith("linux"):
        res["video"] = sorted(str(x) for x in Path("/dev").glob("video*"))
        res["audio"] = ["default"]
    _DEV_CACHE = res
    return res


def _audio_input(dev):
    if not dev or dev.startswith("不錄"):
        return []
    if os.name == "nt":
        return ["-thread_queue_size", "1024", "-f", "dshow", "-i", f"audio={dev}"]
    return ["-thread_queue_size", "1024", "-f", "pulse", "-i", dev]


def op_screen_record(p):
    fps = num(p, "fps", 30, int)
    dur = secs(p, "duration", 0.0)
    mouse = "1" if p.get("mouse", True) in (True, "1", "true", "True") else "0"
    region = p.get("area") == "指定範圍"
    x, y, w, h = (num(p, k, 0, int) for k in ("x", "y", "w", "h"))
    if region and (w <= 0 or h <= 0):
        raise OpError("請輸入錄影範圍的寬度和高度。")
    if os.name == "nt":
        vin = ["-f", "gdigrab", "-framerate", str(fps), "-draw_mouse", mouse]
        if region:
            vin += ["-offset_x", str(x), "-offset_y", str(y), "-video_size", f"{even(w)}x{even(h)}"]
        vin += ["-i", "desktop"]
    elif sys.platform.startswith("linux"):
        disp = os.environ.get("DISPLAY", ":0")
        vin = ["-f", "x11grab", "-framerate", str(fps), "-draw_mouse", mouse]
        if region:
            vin += ["-video_size", f"{even(w)}x{even(h)}"]
        vin += ["-i", f"{disp}+{x},{y}" if region else disp]
    else:
        raise OpError("錄螢幕目前支援 Windows 和 Linux。")
    ain = _audio_input(p.get("audio_device"))
    o = (p.get("output") or "").strip()
    out = Path(o) if o else vt.auto_name(default_save_dir(), "螢幕錄影", stamp(), ".mp4")
    if not out.suffix:
        out = out.with_suffix(".mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = base_cmd() + ["-thread_queue_size", "1024"] + vin + ain
    cmd += ["-map", "0:v"] + (["-map", "1:a"] if ain else [])
    if dur > 0:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "ultrafast",
            "-crf", "23", "-pix_fmt", "yuv420p"] + (["-c:a", "aac", "-b:a", "160k"] if ain else []) + \
           mux_args(out) + [str(out)]
    print("開始錄影…" + ("" if dur > 0 else "（按「停止」結束錄影）"), flush=True)
    ffrun(cmd, dur, [out])
    done(out)


def op_camera_record(p):
    dev = p.get("video_device")
    if not dev:
        raise OpError("請選擇攝影機（可以按 ↻ 重新偵測）。")
    dur = secs(p, "duration", 0.0)
    res = p.get("resolution", "預設")
    fps = p.get("fps", "預設")
    adev = p.get("audio_device")
    if os.name == "nt":
        vin = ["-thread_queue_size", "1024", "-f", "dshow", "-rtbufsize", "256M"]
        if res != "預設":
            vin += ["-video_size", res]
        if fps != "預設":
            vin += ["-framerate", fps]
        spec = f"video={dev}" + (f":audio={adev}" if adev and not adev.startswith("不錄") else "")
        vin += ["-i", spec]
        ain = []
    elif sys.platform.startswith("linux"):
        vin = ["-thread_queue_size", "1024", "-f", "v4l2"]
        if res != "預設":
            vin += ["-video_size", res]
        if fps != "預設":
            vin += ["-framerate", fps]
        vin += ["-i", dev]
        ain = _audio_input(adev)
    else:
        raise OpError("錄攝影機目前支援 Windows 和 Linux。")
    o = (p.get("output") or "").strip()
    out = Path(o) if o else vt.auto_name(default_save_dir(), "攝影機錄影", stamp(), ".mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = base_cmd() + vin + ain
    if dur > 0:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-vf", "crop=trunc(iw/2)*2:trunc(ih/2)*2", "-c:v", "libx264", "-preset", "veryfast",
            "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k"] + mux_args(out) + [str(out)]
    print("開始錄影…" + ("" if dur > 0 else "（按「停止」結束錄影）"), flush=True)
    ffrun(cmd, dur, [out])
    done(out)


def op_stream(p):
    url = (p.get("url") or "").strip()
    if not re.match(r"^(https?|rtmp|rtsp)://", url, re.I):
        raise OpError("請輸入串流網址（http/https 開頭，例如 .m3u8 連結）。")
    ext = {"MP4": ".mp4", "MKV": ".mkv", "TS": ".ts"}.get(p.get("format"), ".mp4")
    dur = secs(p, "duration", 0.0)
    print("讀取串流資訊…", flush=True)
    total, acodec = 0.0, None
    try:
        out = vt.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", url],
                     capture_output=True, text=True, timeout=60).stdout
        data = json.loads(out or "{}")
        total = float(data.get("format", {}).get("duration", 0) or 0)
        acodec = next((s.get("codec_name") for s in data.get("streams", []) if s.get("codec_type") == "audio"), None)
    except Exception:
        pass
    if dur > 0:
        total = min(total, dur) if total else dur
    print(f"影片長度：{vt.fmt_time(total)}" if total else "直播或長度未知 → 按「停止」結束下載", flush=True)
    o = (p.get("output") or "").strip()
    outp = Path(o) if o else vt.auto_name(default_save_dir(), "串流下載", stamp(), ext)
    outp.parent.mkdir(parents=True, exist_ok=True)
    cmd = base_cmd() + ["-i", url] + (["-t", f"{dur:.3f}"] if dur > 0 else []) + ["-c", "copy"]
    if ext == ".mp4" and acodec == "aac":
        cmd += ["-bsf:a", "aac_adtstoasc"]
    cmd += mux_args(outp) + [str(outp)]
    ffrun(cmd, total, [outp])
    done(outp)


def op_repair(p):
    src = need(p, "input", "影片")
    ext = Path(src).suffix.lower() if Path(src).suffix.lower() in (".mp4", ".mkv", ".mov") else ".mp4"
    d = media_duration(src)
    if d <= 0:
        print("⚠ 無法讀取影片長度。如果是錄影中斷造成「找不到 moov」，影片索引已遺失，\n"
              "  這種情況需要專門的修復工具（例如 untrunc，搭配同一台裝置拍的正常影片）。\n"
              "  仍會嘗試修復…", flush=True)
    out = out_path(p, src, "修復", ext)
    pre = ["-err_detect", "ignore_err", "-fflags", "+genpts+discardcorrupt", "-i", src]
    if p.get("mode", "").startswith("重新編碼"):
        cmd = base_cmd() + pre + ["-map", "0:v:0", "-map", "0:a?"] + venc(ext) + aenc(ext)
    else:
        cmd = base_cmd() + pre + ["-map", "0:v?", "-map", "0:a?", "-c", "copy"]
    ffrun(cmd + mux_args(out) + [str(out)], d, [out])
    nd = media_duration(out)
    print(f"修復後長度：{vt.fmt_time(nd)}" if nd else "⚠ 修復後仍無法讀取，請改用「重新編碼」模式再試。", flush=True)
    done(out)


def op_info(p):
    src = need(p, "input", "檔案")
    out = vt.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", src],
                 capture_output=True, text=True).stdout
    if not out:
        raise OpError("無法讀取這個檔案。")
    data = json.loads(out)
    fmt = data.get("format", {})
    size = int(fmt.get("size", 0) or 0)
    dur = float(fmt.get("duration", 0) or 0)
    br = int(fmt.get("bit_rate", 0) or 0)
    print(f"檔案：{src}")
    print(f"格式：{fmt.get('format_long_name', fmt.get('format_name', '?'))}")
    print(f"長度：{vt.fmt_time(dur)}　大小：{vt.human_size(size)}　整體位元率：{br / 1000:.0f} kbps")
    tags = fmt.get("tags", {})
    for k, name in (("title", "標題"), ("creation_time", "建立時間"), ("encoder", "編碼軟體")):
        if k in tags:
            print(f"{name}：{tags[k]}")
    for s in data.get("streams", []):
        t = s.get("codec_type")
        i = s.get("index")
        b = int(s.get("bit_rate", 0) or 0)
        bstr = f"，{b / 1000:.0f} kbps" if b else ""
        lang = s.get("tags", {}).get("language")
        lstr = f"，語言 {lang}" if lang else ""
        if t == "video":
            fps = vt.fps_to_float(s.get("avg_frame_rate") or s.get("r_frame_rate") or "0/1")
            rot = vt._rotation(s)
            rstr = f"，旋轉 {rot}°" if rot else ""
            print(f"  [{i}] 影像：{s.get('codec_long_name', s.get('codec_name'))}，"
                  f"{s.get('width')}x{s.get('height')}，{fps:.3g} fps，{s.get('pix_fmt')}{bstr}{rstr}")
        elif t == "audio":
            print(f"  [{i}] 聲音：{s.get('codec_long_name', s.get('codec_name'))}，"
                  f"{s.get('sample_rate')} Hz，{s.get('channels')} 聲道{bstr}{lstr}")
        elif t == "subtitle":
            print(f"  [{i}] 字幕：{s.get('codec_name')}{lstr}")
        else:
            print(f"  [{i}] {t}：{s.get('codec_name')}")


# ───────────────────────────── 功能清單 ─────────────────────────────

YES = True
CATS = ["轉檔與壓縮", "剪輯與畫面", "聲音", "圖片與動圖", "字幕", "錄影與其他"]

OPS = {
    # 轉檔與壓縮
    "convert": dict(cat="轉檔與壓縮", name="轉換格式", run=op_convert,
                    desc="MOV、AVI、MKV、WebM、MP4 互轉。能不重新編碼就直接換容器，速度很快。",
                    fields=[F("input", "來源影片", "video"),
                            F("format", "轉成", "choice", "MP4", list(FORMATS)),
                            F("mode", "方式", "choice", "自動", ["自動", "一律重新編碼"],
                              "自動：編碼相容時直接換容器（快、不失真）"), OUT]),
    "compress": dict(cat="轉檔與壓縮", name="壓縮影片", run=op_compress,
                     desc="把影片變小，方便傳 LINE、Email 或上傳。",
                     fields=[F("input", "來源影片", "video"),
                             F("quality", "畫質", "choice", "標準", list(QUALITY)),
                             F("resolution", "解析度", "choice", "原始大小", list(RES),
                               "只會縮小，不會放大"),
                             F("codec", "編碼", "choice", "H.264（相容性最好）",
                               ["H.264（相容性最好）", "H.265（檔案更小，較慢）"]),
                             F("target_mb", "目標大小 (MB)", "float", 0, lo=0, hi=100000, step=5,
                               hint="0＝不指定，用上面的畫質；填數字＝盡量壓到這個大小"),
                             F("audio_bitrate", "聲音品質", "choice", "128k", ["64k", "96k", "128k", "192k"]),
                             F("skip_if_larger", "壓縮後沒變小就不保留（留原檔）", "check", True),
                             OUT]),
    "compress_audio": dict(cat="轉檔與壓縮", name="壓縮音效檔", run=op_compress_audio,
                           desc="把 MP3、WAV、FLAC、M4A 等音效檔變小。說話錄音可以選單聲道、低位元率，檔案會小很多。",
                           fields=[F("input", "來源音訊", "audio"),
                                   F("format", "存成", "choice", "MP3（相容性最好）",
                                     list(AUDIO_FMT) + ["維持原格式"]),
                                   F("bitrate", "位元率", "choice", "128k",
                                     ["32k", "48k", "64k", "96k", "128k", "160k", "192k", "256k", "320k"],
                                     "音樂建議 128k 以上；說話錄音 32k~64k 就很清楚"),
                                   F("channels", "聲道", "choice", "維持原本", ["維持原本", "單聲道（說話錄音建議，檔案更小）"]),
                                   F("samplerate", "取樣率", "choice", "維持原本",
                                     ["維持原本", "44100 Hz（CD）", "32000 Hz", "22050 Hz", "16000 Hz（說話錄音）"]),
                                   F("target_mb", "目標大小 (MB)", "float", 0, lo=0, hi=100000, step=1,
                                     hint="0＝不指定，用上面的位元率；填數字＝自動算出位元率"),
                                   F("skip_if_larger", "壓縮後沒變小就不保留（留原檔）", "check", True),
                                   OUT]),
    "h265": dict(cat="轉檔與壓縮", name="轉成 H.265", run=op_h265,
                 desc="同樣畫質下，檔案通常只有 H.264 的一半左右。較新的手機、電腦都能播放。",
                 fields=[F("input", "來源影片", "video"),
                         F("crf", "畫質 (CRF)", "int", 26, lo=16, hi=40, step=1, hint="越小越清晰、檔案越大；26 為建議值"),
                         F("preset", "速度", "choice", "medium", ["ultrafast", "veryfast", "fast", "medium", "slow"],
                           "越慢壓縮率越好"), OUT]),
    "resize": dict(cat="轉檔與壓縮", name="改解析度", run=op_resize,
                   desc="例如 4K 轉 1080p、1080p 轉 720p。直式影片會自動對應。",
                   fields=[F("input", "來源影片", "video"),
                           F("resolution", "解析度", "choice", "1080p",
                             [k for k in RES if RES[k]] + ["自訂"]),
                           F("width", "寬度", "int", 1280, lo=0, hi=8192, step=2, show=("resolution", ["自訂"]),
                             hint="0＝依比例自動"),
                           F("height", "高度", "int", 720, lo=0, hi=8192, step=2, show=("resolution", ["自訂"]),
                             hint="0＝依比例自動"),
                           F("keep_ratio", "保持比例（不足處補黑邊）", "check", True, show=("resolution", ["自訂"])),
                           OUT]),
    "fps": dict(cat="轉檔與壓縮", name="改幀率", run=op_fps,
                desc="例如 60fps 轉 30fps 讓檔案變小；也可以用平滑補幀把低幀率變流暢。",
                fields=[F("input", "來源影片", "video"),
                        F("fps", "幀率", "choice", "30", ["24", "25", "30", "50", "60", "自訂"]),
                        F("custom_fps", "自訂幀率", "float", 30, lo=1, hi=240, step=1, show=("fps", ["自訂"])),
                        F("smooth", "平滑補幀（動作插補，很慢）", "check", False,
                          hint="提高幀率時讓動作更流暢；降低幀率不需要"), OUT]),
    # 剪輯與畫面
    "crop": dict(cat="剪輯與畫面", name="裁切畫面", run=op_crop,
                 desc="例如把橫式影片裁成直式 9:16，給 Reels、Shorts、TikTok 使用。",
                 fields=[F("input", "來源影片", "video"),
                         F("ratio", "比例", "choice", "9:16 直式（Reels / Shorts / TikTok）",
                           list(RATIOS) + ["自訂範圍"]),
                         F("position", "保留哪一部分", "choice", "置中", ["靠左／靠上", "置中", "靠右／靠下"],
                           show=("ratio", list(RATIOS))),
                         F("x", "X（左邊距）", "int", 0, lo=0, hi=8192, step=2, show=("ratio", ["自訂範圍"])),
                         F("y", "Y（上邊距）", "int", 0, lo=0, hi=8192, step=2, show=("ratio", ["自訂範圍"])),
                         F("w", "寬度", "int", 720, lo=2, hi=8192, step=2, show=("ratio", ["自訂範圍"])),
                         F("h", "高度", "int", 720, lo=2, hi=8192, step=2, show=("ratio", ["自訂範圍"])),
                         OUT]),
    "rotate": dict(cat="剪輯與畫面", name="旋轉／翻轉", run=op_rotate,
                   desc="修正手機拍歪、拍倒的影片，或做鏡像。",
                   fields=[F("input", "來源影片", "video"),
                           F("action", "動作", "choice", "順時針 90°", list(ROTATE)), OUT]),
    "speed": dict(cat="剪輯與畫面", name="調整速度", run=op_speed,
                  desc="快轉或慢動作。聲音會跟著變速但保持原本音調。",
                  fields=[F("input", "來源影片", "video"),
                          F("factor", "速度", "choice", "2", ["0.25", "0.5", "0.75", "1.25", "1.5", "2", "3", "4", "8", "自訂"],
                            "大於 1 是快轉，小於 1 是慢動作"),
                          F("custom", "自訂倍率", "float", 1.5, lo=0.1, hi=16, step=0.1, show=("factor", ["自訂"])),
                          F("audio", "保留聲音", "check", True), OUT]),
    "reverse": dict(cat="剪輯與畫面", name="倒轉播放", run=op_reverse,
                    desc="讓影片倒著播。很耗記憶體，建議用在 2 分鐘以內的短片。",
                    fields=[F("input", "來源影片", "video"), F("audio", "聲音也倒轉", "check", True), OUT]),
    "color": dict(cat="剪輯與畫面", name="調整色彩", run=op_color,
                  desc="亮度、對比、飽和度、Gamma、銳利度，或轉成黑白。",
                  fields=[F("input", "來源影片", "video"),
                          F("brightness", "亮度", "float", 0.0, lo=-1, hi=1, step=0.05, hint="0＝不變，正數變亮"),
                          F("contrast", "對比", "float", 1.0, lo=0, hi=3, step=0.05, hint="1＝不變"),
                          F("saturation", "飽和度", "float", 1.0, lo=0, hi=3, step=0.05, hint="1＝不變，0＝黑白"),
                          F("gamma", "Gamma", "float", 1.0, lo=0.1, hi=3, step=0.05, hint="1＝不變，大於 1 暗部變亮"),
                          F("sharpen", "銳利化", "float", 0.0, lo=0, hi=2, step=0.1, hint="0＝不處理，建議 0.5~1"),
                          F("grayscale", "轉成黑白", "check", False), OUT]),
    "watermark": dict(cat="剪輯與畫面", name="加浮水印", run=op_watermark,
                      desc="在影片上加文字或 Logo 圖片。",
                      fields=[F("input", "來源影片", "video"),
                              F("mode", "類型", "choice", "文字", ["文字", "圖片"]),
                              F("text", "文字", "text", "奇奇828", show=("mode", ["文字"])),
                              F("font_size", "字體大小", "int", 0, lo=0, hi=400, step=2, show=("mode", ["文字"]),
                                hint="0＝依影片大小自動"),
                              F("color", "顏色", "choice", "白色", list(COLORS), show=("mode", ["文字"])),
                              F("image", "Logo 圖片", "image", show=("mode", ["圖片"]), hint="建議用去背的 PNG"),
                              F("image_size", "圖片寬度（佔畫面 %）", "float", 15, lo=1, hi=100, step=1,
                                show=("mode", ["圖片"])),
                              F("position", "位置", "choice", "右下", POSITIONS),
                              F("opacity", "不透明度", "float", 0.8, lo=0.05, hi=1, step=0.05, hint="1＝完全不透明"),
                              OUT]),
    "fade": dict(cat="剪輯與畫面", name="淡入淡出", run=op_fade,
                 desc="影片開頭淡入、結尾淡出（畫面與聲音）。多段影片之間的轉場請到「合併影片」分頁設定。",
                 fields=[F("input", "來源影片", "video"),
                         F("fade_in", "淡入秒數", "float", 1.0, lo=0, hi=30, step=0.5),
                         F("fade_out", "淡出秒數", "float", 1.0, lo=0, hi=30, step=0.5),
                         F("color", "淡入淡出顏色", "choice", "黑色", ["黑色", "白色"]),
                         F("audio", "聲音也淡入淡出", "check", True), OUT]),
    # 聲音
    "extract_audio": dict(cat="聲音", name="抽出音訊", run=op_extract_audio,
                          desc="把影片的聲音存成 MP3、M4A、WAV、FLAC 等格式。",
                          fields=[F("input", "來源影片", "video"),
                                  F("format", "格式", "choice", "MP3", list(AFORMATS) + ["原始音訊（不轉碼，最快）"]),
                                  F("bitrate", "音質", "choice", "192k", ["128k", "192k", "256k", "320k"],
                                    show=("format", ["MP3", "M4A (AAC)", "OPUS"])), OUT]),
    "audio_replace": dict(cat="聲音", name="消音／背景音樂", run=op_audio_replace,
                          desc="移除聲音、把聲音換成背景音樂，或把音樂和原聲混在一起。",
                          fields=[F("input", "來源影片", "video"),
                                  F("mode", "動作", "choice", "加入背景音樂（和原聲混合）",
                                    ["消音（移除聲音）", "換成背景音樂", "加入背景音樂（和原聲混合）"]),
                                  F("music", "背景音樂", "audio", show=("mode", ["換成背景音樂", "加入背景音樂（和原聲混合）"])),
                                  F("music_volume", "音樂音量", "float", 0.5, lo=0, hi=5, step=0.1,
                                    show=("mode", ["換成背景音樂", "加入背景音樂（和原聲混合）"]), hint="1＝原音量"),
                                  F("orig_volume", "原聲音量", "float", 1.0, lo=0, hi=5, step=0.1,
                                    show=("mode", ["加入背景音樂（和原聲混合）"])),
                                  F("loop", "音樂不夠長時重複播放", "check", True,
                                    show=("mode", ["換成背景音樂", "加入背景音樂（和原聲混合）"])),
                                  F("fade_out", "結尾音樂淡出秒數", "float", 2.0, lo=0, hi=30, step=0.5,
                                    show=("mode", ["換成背景音樂", "加入背景音樂（和原聲混合）"])), OUT]),
    "volume": dict(cat="聲音", name="調整音量", run=op_volume,
                   desc="放大或縮小音量，或自動把忽大忽小的音量拉平（影片、音訊都可以）。",
                   fields=[F("input", "來源影片或音訊", "video"),
                           F("mode", "方式", "choice", "調整倍率", ["調整倍率", "自動平衡音量（loudnorm）"]),
                           F("factor", "倍率", "float", 1.5, lo=0, hi=20, step=0.1, show=("mode", ["調整倍率"]),
                             hint="1＝不變，2＝兩倍大聲，0.5＝一半"), OUT]),
    "image_audio": dict(cat="聲音", name="圖片＋音樂做成影片", run=op_image_audio,
                        desc="用一張圖片配一段音樂做成影片，例如上傳音樂到 YouTube。",
                        fields=[F("image", "圖片", "image"), F("audio", "音樂", "audio"),
                                F("resolution", "解析度", "choice", "1080p", ["原始大小", "1080p", "720p"]), OUT]),
    # 圖片與動圖
    "snapshot": dict(cat="圖片與動圖", name="截圖", run=op_snapshot,
                     desc="擷取影片畫面存成圖片：單張、每隔幾秒一張，或平均截 N 張。",
                     fields=[F("input", "來源影片", "video"),
                             F("mode", "方式", "choice", "指定時間截一張", ["指定時間截一張", "每隔幾秒截一張", "平均截 N 張"]),
                             F("time", "時間", "time", "0:05", show=("mode", ["指定時間截一張"]), hint="例：90、1:30"),
                             F("interval", "每隔幾秒", "float", 5, lo=0.1, hi=3600, step=1, show=("mode", ["每隔幾秒截一張"])),
                             F("count", "張數", "int", 10, lo=1, hi=1000, step=1, show=("mode", ["平均截 N 張"])),
                             F("format", "格式", "choice", "JPG", ["JPG", "PNG（無損）"]),
                             F("output", "輸出", "output", "", show=("mode", ["指定時間截一張"]),
                               hint="留空＝自動命名"),
                             F("output", "輸出資料夾", "outdir", "", show=("mode", ["每隔幾秒截一張", "平均截 N 張"]),
                               hint="留空＝自動建立資料夾")]),
    "gif": dict(cat="圖片與動圖", name="轉 GIF 動圖", run=op_gif,
                desc="把影片的一段轉成 GIF 動圖。GIF 檔案大，建議 10 秒以內、寬 480 以下。",
                fields=[F("input", "來源影片", "video"),
                        F("start", "開始時間", "time", "0", hint="例：90、1:30"),
                        F("duration", "長度（秒）", "float", 5, lo=0.1, hi=600, step=0.5),
                        F("width", "寬度", "choice", "480", ["320", "480", "640", "800", "原始"]),
                        F("fps", "幀率", "int", 12, lo=1, hi=50, step=1, hint="越高越流暢、檔案越大"),
                        F("loop", "無限循環", "check", True), OUT]),
    "contact_sheet": dict(cat="圖片與動圖", name="縮圖牆", run=op_contact_sheet,
                          desc="把整支影片的畫面排成一張預覽圖。",
                          fields=[F("input", "來源影片", "video"),
                                  F("cols", "每列幾張", "int", 4, lo=1, hi=12, step=1),
                                  F("rows", "共幾列", "int", 4, lo=1, hi=20, step=1),
                                  F("width", "整張圖寬度", "int", 1600, lo=320, hi=8000, step=100),
                                  F("timestamp", "標示時間", "check", True), OUT]),
    "slideshow": dict(cat="圖片與動圖", name="圖片串成影片", run=op_slideshow,
                      desc="多張照片串成幻燈片影片，可加轉場和背景音樂。",
                      fields=[F("images", "圖片", "images", hint="可選多張，或選整個資料夾（依檔名排序）"),
                              F("seconds", "每張秒數", "float", 3, lo=0.5, hi=60, step=0.5),
                              F("resolution", "影片大小", "choice", "1920x1080 橫式", list(SLIDE_RES)),
                              F("transition", "轉場", "choice", "淡入淡出",
                                ["無", "淡入淡出", "溶解", "向左滑動", "向上滑動", "圓形展開", "擦除"]),
                              F("transition_duration", "轉場秒數", "float", 0.8, lo=0.1, hi=5, step=0.1),
                              F("music", "背景音樂（可不選）", "audio"), OUT]),
    # 字幕
    "model_download": dict(cat="字幕", name="下載語音模型", run=op_model_download, hidden=True,
                           desc="下載語音辨識模型與靜音偵測模型，只需要下載一次。",
                           fields=[F("model", "辨識模型", "choice", next(iter(__import__("whisper_engine").MODELS)),
                                     list(__import__("whisper_engine").MODELS) + [__import__("whisper_engine").GPU_NAME])]),
    "transcribe": dict(cat="字幕", name="語音轉字幕", run=op_transcribe,
                       desc="自動聽寫影片或錄音裡的說話，產生 SRT 字幕檔。在自己的電腦上辨識，不上傳；"
                            "請先按「下載模型」下載模型。",
                       fields=[F("input", "影片或音訊", "video"),
                               F("language", "說話的語言", "choice", "自動偵測", list(SPEECH_LANGS),
                                 "知道語言的話直接選，比自動偵測準"),
                               F("model", "辨識模型", "choice", next(iter(__import__("whisper_engine").MODELS)),
                                 list(__import__("whisper_engine").MODELS) + [__import__("whisper_engine").CUSTOM_MODEL],
                                 "中文建議用 ★ 開頭的三個；先按「下載模型」下載，辨識時不會再下載"),
                               F("model_file", "模型檔", "file", "",
                                 show=("model", [__import__("whisper_engine").CUSTOM_MODEL]),
                                 hint="whisper.cpp 的 ggml-*.bin"),
                               F("speed", "速度", "choice", SPEED_MODES[0], SPEED_MODES,
                                 "只影響 Whisper／Breeze 模型；SenseVoice 本身就很快",
                                 show=("model", [k for k, v in __import__("whisper_engine").MODELS.items()
                                                 if v["engine"] == "whisper"] + [__import__("whisper_engine").CUSTOM_MODEL])),
                               F("gpu", "使用 NVIDIA 顯示卡加速（要先在「管理…」下載加速套件）", "check", True,
                                 show=("model", [k for k, v in __import__("whisper_engine").MODELS.items()
                                                 if v["engine"] == "whisper"] + [__import__("whisper_engine").CUSTOM_MODEL])),
                               F("format", "字幕格式", "choice", "SRT（最通用）", list(SUB_FMTS)),
                               F("zh_output", "中文字幕", "choice", ZH_OUT[0], ZH_OUT,
                                 "辨識結果常是簡體，自動轉成台灣繁體與用語"),
                               F("translate", "翻譯成英文字幕", "check", False,
                                 show=("model", [k for k, v in __import__("whisper_engine").MODELS.items()
                                                 if v["engine"] == "whisper"] + [__import__("whisper_engine").CUSTOM_MODEL])),
                               F("vad", "略過沒有說話的片段（減少亂字幕，建議）", "check", True),
                               F("max_len", "每句最多字數", "int", 0, lo=0, hi=200, step=1,
                                 hint="0＝自動（中文 18 字、英文 42 字母）；直式短影片可設 12"),
                               F("trim_punct", "中文句尾不加逗號、句號（台灣字幕習慣）", "check", True),
                               F("prompt", "提示詞（可不填）", "text", "",
                                 hint="填入人名、專有名詞可以提高準確度，例：奇奇828、群暉"),
                               F("after", "完成後", "choice", SUB_AFTER[0], SUB_AFTER),
                               F("summary", "同時產生重點摘要和章節（.重點.txt）", "check", False),
                               F("same_name", "字幕檔名和影片相同（播放器會自動載入）", "check", True),
                               F("show_text", "辨識時顯示文字", "check", True),
                               OUT]),
    "translate_subs": dict(cat="字幕", name="翻譯字幕", run=op_translate_subs,
                           desc="把 SRT／VTT 字幕翻譯成中文或其他語言，可以做成雙語字幕。"
                                "使用 Google 翻譯（需要網路，字幕文字會傳到 Google）；"
                                "翻成繁體中文會再自動轉成台灣用語。",
                           fields=[F("input", "字幕檔", "subtitle"),
                                   F("source", "原本的語言", "choice", "自動偵測",
                                     list(__import__("sub_translate").SOURCES)),
                                   F("target", "翻譯成", "choice", "繁體中文（台灣）",
                                     list(__import__("sub_translate").TARGETS)),
                                   F("layout", "字幕內容", "choice", __import__("sub_translate").LAYOUTS[0],
                                     __import__("sub_translate").LAYOUTS), OUT]),
    "subtitle_burn": dict(cat="字幕", name="字幕燒進畫面", run=op_subtitle_burn,
                          desc="把 SRT / VTT 字幕直接合成到畫面上，任何播放器都看得到。可以選字型、顏色、外框，"
                               "先做一張「預覽圖」看效果再輸出整部影片。",
                          fields=[F("input", "來源影片", "video"), F("subtitle", "字幕檔", "subtitle"),
                                  F("make", "要做什麼", "choice", "只做預覽圖", ["只做預覽圖", "完整影片"]),
                                  F("preview_time", "預覽時間", "time", "00:00:05", show=("make", ["只做預覽圖"]),
                                   hint="例：00:01:30；這個時間沒字幕就用第一句"),
                                  F("font", "字型", "choice", "微軟正黑體（粗）", font_choices(),
                                    hint="其他字型：把 .ttf／.ttc 放進程式旁的 fonts 資料夾"),
                                  F("font_size", "字體大小", "int", 0, lo=0, hi=200, step=2, hint="0＝依影片大小自動"),
                                  F("color", "文字顏色", "choice", "白色", list(COLORS)),
                                  F("style", "樣式", "choice", "外框", SUB_STYLES),
                                  F("outline_color", "外框顏色", "choice", "黑色", list(COLORS), show=("style", ["外框"])),
                                  F("outline", "外框粗細", "int", 0, lo=0, hi=20, show=("style", ["外框"]),
                                    hint="0＝自動"),
                                  F("position", "位置", "choice", "底部", ["底部", "頂部"]),
                                  F("margin", "離邊緣距離（畫面高度 %）", "int", 5, lo=0, hi=40), OUT]),
    "subtitle_track": dict(cat="字幕", name="加入字幕軌", run=op_subtitle_track,
                           desc="把字幕放進影片檔，播放時可以開關（不重新編碼，很快）。",
                           fields=[F("input", "來源影片", "video"), F("subtitle", "字幕檔", "subtitle"),
                                   F("language", "語言", "choice", "中文", list(LANGS)),
                                   F("default", "預設開啟字幕", "check", True), OUT]),
    # 錄影與其他
    "screen_record": dict(cat="錄影與其他", name="錄螢幕", run=op_screen_record,
                          desc="錄製整個螢幕或指定範圍。時間填 0 時按「停止」結束錄影。",
                          fields=[F("area", "範圍", "choice", "全螢幕", ["全螢幕", "指定範圍"]),
                                  F("x", "X", "int", 0, lo=0, hi=16000, step=10, show=("area", ["指定範圍"])),
                                  F("y", "Y", "int", 0, lo=0, hi=16000, step=10, show=("area", ["指定範圍"])),
                                  F("w", "寬度", "int", 1280, lo=2, hi=16000, step=2, show=("area", ["指定範圍"])),
                                  F("h", "高度", "int", 720, lo=2, hi=16000, step=2, show=("area", ["指定範圍"])),
                                  F("fps", "幀率", "int", 30, lo=5, hi=60, step=5),
                                  F("duration", "錄影時間", "time", "0", hint="0＝按「停止」才結束；例：60、5:00"),
                                  F("audio_device", "錄製聲音", "device_audio", "不錄聲音",
                                    hint="要錄電腦播放的聲音，需選「立體聲混音」之類的裝置"),
                                  F("mouse", "顯示滑鼠游標", "check", True),
                                  F("output", "輸出檔案", "output", "", hint="留空＝存到「影片」資料夾")]),
    "camera_record": dict(cat="錄影與其他", name="錄攝影機", run=op_camera_record,
                          desc="用電腦的攝影機和麥克風錄影。",
                          fields=[F("video_device", "攝影機", "device_video"),
                                  F("audio_device", "麥克風", "device_audio", "不錄聲音"),
                                  F("resolution", "解析度", "choice", "預設", ["預設", "640x480", "1280x720", "1920x1080"]),
                                  F("fps", "幀率", "choice", "預設", ["預設", "15", "24", "30", "60"]),
                                  F("duration", "錄影時間", "time", "0", hint="0＝按「停止」才結束"),
                                  F("output", "輸出檔案", "output", "", hint="留空＝存到「影片」資料夾")]),
    "stream": dict(cat="錄影與其他", name="下載串流", run=op_stream,
                   desc="下載或錄製網路串流（例如 .m3u8 連結）。請只下載你有權使用的內容。",
                   fields=[F("url", "串流網址", "url", "", hint="例：https://.../index.m3u8"),
                           F("format", "存成", "choice", "MP4", ["MP4", "MKV", "TS"]),
                           F("duration", "最多錄多久", "time", "0", hint="0＝整段下載（直播則按「停止」結束）"),
                           F("output", "輸出檔案", "output", "", hint="留空＝存到「影片」資料夾")]),
    "repair": dict(cat="錄影與其他", name="修復影片", run=op_repair,
                   desc="修正時間軸錯亂、無法拖曳、部分損壞的影片。索引遺失（moov）的影片無法用這個方式修復。",
                   fields=[F("input", "損壞的影片", "video"),
                           F("mode", "方式", "choice", "重新封裝（快，先試這個）",
                             ["重新封裝（快，先試這個）", "重新編碼（慢，容錯較強）"]), OUT]),
    "info": dict(cat="錄影與其他", name="查看影片資訊", run=op_info,
                 desc="顯示編碼、解析度、幀率、位元率、聲道、長度等詳細資訊（不會產生檔案）。",
                 fields=[F("input", "影片或音訊", "video")]),
}


def _register_more():
    """加入 more_ops 的進階功能，放在相關功能的後面"""
    try:
        import more_ops
    except Exception as e:          # 不影響其他功能
        print(f"（進階功能載入失敗：{e}）")
        return
    extra = more_ops.specs()
    after = {"fade": ["chroma", "orient", "cut_silence", "batch_brand"], "volume": ["denoise", "vocal"],
             "translate_subs": ["summary"]}
    items = list(OPS.items())
    OPS.clear()
    for k, v in items:
        OPS[k] = v
        for nk in after.get(k, []):
            OPS[nk] = extra.pop(nk)
    OPS.update(extra)


_register_more()


def run_op(name, params):
    if name not in OPS:
        raise OpError(f"沒有這個功能：{name}")
    spec = OPS[name]
    # 補上預設值
    p = {}
    for f in spec["fields"]:
        if f["default"] is not None and f["key"] not in p:
            p[f["key"]] = f["default"]
    p.update({k: v for k, v in params.items() if v is not None})
    print(f"【{spec['name']}】", flush=True)
    # 記下來源檔（輸出有問題時用來判斷是不是來源本身就壞了）
    SOURCES[:] = [p[f["key"]] for f in spec["fields"]
                  if f["kind"] in ("video", "image", "audio") and isinstance(p.get(f["key"]), str)
                  and p.get(f["key"]) and Path(p[f["key"]]).is_file()]
    spec["run"](p)


def print_ops():
    for cat in CATS:
        print(f"\n■ {cat}")
        for k, s in OPS.items():
            if s["cat"] != cat:
                continue
            print(f"  {k:15s} {s['name']}：{s['desc']}")
            for f in s["fields"]:
                opt = f"  選項：{' / '.join(map(str, f['options']))}" if f["options"] else ""
                dflt = f"（預設 {f['default']}）" if f["default"] not in (None, "") else ""
                print(f"      {f['key']:18s}{f['label']}{dflt}{opt}")
