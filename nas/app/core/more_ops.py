"""
奇奇828 影片工具 — 進階功能（more_ops.py）

去雜音、人聲／伴奏分離（簡易）、綠幕去背、直橫轉換（模糊背景）、
批次加片頭片尾／浮水印、自動剪掉無聲片段、字幕重點摘要。
由 video_ops.register_more() 加進「更多功能」分頁。
"""

import math
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

import video_tool as vt
from video_ops import (F, OUT, OUTDIR, OpError, need, num, info_of, out_path, venc, aenc, mux_args, ffrun,
                       base_cmd, done, script_arg, esc_path, find_font, COLORS, POSITIONS, pos_expr)

ON = (True, "1", "true", "True")


def hms(sec):
    """1:23、1:02:03 這種短格式"""
    sec = int(round(sec))
    h, r = divmod(sec, 3600)
    m, s_ = divmod(r, 60)
    return f"{h}:{m:02d}:{s_:02d}" if h else f"{m}:{s_:02d}"
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts", ".flv", ".wmv", ".mts", ".m2ts", ".3gp"}


def minfo(path):
    """影片或純聲音檔都能讀（vt.probe 只接受有畫面的檔案）"""
    import json
    try:
        out = vt.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
                     capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120).stdout
        data = json.loads(out or "{}")
    except Exception as e:
        raise OpError(f"無法讀取檔案資訊：{path}（{e}）")
    if not data.get("streams"):
        raise OpError(f"無法讀取檔案（可能不是影片或聲音檔）：{path}")
    v = next((x for x in data["streams"] if x.get("codec_type") == "video"
              and not (x.get("disposition") or {}).get("attached_pic")), None)
    a = next((x for x in data["streams"] if x.get("codec_type") == "audio"), None)
    if v is not None:
        info = info_of(path)
    else:
        info = {"vcodec": None, "width": 0, "height": 0, "disp_w": 0, "disp_h": 0, "fps": "30/1",
                "duration": float((data.get("format") or {}).get("duration") or 0)}
    info["acodec"] = a.get("codec_name") if a else None
    info["channels"] = a.get("channels") if a else None
    return info


def _is_audio_only(info):
    return not info.get("vcodec")


# ───────────────────────── 去雜音 ─────────────────────────
NOISE_LEVELS = {"輕微（保留最多細節）": 10, "中等（一般錄音）": 18, "強（風聲、冷氣聲很明顯）": 28}


def op_denoise(p):
    src = need(p, "input", "影片或音訊")
    info = minfo(src)
    if not info.get("acodec"):
        raise OpError("這個檔案沒有聲音。")
    nr = NOISE_LEVELS.get(p.get("level"), 18)
    af = [f"highpass=f={int(num(p, 'highpass', 80, int))}", f"afftdn=nr={nr}:nf=-30:tn=1"]
    if p.get("hum") in ON:                        # 台灣電源 60Hz 嗡嗡聲
        af += ["bandreject=f=60:width_type=q:w=4", "bandreject=f=120:width_type=q:w=4"]
    if p.get("voice") in ON:
        af += ["lowpass=f=12000", "equalizer=f=3000:t=q:w=1.2:g=2"]
    if p.get("normalize") in ON:
        af += ["loudnorm=I=-16:TP=-1.5:LRA=11"]
    audio_only = _is_audio_only(info)
    ext = Path(src).suffix.lower() if audio_only else ".mp4"
    if audio_only and ext not in (".mp3", ".m4a", ".wav", ".flac", ".aac", ".ogg", ".opus"):
        ext = ".m4a"
    out = out_path(p, src, "去雜音", ext)
    print(f"降噪強度：{p.get('level')}　｜　濾鏡：{', '.join(af)}", flush=True)
    cmd = base_cmd() + ["-i", src]
    if audio_only:
        acodec = {".mp3": ["-c:a", "libmp3lame", "-b:a", "192k"], ".wav": ["-c:a", "pcm_s16le"],
                  ".flac": ["-c:a", "flac"], ".ogg": ["-c:a", "libvorbis", "-q:a", "6"],
                  ".opus": ["-c:a", "libopus", "-b:a", "128k"]}.get(ext, ["-c:a", "aac", "-b:a", "192k"])
        cmd += ["-map", "0:a:0", "-af", ",".join(af)] + acodec
    else:
        cmd += ["-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-af", ",".join(af)] + aenc(".mp4") + mux_args(out)
    ffrun(cmd + [str(out)], info["duration"], [out])
    done(out)


