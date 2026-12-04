"""手機版影片工具：壓縮、轉 MP3、剪輯、合併、直橫轉換、綠幕去背、剪掉靜音、批次片頭片尾。
由 engine.py 呼叫，E 是 engine 模組（回報進度、取消、ffmpeg 路徑）。"""
import json
import os
import re
import subprocess
import sys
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


def ffmpeg(E, args, out, dur, label, analyze=None):
    """執行 ffmpeg，回報百分比和剩餘時間；失敗丟例外，取消丟 KeyboardInterrupt。
    analyze＝只分析不輸出影片：給暫存紀錄檔路徑，回傳 ffmpeg 的完整訊息"""
    E.status(label)
    cmd = [E.FFMPEG, "-hide_banner", "-v", "info" if analyze else "error", "-y"] + args + \
        ["-progress", "pipe:1", "-nostats"] + (["-f", "null", "-"] if analyze else [str(out)])
    errlog = Path(analyze or (str(out) + ".log"))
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
    full = errlog.read_text("utf-8", "replace")
    msg = full.strip()[-300:]
    errlog.unlink(missing_ok=True)
    if E.cancelled():
        if not analyze:
            Path(out).unlink(missing_ok=True)
        raise KeyboardInterrupt
    if analyze:
        if rc != 0:
            raise RuntimeError(f"分析失敗：{msg or rc}")
        return full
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


# ───────────── 直式／橫式轉換 ─────────────
ORIENTS = {"wide": (1920, 1080), "tall": (1080, 1920), "square": (1080, 1080)}


