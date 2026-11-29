"""手機版影片工具：壓縮、轉 MP3、剪輯、合併。由 engine.py 呼叫，E 是 engine 模組（回報進度、取消、ffmpeg 路徑）。"""
import json
import re
import subprocess
import time
from pathlib import Path

# 壓縮的三種程度：(短邊上限, 硬體編碼位元率, CPU 編碼 CRF)
LEVELS = {"high": (1080, "5M", "23"), "mid": (720, "2500k", "26"), "small": (480, "1200k", "28")}


def info(E, path):
    r = subprocess.run([E.FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    try:
        js = json.loads(r.stdout or "{}")
    except ValueError:
        js = {}
    streams = js.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not (s.get("disposition") or {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v and not a:
        raise RuntimeError(f"讀不到這個檔案：{Path(path).name}")
    w, h = int((v or {}).get("width") or 0), int((v or {}).get("height") or 0)
    rot = 0
    for sd in (v or {}).get("side_data_list") or []:
        rot = int(sd.get("rotation") or rot)
    if abs(rot) % 180 == 90:                      # 手機直拍的影片：實際顯示的寬高要對調
        w, h = h, w
    fps = 30.0
    m = re.match(r"(\d+)/(\d+)", (v or {}).get("avg_frame_rate") or "")
    if m and int(m.group(2)) and int(m.group(1)):
        fps = min(60.0, int(m.group(1)) / int(m.group(2)))
    return dict(v=v, a=a, w=w, h=h, fps=fps, dur=float((js.get("format") or {}).get("duration") or 0))


def seconds(text):
    """90、1:30、1:02:03.5 → 秒數；空白回傳 None"""
    t = str(text or "").strip().replace("：", ":")
    if not t:
        return None
    if not re.fullmatch(r"(\d+:){0,2}\d+(\.\d+)?", t):
        raise RuntimeError(f"時間格式看不懂：{t}（例如 90、1:30、1:02:03）")
    total = 0.0
    for part in t.split(":"):
        total = total * 60 + float(part)
    return total


def ffmpeg(E, args, out, dur, label):
    """執行 ffmpeg，回報百分比和剩餘時間；失敗丟例外，取消丟 KeyboardInterrupt"""
    E.status(label)
    cmd = [E.FFMPEG, "-hide_banner", "-v", "error", "-y"] + args + ["-progress", "pipe:1", "-nostats", str(out)]
    errlog = Path(str(out) + ".log")
    with open(errlog, "w", encoding="utf-8") as err:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, text=True)
        t0, last = time.time(), 0
        for line in p.stdout:
            if E.cancelled():
                p.kill()
                break
            if line.startswith("out_time_us=") and dur and time.time() - last > 0.5:
                last = time.time()
                try:
                    pct = min(1.0, max(0.0, int(line.split("=")[1]) / 1e6 / dur))
                except ValueError:
                    continue
                left = ""
                if pct > 0.02:
                    m, s = divmod(int((time.time() - t0) * (1 - pct) / pct), 60)
                    left = f"剩 {m:02d}:{s:02d}"
                E.emit("progress", pct=pct, speed=left)
        rc = p.wait()
    msg = errlog.read_text("utf-8", "replace").strip()[-300:]
    errlog.unlink(missing_ok=True)
    if E.cancelled():
        Path(out).unlink(missing_ok=True)
        raise KeyboardInterrupt
    if rc != 0 or not Path(out).is_file() or Path(out).stat().st_size == 0:
        Path(out).unlink(missing_ok=True)
        raise RuntimeError(f"處理失敗：{msg or rc}")


def encode(E, before, after, out, dur, label, bitrate, crf):
    """重新編碼成 H.264：先用手機的硬體編碼（快、省電），不行再用 CPU"""
    tail = ["-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart"]
    if E.encoder_ok("h264_mediacodec"):
        try:
            ffmpeg(E, before + after + ["-c:v", "h264_mediacodec", "-b:v", bitrate] + tail, out, dur, label)
            return
        except RuntimeError as e:
            E.log(f"⚠ 硬體編碼失敗，改用 CPU…（{str(e)[:100]}）")
    ffmpeg(E, before + after + ["-c:v", "libx264", "-preset", "veryfast", "-crf", crf] + tail, out, dur, label)


def compress(E, src, out_dir, name, opts):
    i = info(E, src)
    if not i["v"]:
        raise RuntimeError("這個檔案沒有畫面，請用「轉 MP3」。")
    cap, bitrate, crf = LEVELS.get(opts.get("level"), LEVELS["mid"])
    scale = []
    if min(i["w"], i["h"]) > cap:                 # 只縮小，不放大；直的、橫的都看短邊
        scale = ["-vf", f"scale=-2:{cap}" if i["w"] >= i["h"] else f"scale={cap}:-2"]
    else:
        scale = ["-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
    out = E.sc.unique_path(out_dir / f"{name}_壓縮.mp4")
    encode(E, ["-i", str(src)], ["-map", "0:v:0", "-map", "0:a:0?"] + scale, out, i["dur"], "壓縮中…", bitrate, crf)
    old, new = Path(src).stat().st_size, out.stat().st_size
    if new >= old:
        out.unlink()
        raise RuntimeError("壓縮後沒有變小，保留原檔就好（可以改選「省空間」再試）。")
    E.log(f"✔ {E.sc.vt.human_size(old)} → {E.sc.vt.human_size(new)}（省下 {100 - new * 100 // old}%）")
    return out


def to_mp3(E, src, out_dir, name, opts):
    i = info(E, src)
    if not i["a"]:
        raise RuntimeError("這個影片沒有聲音軌，無法轉成 MP3。")
    q = str(opts.get("aq") or "192")
    out = E.sc.unique_path(out_dir / f"{name}.mp3")
    ffmpeg(E, ["-i", str(src), "-vn", "-c:a", "libmp3lame", "-b:a", f"{q}k"], out, i["dur"], "轉成 MP3…")
    return out


def cut(E, src, out_dir, name, opts):
    i = info(E, src)
    a, b = seconds(opts.get("start")) or 0.0, seconds(opts.get("end"))
    b = i["dur"] if b is None else min(b, i["dur"] or b)
    if i["dur"] and a >= i["dur"]:
        raise RuntimeError(f"開始時間超過影片長度（{int(i['dur'])} 秒）。")
    if b <= a:
        raise RuntimeError("結束時間要比開始時間晚。")
    ext = ".mp4" if i["v"] else Path(src).suffix
    out = E.sc.unique_path(out_dir / f"{name}_剪輯{ext}")
    before, after = ["-ss", f"{a:.3f}", "-i", str(src)], ["-t", f"{b - a:.3f}"]
    if opts.get("exact") and i["v"]:
        encode(E, before, after + ["-map", "0:v:0", "-map", "0:a:0?"], out, b - a, "精準剪輯中…", "8M", "21")
    else:                                         # 不重新編碼：很快，但起點會對齊到前一個關鍵影格
        ffmpeg(E, before + after + ["-map", "0:v:0?", "-map", "0:a?", "-c", "copy", "-avoid_negative_ts", "make_zero"],
               out, b - a, "剪輯中…")
    return out


def merge(E, sources, out_dir, name, opts):
    if len(sources) < 2:
        raise RuntimeError("合併至少要選兩個影片。")
    infos = [info(E, s) for s in sources]
    if not all(i["v"] for i in infos):
        raise RuntimeError("合併的檔案都要是影片。")
    total = sum(i["dur"] for i in infos)
    out = E.sc.unique_path(out_dir / f"{name}_合併.mp4")

    def key(i):
        v, a = i["v"], i["a"] or {}
        return (v.get("codec_name"), i["w"], i["h"], v.get("pix_fmt"), v.get("avg_frame_rate"), v.get("time_base"),
                a.get("codec_name"), a.get("sample_rate"), a.get("channels"))

    if len({key(i) for i in infos}) == 1 and infos[0]["v"].get("codec_name") in ("h264", "hevc"):
        lst = out_dir / "list.txt"
        lst.write_text("".join("file '%s'\n" % str(s).replace("'", "'\\''") for s in sources), "utf-8")
        try:
            ffmpeg(E, ["-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", "-movflags", "+faststart"],
                   out, total, "合併中（不重新編碼）…")
            return out
        finally:
            lst.unlink(missing_ok=True)
    # 規格不同：統一成第一個影片的畫面大小，比例不同補黑邊；沒有聲音的補靜音
    w, h, fps = infos[0]["w"] // 2 * 2, infos[0]["h"] // 2 * 2, infos[0]["fps"]
    inputs, graph = [], []
    for k, (s, i) in enumerate(zip(sources, infos)):
        inputs += ["-i", str(s)]
        graph.append(f"[{k}:v:0]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
                     f"setsar=1,fps={fps:.3f},format=yuv420p[v{k}]")
        if i["a"]:
            graph.append(f"[{k}:a:0]aresample=48000,aformat=channel_layouts=stereo,apad,atrim=0:{i['dur']:.3f}[a{k}]")
        else:
            graph.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{i['dur']:.3f}[a{k}]")
    graph.append("".join(f"[v{k}][a{k}]" for k in range(len(sources))) + f"concat=n={len(sources)}:v=1:a=1[v][a]")
    encode(E, inputs, ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]"],
           out, total, "合併中（規格不同，需要重新編碼）…", "8M" if min(w, h) > 720 else "5M", "22")
    return out


def run(job, E):
    out_dir = Path(job["out"])
    out_dir.mkdir(parents=True, exist_ok=True)
    sources = [Path(p) for p in job.get("inputs") or []]
    if not sources:
        raise RuntimeError("沒有選擇檔案。")
    opts = job.get("opts") or {}
    tool = job["tool"]
    names = job.get("names") or [s.name for s in sources]
    name = E.sc._safe(Path(names[0]).stem)[:60].rstrip(" ._") or "video"
    E.emit("title", v=names[0] if len(names) == 1 else f"{names[0]} 等 {len(names)} 個")
    if tool == "merge":
        out = merge(E, sources, out_dir, name, opts)
    else:
        fn = {"compress": compress, "mp3": to_mp3, "cut": cut}.get(tool)
        if not fn:
            raise RuntimeError(f"不認識的工具：{tool}")
        out = fn(E, sources[0], out_dir, name, opts)
    E.emit("file", path=str(out), kind="audio" if out.suffix == ".mp3" else "video")