# ───────────────────────── 人聲／伴奏分離（簡易） ─────────────────────────
VOCAL_MODES = ["去掉人聲（做伴奏／卡拉OK）", "只留人聲（盡量）"]


def op_vocal(p):
    src = need(p, "input", "歌曲或影片")
    info = minfo(src)
    if not info.get("acodec"):
        raise OpError("這個檔案沒有聲音。")
    if (info.get("channels") or 2) < 2:
        raise OpError("這是單聲道的聲音，簡易分離需要立體聲（左右聲道）才能運作。")
    karaoke = p.get("mode", VOCAL_MODES[0]) == VOCAL_MODES[0]
    if karaoke:
        # 人聲通常在正中間：左減右、右減左就能消掉；保留低音（大鼓、貝斯也在中間）
        af = ("asplit=2[a][b];[a]pan=stereo|c0=c0-c1|c1=c1-c0[side];"
              "[b]lowpass=f=150,pan=stereo|c0=0.5*c0+0.5*c1|c1=0.5*c0+0.5*c1[bass];"
              "[side][bass]amix=inputs=2:normalize=0,volume=1.4")
        suffix = "伴奏"
    else:
        # 中間的聲音（左右相同的部分），再用頻段限制在人聲範圍
        af = ("pan=mono|c0=0.5*c0+0.5*c1,highpass=f=120,lowpass=f=7000,"
              "afftdn=nr=12:nf=-35,pan=stereo|c0=c0|c1=c0")
        suffix = "人聲"
    fmt = p.get("format", "MP3")
    ext = {"MP3": ".mp3", "WAV": ".wav", "M4A": ".m4a"}.get(fmt, ".mp3")
    out = out_path(p, src, suffix, ext)
    print("提示：這是不用 AI 的簡易分離，適合人聲錄在正中間的歌曲（大部分流行歌）。"
          "現場錄音、單聲道或混音特殊的歌曲效果會比較差。", flush=True)
    acodec = {".mp3": ["-c:a", "libmp3lame", "-b:a", "256k"], ".wav": ["-c:a", "pcm_s16le"]}.get(
        ext, ["-c:a", "aac", "-b:a", "256k"])
    ffrun(base_cmd() + ["-i", src, "-vn", "-filter_complex", af] + acodec + [str(out)], info["duration"], [out])
    done(out)


# ───────────────────────── 綠幕去背 ─────────────────────────
KEY_COLORS = {"綠幕": "0x00B140", "藍幕": "0x0047BB", "自訂顏色": None}
BG_MODES = ["透明背景（WebM，可疊到其他影片上）", "換成圖片", "換成另一段影片", "換成純色"]


def op_chroma(p):
    src = need(p, "input", "綠幕影片")
    info = info_of(src)
    key = KEY_COLORS.get(p.get("key"), "0x00B140")
    if key is None:
        key = (p.get("custom_color") or "").strip().lstrip("#")
        if not re.fullmatch(r"[0-9a-fA-F]{6}", key):
            raise OpError("自訂顏色請輸入 6 碼色碼，例如 00B140。")
        key = "0x" + key
    sim = max(0.01, min(0.6, num(p, "similarity", 0.15)))
    blend = max(0.0, min(0.5, num(p, "blend", 0.08)))
    W, H = info["disp_w"], info["disp_h"]
    W, H = W - W % 2, H - H % 2
    keyf = f"colorkey={key}:{sim:g}:{blend:g},despill=type=green" if "B140" in key or key.lower().endswith("00ff00") \
        else f"colorkey={key}:{sim:g}:{blend:g}"
    if "0047BB" in key:
        keyf = f"colorkey={key}:{sim:g}:{blend:g},despill=type=blue"
    mode = p.get("background", BG_MODES[0])
    work = tempfile.mkdtemp(prefix="videotool_")
    try:
        if mode == BG_MODES[0]:
            out = out_path(p, src, "去背", ".webm")
            cmd = base_cmd() + ["-i", src, "-map", "0:v:0", "-map", "0:a?", "-vf", keyf + ",format=yuva420p",
                                "-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0", "-row-mt", "1", "-deadline", "good",
                                "-cpu-used", "4", "-auto-alt-ref", "0", "-c:a", "libopus", "-b:a", "128k", str(out)]
        else:
            out = out_path(p, src, "去背", ".mp4")
            if mode == BG_MODES[1]:
                bg = need(p, "bg_image", "背景圖片")
                inp = ["-loop", "1", "-i", bg]
            elif mode == BG_MODES[2]:
                bg = need(p, "bg_video", "背景影片")
                inp = ["-stream_loop", "-1", "-i", bg]
            else:
                col = COLORS.get(p.get("bg_color"), "white")
                inp = ["-f", "lavfi", "-i", f"color=c={col}:s={W}x{H}:r=30"]
            graph = (f"[1:v]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1[bg];"
                     f"[0:v]scale={W}:{H},{keyf}[fg];[bg][fg]overlay=0:0:shortest=1,format=yuv420p[v]")
            cmd = base_cmd() + ["-i", src] + inp + script_arg("filter_complex", graph, work) + \
                ["-map", "[v]", "-map", "0:a?"] + venc(".mp4") + aenc(".mp4") + ["-t", f"{info['duration']:.3f}"] + \
                mux_args(out) + [str(out)]
        print(f"去背顏色：{key}　相似度 {sim:g}　邊緣柔化 {blend:g}", flush=True)
        print("提示：邊緣還有綠色就把「相似度」調高一點（0.2～0.3）；人物被吃掉就調低。", flush=True)
        ffrun(cmd, info["duration"], [out])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    done(out)