def orient(E, src, out_dir, name, opts):
    i = info(E, src)
    if not i["v"]:
        raise RuntimeError("這個檔案沒有畫面。")
    W, H = ORIENTS.get(opts.get("target"), ORIENTS["wide"])
    style = opts.get("style") or "blur"
    if style == "blur":                           # 兩邊用模糊的畫面填滿
        graph = (f"[0:v]split=2[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                 f"scale={W // 4}:{H // 4},boxblur=6:2,scale={W}:{H},eq=brightness=-0.06[bg];"
                 f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
    else:
        color = "white" if style == "white" else "black"
        graph = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1,"
                 f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={color},format=yuv420p[v]")
    out = E.sc.unique_path(out_dir / f"{name}_{W}x{H}.mp4")
    encode(E, ["-i", str(src)], ["-filter_complex", graph, "-map", "[v]", "-map", "0:a:0?"], out, i["dur"],
           "轉換畫面中…", "8M", "22")
    return out


# ───────────── 綠幕／藍幕去背 ─────────────
def chroma(E, src, out_dir, name, opts, extra):
    i = info(E, src)
    if not i["v"]:
        raise RuntimeError("這個檔案沒有畫面。")
    W, H = i["w"] // 2 * 2, i["h"] // 2 * 2
    blue = opts.get("key") == "blue"
    sim = {"low": 0.10, "mid": 0.18, "high": 0.28}.get(opts.get("strength"), 0.18)
    key = f"colorkey={'0x0047BB' if blue else '0x00B140'}:{sim}:0.08,despill=type={'blue' if blue else 'green'}"
    bg = opts.get("bg") or "black"
    if bg in ("image", "video"):
        if not extra.get("bg"):
            raise RuntimeError("請先選背景圖片或背景影片。")
        back = (["-loop", "1"] if bg == "image" else ["-stream_loop", "-1"]) + ["-i", str(extra["bg"])]
    else:
        back = ["-f", "lavfi", "-i", f"color=c={'white' if bg == 'white' else 'black'}:s={W}x{H}:r=30"]
    graph = (f"[1:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[bg];"
             f"[0:v]scale={W}:{H},setsar=1,{key}[fg];[bg][fg]overlay=0:0:shortest=1,format=yuv420p[v]")
    out = E.sc.unique_path(out_dir / f"{name}_去背.mp4")
    encode(E, ["-i", str(src)] + back,
           ["-filter_complex", graph, "-map", "[v]", "-map", "0:a:0?", "-t", f"{i['dur']:.3f}"], out, i["dur"],
           "去背中…", "8M", "22")
    return out


# ───────────── 自動剪掉無聲片段 ─────────────
def keep_ranges(log, dur, pad=0.15):
    """silencedetect 的訊息 → (無聲段數, 要保留的 (開始, 結束) 清單)"""
    silences, start = [], None
    for line in log.splitlines():
        m = re.search(r"silence_start: (-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
        m = re.search(r"silence_end: ([\d.]+)", line)
        if m and start is not None:
            silences.append((start, float(m.group(1))))
            start = None
    if start is not None:
        silences.append((start, dur))
    keep, t = [], 0.0
    for a, b in silences:
        if a + pad > t:
            keep.append((t, a + pad))
        t = max(t, b - pad)
    if t < dur:
        keep.append((t, dur))
    return len(silences), [(max(0.0, a), min(dur, b)) for a, b in keep if b - a > 0.05]


def cut_silence(E, src, out_dir, name, opts):
    i = info(E, src)
    if not i["a"]:
        raise RuntimeError("這個檔案沒有聲音，無法判斷哪裡沒講話。")
    db = {"normal": -35, "loose": -28, "strict": -45}.get(opts.get("noise"), -35)
    min_len = max(0.3, float(opts.get("minlen") or 0.8))
    log = ffmpeg(E, ["-i", str(src), "-vn", "-af", f"silencedetect=noise={db}dB:d={min_len:g}"], "-", i["dur"],
                 "分析聲音中…", analyze=out_dir / "silence.log")
    found, keep = keep_ranges(log, i["dur"])
    new_dur = sum(b - a for a, b in keep)
    if not found or not keep or i["dur"] - new_dur < 0.2:
        raise RuntimeError("沒有找到可以剪掉的無聲片段（判斷標準改「寬鬆」，或把最短無聲時間調短）。")
    video = bool(i["v"])
    parts, seq = [], ""
    for k, (a, b) in enumerate(keep):
        if video:
            parts.append(f"[0:v:0]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{k}]")
        parts.append(f"[0:a:0]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{k}]")
        seq += (f"[v{k}]" if video else "") + f"[a{k}]"
    parts.append(f"{seq}concat=n={len(keep)}:v={int(video)}:a=1" + ("[v][a]" if video else "[a]"))
    graph = ";".join(parts)
    if len(graph) > 120000:                       # 指令列長度有上限
        raise RuntimeError("停頓的段落太多，請把「最短無聲時間」調長一點再試。")
    E.log(f"找到 {found} 段無聲，剪掉約 {i['dur'] - new_dur:.0f} 秒")
    if video:
        out = E.sc.unique_path(out_dir / f"{name}_剪掉靜音.mp4")
        encode(E, ["-i", str(src)], ["-filter_complex", graph, "-map", "[v]", "-map", "[a]"], out, new_dur,
               "剪掉靜音中…", "8M", "22")
    else:
        out = E.sc.unique_path(out_dir / f"{name}_剪掉靜音.mp3")
        ffmpeg(E, ["-i", str(src), "-filter_complex", graph, "-map", "[a]", "-c:a", "libmp3lame", "-b:a", "192k"],
               out, new_dur, "剪掉靜音中…")
    return out


# ───────────── 批次加片頭片尾／浮水印 ─────────────
CORNERS = {"tl": "{m}:{m}", "tr": "W-w-{m}:{m}", "bl": "{m}:H-h-{m}", "br": "W-w-{m}:H-h-{m}"}


def brand_one(E, src, out_dir, name, opts, extra, label):
    i = info(E, src)
    if not i["v"]:
        raise RuntimeError("不是影片。")
    W, H, fps = i["w"] // 2 * 2, i["h"] // 2 * 2, i["fps"]
    inputs, graph, seq, total, parts = [], [], "", 0.0, 0
    logo = extra.get("logo")
    for kind, path in (("intro", extra.get("intro")), ("main", src), ("outro", extra.get("outro"))):
        if not path:
            continue
        x = i if kind == "main" else info(E, path)
        if not x["v"]:
            raise RuntimeError("片頭和片尾要是影片。")
        inputs += ["-i", str(path)]
        graph.append(f"[{parts}:v:0]scale={W}:{H}:force_original_aspect_ratio=decrease,"
                     f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps={fps:.3f},format=yuv420p[v{kind}]")
        if x["a"]:
            graph.append(f"[{parts}:a:0]aresample=48000,aformat=channel_layouts=stereo,apad,"
                         f"atrim=0:{x['dur']:.3f}[a{kind}]")
        else:
            graph.append(f"anullsrc=r=48000:cl=stereo,atrim=0:{x['dur']:.3f}[a{kind}]")
        seq += f"[v{kind}][a{kind}]"
        total += x["dur"]
        parts += 1
    if logo:                                      # 浮水印只加在正片上
        inputs += ["-i", str(logo)]
        pos = CORNERS.get(opts.get("position"), CORNERS["br"]).format(m=max(8, min(W, H) * 3 // 100))
        graph.append(f"[{parts}:v]scale={max(16, W * 15 // 100)}:-1,format=rgba,colorchannelmixer=aa=0.8[wm];"
                     f"[vmain][wm]overlay={pos},format=yuv420p[vmw]")
        seq = seq.replace("[vmain]", "[vmw]")
    graph.append(f"{seq}concat=n={parts}:v=1:a=1[v][a]")
    out = E.sc.unique_path(out_dir / f"{name}_成品.mp4")
    encode(E, inputs, ["-filter_complex", ";".join(graph), "-map", "[v]", "-map", "[a]"], out, total, label,
           "8M" if min(W, H) > 720 else "5M", "22")
    return out


def brand(E, sources, out_dir, names, opts, extra):
    if not any(extra.get(k) for k in ("intro", "outro", "logo")):
        raise RuntimeError("請至少選片頭、片尾或浮水印圖片其中一項。")
    ok, errors = 0, []
    for k, (src, original) in enumerate(zip(sources, names), 1):
        name = E.sc._safe(Path(original).stem)[:60].rstrip(" ._") or "video"
        try:
            out = brand_one(E, src, out_dir, name, opts, extra, f"處理第 {k}/{len(sources)} 個…")
        except RuntimeError as e:                 # 一個失敗不影響其他的
            errors.append(f"{original}：{e}")
            E.log(f"✘ {errors[-1][:200]}")
            continue
        E.emit("file", path=str(out), kind="video")
        ok += 1
    if not ok:
        raise RuntimeError("全部處理失敗：" + errors[0][:200])
    if errors:
        E.log(f"完成 {ok} 個，失敗 {len(errors)} 個")


def run_subs(E, tool, src, out_dir, name, opts, extra):
    import subs
    me = sys.modules[__name__]
    if tool == "transcribe":
        outs = subs.transcribe(E, me, src, out_dir, name, opts)
    elif tool == "translate":
        outs = subs.translate(E, src, out_dir, name, opts)
    elif tool == "summary":
        outs = subs.summary(E, src, out_dir, name, opts)
    else:
        if not extra.get("sub"):
            raise RuntimeError("請先選字幕檔。")
        outs = subs.burn(E, me, src, extra["sub"], out_dir, name, opts)
    for out in outs:
        E.emit("file", path=str(out), kind="video" if out.suffix == ".mp4" else "text")


def run(job, E):
    out_dir = Path(job["out"])
    out_dir.mkdir(parents=True, exist_ok=True)
    sources = [Path(p) for p in job.get("inputs") or []]
    if job["tool"] == "model":                  # 只下載語音模型
        import subs
        opts = job.get("opts") or {}
        key = opts.get("model") or "sensevoice"
        E.emit("title", v=(job.get("names") or [key])[0])
        subs.ensure_model(E, key)
        if subs.MODELS[key]["engine"] == "whisper":
            subs.ensure_vad(E)
        E.log("✔ 模型已下載")
        return
    if job["tool"] == "glogin":                 # 在瀏覽器登入 Google（YouTube／雲端硬碟）
        google_login(E, job.get("opts") or {})
        return
    if not sources:
        raise RuntimeError("沒有選擇檔案。")
    opts = job.get("opts") or {}
    tool = job["tool"]
    names = job.get("names") or [s.name for s in sources]
    name = E.sc._safe(Path(names[0]).stem)[:60].rstrip(" ._") or "video"
    E.emit("title", v=names[0] if len(names) == 1 else f"{names[0]} 等 {len(names)} 個")
    extra = {k: Path(v) for k, v in (job.get("extra") or {}).items()}
    if tool in ("transcribe", "burn", "translate", "summary"):
        run_subs(E, tool, sources[0], out_dir, name, opts, extra)
        return
    if tool == "upload":
        if len(sources) > 1 and opts.get("merge"):          # 自動上傳：同一場直播的片段先合併再上傳
            E.status("先合併片段…")
            merged = merge(E, sources, out_dir, name, opts)
            upload(E, merged, Path(names[0]).stem + "_合併.mp4", dict(opts, parts=len(sources)), extra)
        else:
            upload(E, sources[0], names[0], opts, extra)
        return
    if tool == "brand":
        brand(E, sources, out_dir, names, opts, extra)
        return
    if tool == "merge":
        out = merge(E, sources, out_dir, name, opts)
    elif tool == "chroma":
        out = chroma(E, sources[0], out_dir, name, opts, extra)
    else:
        fn = {"compress": compress, "mp3": to_mp3, "cut": cut, "orient": orient, "silence": cut_silence}.get(tool)
        if not fn:
            raise RuntimeError(f"不認識的工具：{tool}")
        out = fn(E, sources[0], out_dir, name, opts)
    E.emit("file", path=str(out), kind="audio" if out.suffix == ".mp3" else "video")


# ─────────── 上傳（YouTube、Google 雲端硬碟、B 站；和電腦版同一套程式） ───────────
PHONE_LOGIN = [("請重新掃碼登入", "請在選單「登入網站」重新登入 Bilibili"), ("掃碼登入", "在選單「登入網站」登入 Bilibili"),
               ("還沒登入 B 站", "還沒登入 B 站：請在選單「登入網站」登入 Bilibili")]


def _phone(msg):
    for a, b in PHONE_LOGIN:
        msg = msg.replace(a, b)
    return msg


def google_login(E, opts):
    import uploaders as up
    part = opts.get("part") if opts.get("part") in up.GOOGLE_SCOPES else "yt"
    E.emit("title", v=f"登入 Google（{up.GOOGLE_NAMES[part]}）")
    if not up.google_client():
        raise RuntimeError("還沒選擇 Google 憑證檔：到「上傳帳號」按「選擇憑證檔」。")
    E.status("請在瀏覽器完成登入…")
    E.log("瀏覽器會打開 Google 登入；看到「Google 尚未驗證這個應用程式」時按「進階」→「前往」，勾選全部權限後按「繼續」。")
    try:
        missing = up.google_login(lambda u: E.emit("open_url", url=u), part, cancel=E.cancelled)
    except up.Cancelled:
        raise KeyboardInterrupt
    if missing:
        E.log("⚠ 沒有勾選全部權限：" + "、".join(missing) + "。請再登入一次並勾選全部。")
    else:
        E.log(f"✔ 已登入 Google（{up.GOOGLE_NAMES[part]}）")


def upload(E, src, name, opts, extra):
    import uploaders as up
    stem = Path(name).stem
    # 引擎拿到的是暫存的複本（0.mp4），改回原本的檔名，雲端硬碟和 B 站才會顯示正確名稱
    real = src.with_name(E.sc._safe(Path(name).name)[:120] or src.name)
    if real != src:
        os.replace(src, real)
        src = real
    chap = ""
    if extra.get("desc") and extra["desc"].is_file():
        chap = extra["desc"].read_text("utf-8", "replace").strip()

    tags = re.findall(r"\[([^\]]+)\]", stem)          # 直播錄影檔名：[2026-12-02 20-01-00][主播][標題]
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})[ _T](\d{2})[-_:](\d{2})", stem)
    vals = {"{檔名}": stem, "{主播}": tags[1] if len(tags) >= 3 else "", "{標題}": tags[2] if len(tags) >= 3 else "",
            "{日期}": f"{m[1]}-{m[2]}-{m[3]}" if m else time.strftime("%Y-%m-%d"),
            "{時間}": f"{m[4]}:{m[5]}" if m else time.strftime("%H:%M"), "{片段數}": str(opts.get("parts") or 1)}

    def fill(t):
        t = (t or "").replace("{章節}", chap)
        for k, v in vals.items():
            t = t.replace(k, v)
        return t.replace("<", "＜").replace(">", "＞").strip()
    title = fill(opts.get("title") or "{檔名}") or stem
    desc = fill(opts.get("desc") if opts.get("desc") is not None else "{章節}")
    tags = [t.strip() for t in re.split(r"[,，、]", opts.get("tags") or "") if t.strip()]
    dests = [d for d in (opts.get("dests") or ["yt"]) if d in ("yt", "drive", "bili")]
    names = {"yt": "YouTube", "drive": "雲端硬碟", "bili": "B 站"}
    E.emit("title", v=f"上傳 {title}")
    fails = []
    for i, d in enumerate(dests):
        if E.cancelled():
            raise KeyboardInterrupt
        E.status(f"上傳到 {names[d]}…")
        E.log(f"⬆ {names[d]}：{src.name}")
        last = [0.0]

        def prog(sent, total, spd, i=i):
            if time.time() - last[0] < 0.5 and sent < total:
                return
            last[0] = time.time()
            left = (total - sent) / spd if spd else 0
            E.emit("progress", pct=(i + sent / max(1, total)) / len(dests),
                   speed=f"{E.sc.vt.human_size(spd)}/s" + (f" 剩 {int(left // 60)}:{int(left % 60):02d}" if left else ""))
        try:
            if d == "yt":
                link = up.youtube_upload(str(src), title, desc, tags, opts.get("cat") or "22",
                                         opts.get("priv") or "unlisted", subtitle=extra.get("sub"),
                                         thumbnail=extra.get("thumb"), progress=prog, cancel=E.cancelled, log=E.log,
                                         playlist=opts.get("playlist") or "", language=opts.get("lang") or "zh-TW")
            elif d == "drive":
                link = up.drive_upload(str(src), opts.get("folder") or "VideoTool", bool(opts.get("share")),
                                       progress=prog, cancel=E.cancelled, log=E.log)
            else:
                link = up.bili_upload(str(src), title, desc, tags, int(opts.get("tid") or 21),
                                      2 if opts.get("copy") == "2" else 1, opts.get("src") or "",
                                      cover=extra.get("thumb"), ffmpeg=E.FFMPEG, ffprobe=E.FFPROBE, tmp=src.parent,
                                      progress=prog, cancel=E.cancelled, log=E.log)
            E.emit("link", dest=names[d], url=link)
            E.log(f"  ✔ {names[d]} 完成：{link}")
        except up.Cancelled:
            raise KeyboardInterrupt
        except Exception as e:
            msg = _phone(str(e))
            E.log(f"  ✘ {names[d]}：{msg}")
            fails.append(f"{names[d]}：{msg}")
    if fails:
        raise RuntimeError("上傳失敗　" + "；".join(fails))