# ───────────────────────── 直式／橫式轉換（模糊背景） ─────────────────────────
ORIENTS = {"直式 → 橫式 16:9（1920×1080）": (1920, 1080), "橫式 → 直式 9:16（1080×1920，短影音）": (1080, 1920),
           "轉成正方形 1:1（1080×1080）": (1080, 1080), "直式 → 橫式 16:9（1280×720）": (1280, 720)}
BG_STYLES = ["模糊背景", "黑色背景", "白色背景"]


def op_orient(p):
    src = need(p, "input", "影片")
    info = info_of(src)
    W, H = ORIENTS.get(p.get("target"), (1920, 1080))
    style = p.get("style", BG_STYLES[0])
    if style == BG_STYLES[0]:
        blur = max(5, min(60, num(p, "blur", 25, int)))
        graph = (f"[0:v]split=2[a][b];"
                 f"[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                 f"scale={W // 4}:{H // 4},boxblur={max(2, blur // 4)}:2,scale={W}:{H},eq=brightness=-0.06[bg];"
                 f"[b]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1[fg];"
                 f"[bg][fg]overlay=(W-w)/2:(H-h)/2,format=yuv420p[v]")
    else:
        col = "black" if style == BG_STYLES[1] else "white"
        graph = (f"[0:v]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1,"
                 f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color={col},format=yuv420p[v]")
    out = out_path(p, src, f"{W}x{H}", ".mp4")
    print(f"轉成 {W}×{H}，{style}", flush=True)
    ffrun(base_cmd() + ["-i", src, "-filter_complex", graph, "-map", "[v]", "-map", "0:a?"] +
          venc(".mp4") + aenc(".mp4") + mux_args(out) + [str(out)], info["duration"], [out])
    done(out)


# ───────────────────────── 批次加片頭片尾／浮水印 ─────────────────────────
def _norm_chain(idx, W, H, fps, has_audio, dur, label):
    """把一段影片統一成相同解析度、幀率、聲音格式，才能接在一起"""
    v = (f"[{idx}:v]scale={W}:{H}:force_original_aspect_ratio=decrease,setsar=1,"
         f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,fps={fps},format=yuv420p[v{label}]")
    if has_audio:
        a = f"[{idx}:a]aformat=sample_rates=48000:channel_layouts=stereo[a{label}]"
    else:
        a = f"anullsrc=r=48000:cl=stereo,atrim=0:{dur:.3f}[a{label}]"
    return v + ";" + a


def op_batch_brand(p):
    folder = need(p, "folder", "影片資料夾")
    files = sorted(f for f in Path(folder).iterdir() if f.is_file() and f.suffix.lower() in VIDEO_EXT)
    if p.get("subfolders") in ON:
        files = sorted(f for f in Path(folder).rglob("*") if f.is_file() and f.suffix.lower() in VIDEO_EXT)
    files = [f for f in files if "_成品" not in f.stem]
    if not files:
        raise OpError("這個資料夾裡沒有影片。")
    intro = (p.get("intro") or "").strip()
    outro = (p.get("outro") or "").strip()
    wm_img = (p.get("wm_image") or "").strip()
    wm_text = (p.get("wm_text") or "").strip()
    for x, what in ((intro, "片頭"), (outro, "片尾"), (wm_img, "浮水印圖片")):
        if x and not Path(x).is_file():
            raise OpError(f"找不到{what}：{x}")
    if not (intro or outro or wm_img or wm_text):
        raise OpError("請至少設定片頭、片尾、浮水印圖片或浮水印文字其中一項。")
    pos = p.get("position", "右下")
    dest = Path(p["output"]) if (p.get("output") or "").strip() else Path(folder) / "加片頭片尾_成品"
    dest.mkdir(parents=True, exist_ok=True)
    infos = {}
    for f in [intro, outro]:
        if f:
            infos[f] = info_of(f)
    font = esc_path(find_font()) if wm_text else None
    ok = fail = 0
    t0 = time.time()
    for n, f in enumerate(files, 1):
        print(f"\n━━━━ 第 {n}/{len(files)} 個：{f.name} ━━━━", flush=True)
        try:
            info = info_of(str(f))
            W, H = info["disp_w"] - info["disp_w"] % 2, info["disp_h"] - info["disp_h"] % 2
            fps = round(vt.fps_to_float(info.get("fps") or "30/1")) or 30
            margin = max(int(min(W, H) * 0.03), 8)
            inputs, chains, parts = [], [], []
            idx = 0
            main_idx = None
            for kind, path in (("intro", intro), ("main", str(f)), ("outro", outro)):
                if not path:
                    continue
                inputs += ["-i", path]
                inf = info if kind == "main" else infos[path]
                if kind == "main":
                    main_idx = idx
                chains.append(_norm_chain(idx, W, H, fps, bool(inf.get("acodec")), inf["duration"], kind))
                parts.append(kind)
                idx += 1
            # 浮水印只加在正片上
            vmain = "[vmain]"
            if wm_img:
                inputs += ["-i", wm_img]
                size = max(int(W * num(p, "wm_size", 15) / 100), 16)
                x, y = pos_expr(pos, margin, "W", "H", "w", "h")
                op = max(0.1, min(1.0, num(p, "wm_opacity", 80) / 100))
                chains.append(f"[{idx}:v]scale={size}:-1,format=rgba,colorchannelmixer=aa={op:g}[wm];"
                              f"{vmain}[wm]overlay={x}:{y}[vmw]")
                vmain = "[vmw]"
                idx += 1
            if wm_text:
                fs = max(int(H / 22), 14)
                x, y = pos_expr(pos, margin)
                txt = wm_text.replace("\\", "\\\\").replace("'", "’").replace(":", "\\:").replace("%", "\\%")
                chains.append(f"{vmain}drawtext=fontfile={font}:text='{txt}':fontsize={fs}:fontcolor=white@0.85:"
                              f"borderw={max(fs // 14, 1)}:bordercolor=black@0.6:x={x}:y={y}[vmt]")
                vmain = "[vmt]"
            seq = "".join((vmain if k == "main" else f"[v{k}]") + f"[a{k}]" for k in parts)
            chains.append(f"{seq}concat=n={len(parts)}:v=1:a=1[v][a]")
            total = info["duration"] + sum(infos[x]["duration"] for x in (intro, outro) if x)
            out = dest / f"{f.stem}.mp4"
            k = 2
            while out.exists():
                out = dest / f"{f.stem}_{k}.mp4"
                k += 1
            work = tempfile.mkdtemp(prefix="videotool_")
            try:
                ffrun(base_cmd() + inputs + script_arg("filter_complex", ";".join(chains), work) +
                      ["-map", "[v]", "-map", "[a]"] + venc(".mp4") + aenc(".mp4") + mux_args(out) + [str(out)],
                      total, [out])
            finally:
                shutil.rmtree(work, ignore_errors=True)
            print(f"✔ {out.name}", flush=True)
            ok += 1
        except OpError as e:
            if "已停止" in str(e):
                raise
            print(f"✘ {f.name}：{e}", flush=True)
            fail += 1
        sf = os.environ.get("VIDEOTOOL_STOPFILE")
        if sf and os.path.exists(sf):
            print("已停止。", flush=True)
            break
    print(f"\n完成 {ok} 個" + (f"，失敗 {fail} 個" if fail else "") +
          f"，用時 {time.strftime('%H:%M:%S', time.gmtime(time.time() - t0))}", flush=True)
    done(dest)


# ───────────────────────── 自動剪掉無聲片段 ─────────────────────────
SILENCE_LEVELS = {"一般（安靜的房間錄音）": -35, "寬鬆（背景有點吵）": -28, "嚴格（只剪完全沒聲音的）": -45}


def detect_silence(src, db, min_len):
    r = vt.run([vt.FFMPEG, "-hide_banner", "-nostats", "-i", src, "-vn", "-af",
                f"silencedetect=noise={db}dB:d={min_len:g}", "-f", "null", "-"],
               capture_output=True, text=True, encoding="utf-8", errors="replace")
    sil, start = [], None
    for line in r.stderr.splitlines():
        m = re.search(r"silence_start: (-?[\d.]+)", line)
        if m:
            start = max(0.0, float(m.group(1)))
        m = re.search(r"silence_end: ([\d.]+)", line)
        if m and start is not None:
            sil.append((start, float(m.group(1))))
            start = None
    return sil, start


def op_cut_silence(p):
    src = need(p, "input", "影片或錄音")
    info = minfo(src)
    if not info.get("acodec"):
        raise OpError("這個檔案沒有聲音，無法判斷哪裡沒講話。")
    dur = info["duration"]
    db = SILENCE_LEVELS.get(p.get("level"), -35)
    min_len = max(0.3, num(p, "min_silence", 0.8))
    pad = max(0.0, min(1.0, num(p, "padding", 0.15)))
    print(f"分析聲音中（低於 {db} dB、超過 {min_len:g} 秒算無聲）…", flush=True)
    sil, open_start = detect_silence(src, db, min_len)
    if open_start is not None:
        sil.append((open_start, dur))
    keep, t = [], 0.0
    for a, b in sil:
        a2, b2 = a + pad, b - pad
        if a2 > t:
            keep.append((t, a2))
        t = max(t, b2)
    if t < dur:
        keep.append((t, dur))
    keep = [(max(0.0, a), min(dur, b)) for a, b in keep if b - a > 0.05]
    if not sil or not keep:
        raise OpError("沒有找到可以剪掉的無聲片段（可以把「判斷標準」改成寬鬆，或把最短無聲時間調短）。")
    new_dur = sum(b - a for a, b in keep)
    print(f"找到 {len(sil)} 段無聲，剪掉約 {hms(dur - new_dur)}：{hms(dur)} → {hms(new_dur)}",
          flush=True)
    audio_only = _is_audio_only(info)
    ext = ".mp4" if not audio_only else (Path(src).suffix.lower() if Path(src).suffix.lower() in (".mp3", ".m4a", ".wav")
                                          else ".m4a")
    out = out_path(p, src, "剪掉空白", ext)
    work = tempfile.mkdtemp(prefix="videotool_")
    try:
        # 每段 trim 後接起來（比 select 運算式穩定，段數多也不會太慢）
        parts, seq = [], ""
        for i, (a, b) in enumerate(keep):
            if not audio_only:
                parts.append(f"[0:v]trim=start={a:.3f}:end={b:.3f},setpts=PTS-STARTPTS[v{i}]")
            parts.append(f"[0:a]atrim=start={a:.3f}:end={b:.3f},asetpts=PTS-STARTPTS[a{i}]")
            seq += (f"[v{i}]" if not audio_only else "") + f"[a{i}]"
        parts.append(f"{seq}concat=n={len(keep)}:v={0 if audio_only else 1}:a=1" +
                     ("[a]" if audio_only else "[v][a]"))
        cmd = base_cmd() + ["-i", src] + script_arg("filter_complex", ";\n".join(parts), work)
        if audio_only:
            cmd += ["-map", "[a]"] + ({".mp3": ["-c:a", "libmp3lame", "-b:a", "192k"], ".wav": ["-c:a", "pcm_s16le"]}
                                      .get(ext, ["-c:a", "aac", "-b:a", "192k"]))
        else:
            cmd += ["-map", "[v]", "-map", "[a]"] + venc(".mp4") + aenc(".mp4") + mux_args(out)
        ffrun(cmd + [str(out)], new_dur, [out])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    if p.get("report") in ON:
        rep = out.with_suffix(".剪輯紀錄.txt")
        lines = [f"原始長度 {hms(dur)} → {hms(new_dur)}", "", "保留的片段："]
        lines += [f"{hms(a)} – {hms(b)}" for a, b in keep]
        rep.write_text("\n".join(lines), encoding="utf-8")
        print(f"剪輯紀錄：{rep.name}", flush=True)
    done(out)


# ───────────────────────── 字幕重點摘要（不用 AI、不上傳） ─────────────────────────
STOP = set("的了是在我你他她它們這那有和也就都而及與或但又很還要會把被讓給對從到去來嗎呢吧啊喔哦嗯欸耶呀啦哈"
           "一個上下不沒人大中小多少好說看想做用可以什麼怎麼因為所以然後如果就是其實真的這樣那樣現在今天大家")


def _sentences(cues):
    """把字幕合併成句子，保留開始時間"""
    out, buf, t0 = [], "", None
    for st, en, txt in cues:
        txt = re.sub(r"\s+", " ", txt.replace("\n", " ")).strip()
        if not txt:
            continue
        if t0 is None:
            t0 = st
        buf += ("" if not buf or re.match(r"[一-鿿]", txt[:1]) else " ") + txt
        if re.search(r"[。！？!?.]$", txt) or len(buf) >= 12:
            out.append((t0, buf))
            buf, t0 = "", None
    if buf:
        out.append((t0, buf))
    return out


def _tokens(s):
    s = s.lower()
    words = re.findall(r"[a-z0-9]{2,}", s)
    han = re.findall(r"[一-鿿]+", s)
    for h in han:
        words += [h[i:i + 2] for i in range(len(h) - 1) if not (h[i] in STOP and h[i + 1] in STOP)]
    return words


def summarize_cues(cues, n_points=8):
    """抽取式摘要：挑出關鍵詞出現最多、又不重複的句子，依時間排列"""
    sents = _sentences(cues)
    if not sents:
        return [], []
    freq = {}
    for _, s in sents:
        for w in set(_tokens(s)):
            freq[w] = freq.get(w, 0) + 1
    total = len(sents)
    # 太常出現（每句都有）和只出現一次的詞都不算關鍵
    key = {w: c * math.log(1 + total / c) for w, c in freq.items() if 1 < c < max(3, total * 0.6)}
    scored = []
    for i, (t, s) in enumerate(sents):
        toks = _tokens(s)
        if len(s) < 8:
            continue
        sc = sum(key.get(w, 0) for w in set(toks)) / math.sqrt(len(toks) + 4)
        scored.append((sc, i))
    scored.sort(reverse=True)
    picked, used = [], []
    gap = max(1, total // max(n_points * 3, 1))
    for sc, i in scored:
        if len(picked) >= n_points:
            break
        toks = set(_tokens(sents[i][1]))
        if any(abs(i - j) < gap for j in picked):
            continue
        if any(len(toks & u) > 0.6 * max(len(toks), 1) for u in used):
            continue
        picked.append(i)
        used.append(toks)
    picked.sort()
    keywords = sorted(key, key=lambda w: -key[w])[:12]
    return [(sents[i][0], sents[i][1]) for i in picked], keywords


def make_chapters(cues, every=180, max_chars=4500):
    """依固定間隔（預設每 3 分鐘）分段，每段用重點句當標題；整份章節的總字數控制在 max_chars 以內。
    回傳 ["0:00 標題", "3:00 標題", ...]。沒講話的段落併到前一段。"""
    sents = _sentences(cues)
    if not sents:
        return []
    dur = max(cues[-1][1], sents[-1][0]) / 1000
    every = max(10, every)
    segs = []                       # (開始秒數, [句子])
    k = 0
    while k * every < dur:
        a, b = k * every * 1000, (k + 1) * every * 1000
        seg = [s for t, s in sents if a <= t < b]
        if seg or not segs:
            segs.append((k * every, seg))
        else:
            segs[-1][1].extend(seg)
        k += 1
    if len(segs) > 1 and dur - segs[-1][0] < 10:        # YouTube 章節每段至少 10 秒
        last = segs.pop()
        segs[-1][1].extend(last[1])

    def title_of(seg, width):
        if not seg:
            return "（無對白）"
        best, _ = summarize_cues([(i, i + 1, s) for i, s in enumerate(seg)], 2 if width >= 30 else 1)
        parts = [s for _, s in best] or seg[:1]
        t = "，".join(re.sub(r"[。！？!?.，,、\s]+$", "", x) for x in parts)
        return t if len(t) <= width else t[:max(1, width - 1)] + "…"

    stamps = [hms(t) for t, _ in segs]
    # 每行 = 時間 + 空格 + 標題 + 換行；剩下的字數平均分給每個標題（最多 40 字）
    fixed = sum(len(x) + 2 for x in stamps)
    width = min(40, (max_chars - fixed) // max(1, len(segs)))
    while True:
        lines = [f"{st} {title_of(seg, max(2, width))}" for st, (_, seg) in zip(stamps, segs)]
        if len("\n".join(lines)) <= max_chars or width <= 2:
            break
        width -= 1
    while len("\n".join(lines)) > max_chars and len(lines) > 3:   # 影片太長：兩段併一段
        merged = []
        for i in range(0, len(segs), 2):
            grp = segs[i:i + 2]
            merged.append((grp[0][0], sum((g[1] for g in grp), [])))
        segs = merged
        lines = [f"{hms(t)} {title_of(seg, width)}" for t, seg in segs]
    return lines


def write_summary(sub_path, n_points=8, chapters=True, every=180, max_chars=4500):
    import sub_translate as st
    cues = st.load_subs(sub_path)
    if not cues:
        raise OpError("字幕檔裡沒有讀到任何字幕。")
    pts, kws = summarize_cues(cues, n_points)
    dur = cues[-1][1] / 1000
    lines = [f"《{Path(sub_path).stem}》重點摘錄", f"長度 {hms(dur)}　共 {len(cues)} 句字幕", ""]
    if kws:
        lines += ["關鍵詞：" + "、".join(kws), ""]
    lines += ["重點："]
    lines += [f"{hms(t / 1000)}　{s}" for t, s in pts]
    if chapters and dur > every:
        ch = make_chapters(cues, every, max_chars)
        if len(ch) >= 3:            # YouTube 至少要 3 個章節才會顯示
            body = "\n".join(ch)
            lines += ["", f"章節（每 {every // 60:g} 分鐘一段，共 {len(ch)} 段、{len(body)} 字，"
                          f"可直接貼到 YouTube 影片說明）："] + ch
            Path(sub_path).with_suffix(".章節.txt").write_text(body + "\n", encoding="utf-8")
    out = Path(sub_path).with_suffix(".重點.txt")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out, pts


def op_summary(p):
    sub = need(p, "input", "字幕檔")
    n = max(3, min(30, num(p, "points", 8, int)))
    every = max(1, num(p, "every", 3, float)) * 60
    max_chars = max(300, num(p, "max_chars", 4500, int))
    out, pts = write_summary(sub, n, p.get("chapters", True) in ON, every, max_chars)
    ch = Path(sub).with_suffix(".章節.txt")
    if p.get("chapters", True) in ON and ch.is_file():
        print(f"章節：{ch}（{len(ch.read_text(encoding='utf-8').strip())} 字，打開後全選複製，貼到 YouTube 影片說明）", flush=True)
    print("提示：這是在你電腦上用關鍵詞挑出重要句子（不用 AI、不上傳），挑出來的是原句，不會改寫。", flush=True)
    print(f"\n共挑出 {len(pts)} 個重點：", flush=True)
    for t, s in pts:
        print(f"  {hms(t / 1000)}　{s}", flush=True)
    vt.announce_output(out)
    print(f"\n完成！輸出：{out}", flush=True)


# ───────────────────────── 註冊 ─────────────────────────
def specs():
    return {
        "denoise": dict(cat="聲音", name="去除雜音", run=op_denoise,
                        desc="降低錄音裡的背景雜音（冷氣、風扇、電流聲），也可以去掉 60Hz 嗡嗡聲、讓人聲更清楚、音量標準化。"
                             "影片的畫面不會重新壓縮。",
                        fields=[F("input", "影片或音訊", "video"),
                                F("level", "降噪強度", "choice", "中等（一般錄音）", list(NOISE_LEVELS)),
                                F("hum", "去掉 60Hz 電流嗡嗡聲", "check", False),
                                F("voice", "加強人聲清晰度", "check", True),
                                F("normalize", "音量標準化（大小聲平均）", "check", False),
                                F("highpass", "低頻截止（Hz）", "int", 80, lo=20, hi=300, step=10,
                                  hint="去掉比這更低的隆隆聲；男聲建議 80，女聲可 120"), OUT]),
        "vocal": dict(cat="聲音", name="人聲／伴奏分離", run=op_vocal,
                      desc="簡易版（不用 AI）：利用人聲通常錄在正中間的特性，做出伴奏（卡拉OK）或盡量只留人聲。"
                           "適合大部分流行歌；效果不如 AI 分離軟體。",
                      fields=[F("input", "歌曲或影片", "video"),
                              F("mode", "要做什麼", "choice", VOCAL_MODES[0], VOCAL_MODES),
                              F("format", "輸出格式", "choice", "MP3", ["MP3", "WAV", "M4A"]), OUT]),
        "chroma": dict(cat="剪輯與畫面", name="綠幕去背", run=op_chroma,
                       desc="把綠幕（或藍幕）拍的影片去背，換成圖片、另一段影片、純色，或輸出透明背景的 WebM。",
                       fields=[F("input", "綠幕影片", "video"),
                               F("key", "背景顏色", "choice", "綠幕", list(KEY_COLORS)),
                               F("custom_color", "自訂色碼", "text", "00B140", show=("key", ["自訂顏色"]),
                                 hint="6 碼色碼，例如 00B140"),
                               F("similarity", "相似度", "float", 0.15, lo=0.01, hi=0.6, step=0.01,
                                 hint="邊緣還有綠色→調高；人物被吃掉→調低"),
                               F("blend", "邊緣柔化", "float", 0.08, lo=0.0, hi=0.5, step=0.01),
                               F("background", "換成", "choice", BG_MODES[1], BG_MODES),
                               F("bg_image", "背景圖片", "image", show=("background", [BG_MODES[1]])),
                               F("bg_video", "背景影片", "video", show=("background", [BG_MODES[2]])),
                               F("bg_color", "背景顏色", "choice", "白色", list(COLORS), show=("background", [BG_MODES[3]])),
                               OUT]),
        "orient": dict(cat="剪輯與畫面", name="直式／橫式轉換", run=op_orient,
                       desc="手機直拍的影片轉成橫式（兩邊用模糊的畫面填滿，不是黑邊），或橫式轉成短影音的直式 9:16。",
                       fields=[F("input", "影片", "video"),
                               F("target", "轉成", "choice", list(ORIENTS)[0], list(ORIENTS)),
                               F("style", "空白的地方", "choice", BG_STYLES[0], BG_STYLES),
                               F("blur", "模糊程度", "int", 25, lo=5, hi=60, step=5, show=("style", [BG_STYLES[0]])),
                               OUT]),
        "cut_silence": dict(cat="剪輯與畫面", name="自動剪掉空白", run=op_cut_silence,
                            desc="自動找出沒講話的片段並剪掉，適合錄課程、直播、Vlog、會議。前後會保留一點緩衝，不會切到字。",
                            fields=[F("input", "影片或錄音", "video"),
                                    F("level", "判斷標準", "choice", "一般（安靜的房間錄音）", list(SILENCE_LEVELS)),
                                    F("min_silence", "超過幾秒沒聲音才剪", "float", 0.8, lo=0.3, hi=10, step=0.1),
                                    F("padding", "前後保留（秒）", "float", 0.15, lo=0, hi=1, step=0.05,
                                      hint="太小會切到字頭字尾"),
                                    F("report", "另存剪輯紀錄（保留了哪些片段）", "check", False), OUT]),
        "batch_brand": dict(cat="剪輯與畫面", name="批次加片頭片尾／浮水印", run=op_batch_brand,
                            desc="一次幫整個資料夾的影片加上同樣的片頭、片尾和浮水印（圖片或文字），"
                                 "解析度不同會自動調整。成品放在「加片頭片尾_成品」資料夾。",
                            fields=[F("folder", "影片資料夾", "outdir"),
                                    F("subfolders", "包含子資料夾", "check", False),
                                    F("intro", "片頭影片（可不選）", "video"),
                                    F("outro", "片尾影片（可不選）", "video"),
                                    F("wm_image", "浮水印圖片（可不選）", "image"),
                                    F("wm_size", "浮水印大小（畫面寬度 %）", "int", 15, lo=3, hi=60),
                                    F("wm_opacity", "浮水印不透明度（%）", "int", 80, lo=10, hi=100, step=5),
                                    F("wm_text", "浮水印文字（可留空）", "text", ""),
                                    F("position", "浮水印位置", "choice", "右下", POSITIONS),
                                    F("output", "輸出資料夾", "outdir", "", hint="留空＝影片資料夾裡的「加片頭片尾_成品」")]),
        "summary": dict(cat="字幕", name="字幕重點摘要", run=op_summary,
                        desc="從字幕挑出最重要的幾句（附時間），並把逐句字幕整理成每 3 分鐘一段的 YouTube 章節（總字數 4500 字以內，另存 .章節.txt）。"
                             "在你的電腦上處理，不用 AI、不上傳；挑的是原句，不會改寫。",
                        fields=[F("input", "字幕檔", "subtitle"),
                                F("points", "挑幾個重點", "int", 8, lo=3, hi=30),
                                F("chapters", "同時產生 YouTube 章節", "check", True),
                                F("every", "章節每幾分鐘一段", "float", 3, lo=1, hi=30, step=0.5,
                                  show=("chapters", [True])),
                                F("max_chars", "章節總字數上限", "int", 4500, lo=300, hi=4900, step=100,
                                  show=("chapters", [True]), hint="YouTube 說明最多 5000 字，留一點給其他內容")]),
    }
