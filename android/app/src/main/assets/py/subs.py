"""手機版字幕功能：語音轉字幕、燒進畫面、翻譯、重點摘要與章節。
由 tools.py 呼叫，E 是 engine 模組。翻譯和簡轉繁沿用電腦版的 sub_translate、zh_convert。"""
import hashlib
import math
import os
import re
import shutil
import subprocess
import tarfile
import time
import urllib.request
from pathlib import Path

import sub_translate as st
import zh_convert


def stem_of(E, original):
    return E.sc._safe(Path(original).stem)[:60].rstrip(" ._") or "subtitle"


def load_cues(path):
    cues = st.load_subs(path)
    if not cues:
        raise RuntimeError("字幕檔裡沒有讀到任何字幕（支援 .srt／.vtt）。")
    return cues


def write_srt(path, cues):
    path.write_text(st.to_srt(cues), encoding="utf-8")


# ───────────── 翻譯字幕（使用 Google 翻譯，字幕文字會傳到 Google） ─────────────
def translate(E, sub, out_dir, name, opts):
    cues = load_cues(sub)
    target = opts.get("lang") or "zh-TW"
    layout = st.LAYOUTS[{"only": 0, "top": 1, "bottom": 2}.get(opts.get("layout"), 0)]
    E.status("翻譯中…")

    def progress(done, total):
        E.emit("progress", pct=done / max(1, total), speed=f"{done}/{total} 句")

    res = st.translate_cues(cues, target, "auto", layout, progress, E.cancelled) if not E.cancelled() else []
    if E.cancelled():
        raise KeyboardInterrupt
    out = E.sc.unique_path(out_dir / f"{name}.{st.lang_suffix(target)}.srt")
    write_srt(out, res)
    return [out]


# ───────────── 重點摘要與章節（在手機上用關鍵詞挑句子，不用 AI、不上傳） ─────────────
STOP = set("的了是在我你他她它們這那有和也就都而及與或但又很還要會把被讓給對從到去來嗎呢吧啊喔哦嗯欸耶呀啦哈"
           "一個上下不沒人大中小多少好說看想做用可以什麼怎麼因為所以然後如果就是其實真的這樣那樣現在今天大家")


def hms(sec):
    sec = int(sec)
    h, m, s = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def sentences(cues):
    out, buf, t0 = [], "", None
    for a, _, txt in cues:
        txt = re.sub(r"\s+", " ", txt.replace("\n", " ")).strip()
        if not txt:
            continue
        if t0 is None:
            t0 = a
        buf += ("" if not buf or re.match(r"[一-鿿]", txt[:1]) else " ") + txt
        if re.search(r"[。！？!?.]$", txt) or len(buf) >= 12:
            out.append((t0, buf))
            buf, t0 = "", None
    if buf:
        out.append((t0, buf))
    return out


def tokens(s):
    s = s.lower()
    words = re.findall(r"[a-z0-9]{2,}", s)
    for h in re.findall(r"[一-鿿]+", s):
        words += [h[i:i + 2] for i in range(len(h) - 1) if not (h[i] in STOP and h[i + 1] in STOP)]
    return words


def summarize(cues, n_points=8):
    sents = sentences(cues)
    if not sents:
        return [], []
    freq = {}
    for _, s in sents:
        for w in set(tokens(s)):
            freq[w] = freq.get(w, 0) + 1
    total = len(sents)
    key = {w: c * math.log(1 + total / c) for w, c in freq.items() if 1 < c < max(3, total * 0.6)}
    scored = []
    for i, (_, s) in enumerate(sents):
        toks = tokens(s)
        if len(s) >= 8:
            scored.append((sum(key.get(w, 0) for w in set(toks)) / math.sqrt(len(toks) + 4), i))
    scored.sort(reverse=True)
    picked, used = [], []
    gap = max(1, total // max(n_points * 3, 1))
    for _, i in scored:
        if len(picked) >= n_points:
            break
        toks = set(tokens(sents[i][1]))
        if any(abs(i - j) < gap for j in picked) or any(len(toks & u) > 0.6 * max(len(toks), 1) for u in used):
            continue
        picked.append(i)
        used.append(toks)
    picked.sort()
    return [sents[i] for i in picked], sorted(key, key=lambda w: -key[w])[:12]


def chapters(cues, every=180, max_chars=4500):
    sents = sentences(cues)
    if not sents:
        return []
    dur = max(cues[-1][1], sents[-1][0]) / 1000
    segs, k = [], 0
    while k * every < dur:
        a, b = k * every * 1000, (k + 1) * every * 1000
        seg = [s for t, s in sents if a <= t < b]
        if seg or not segs:
            segs.append((k * every, seg))
        k += 1
    if len(segs) > 1 and dur - segs[-1][0] < 10:        # YouTube 章節每段至少 10 秒
        last = segs.pop()
        segs[-1][1].extend(last[1])

    def title_of(seg, width):
        if not seg:
            return "（無對白）"
        best, _ = summarize([(i, i + 1, s) for i, s in enumerate(seg)], 2 if width >= 30 else 1)
        parts = [s for _, s in best] or seg[:1]
        t = "，".join(re.sub(r"[。！？!?.，,、\s]+$", "", x) for x in parts)
        return t if len(t) <= width else t[:max(1, width - 1)] + "…"

    stamps = [hms(t) for t, _ in segs]
    width = min(40, (max_chars - sum(len(x) + 2 for x in stamps)) // max(1, len(segs)))
    while True:
        lines = [f"{s} {title_of(seg, max(2, width))}" for s, (_, seg) in zip(stamps, segs)]
        if len("\n".join(lines)) <= max_chars or width <= 2:
            return lines
        width -= 1


def summary(E, sub, out_dir, name, opts):
    cues = load_cues(sub)
    every = max(1, int(float(opts.get("every") or 3))) * 60
    E.status("整理重點中…")
    points, keywords = summarize(cues, 8)
    dur = cues[-1][1] / 1000
    lines = [f"《{name}》重點摘錄", f"長度 {hms(dur)}　共 {len(cues)} 句字幕", ""]
    if keywords:
        lines += ["關鍵詞：" + "、".join(keywords), ""]
    lines += ["重點："] + [f"{hms(t / 1000)}　{s}" for t, s in points]
    outs = []
    ch = chapters(cues, every) if dur > every else []
    if len(ch) >= 3:                                    # YouTube 至少要 3 個章節才會顯示
        body = "\n".join(ch)
        lines += ["", f"章節（每 {every // 60} 分鐘一段，可直接貼到 YouTube 影片說明）："] + ch
        c = E.sc.unique_path(out_dir / f"{name}.章節.txt")
        c.write_text(body + "\n", encoding="utf-8")
        outs.append(c)
    out = E.sc.unique_path(out_dir / f"{name}.重點.txt")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    E.log("\n".join(lines[:20]))
    return [out] + outs


# ───────────── 字幕燒進畫面 ─────────────
FONTS = ["/system/fonts/NotoSansCJK-Regular.ttc", "/system/fonts/NotoSerifCJK-Regular.ttc",
         "/system/fonts/MiSansVF.ttf", "/system/fonts/DroidSansFallbackFull.ttf",
         "/system/fonts/DroidSansFallback.ttf"]


def find_font():
    for f in [os.environ.get("VT_FONT", "")] + FONTS:
        if f and Path(f).is_file():
            return f
    for f in sorted(Path("/system/fonts").glob("*CJK*")) if Path("/system/fonts").is_dir() else []:
        return str(f)
    raise RuntimeError("找不到手機裡的中文字型。")


def quote(s):
    return "'" + s.replace("'", "'\\''") + "'"


def filter_path(p):
    return "'" + str(p).replace("\\", "/").replace(":", "\\:") + "'"


def wrap(text, limit):
    """一行太長就折行（中文算 1、英數算 0.55），最多三行"""
    out = []
    for line in text.split("\n"):
        cur, width = "", 0.0
        for ch in line.strip():
            w = 1.0 if ord(ch) > 0x2E80 else 0.55
            if cur and width + w > limit:
                cut = cur.rfind(" ") if ord(ch) < 0x2E80 else -1
                if cut > len(cur) // 2:
                    out.append(cur[:cut])
                    cur = cur[cut + 1:]
                else:
                    out.append(cur)
                    cur = ""
                width = sum(1.0 if ord(c) > 0x2E80 else 0.55 for c in cur)
            cur += ch
            width += w
        if cur.strip():
            out.append(cur.strip())
    if len(out) > 3:
        out = out[:2] + [" ".join(out[2:])]
    return out


def burn(E, tools, video, sub, out_dir, name, opts):
    i = tools.info(E, video)
    if not i["v"]:
        raise RuntimeError("這個檔案沒有畫面。")
    cues = load_cues(sub)
    W, H = i["w"], i["h"]
    size = max(int(min(W, H) / {"small": 22, "mid": 17, "large": 13}.get(opts.get("size"), 17)), 14)
    color = "yellow" if opts.get("color") == "yellow" else "white"
    box = opts.get("style") != "outline"
    top = opts.get("pos") == "top"
    margin, line_h, slots = int(H * 0.05), int(size * 1.45), 3
    limit = W * 0.9 / size
    cmds = []
    for a, b, text in cues:
        lines = wrap(text, limit)
        enter, leave = [], []
        for slot in range(slots):                       # slot 0 是最靠邊的那一行
            idx = slot if top else len(lines) - 1 - slot
            t = lines[idx] if 0 <= idx < len(lines) else " "
            alpha = 1 if 0 <= idx < len(lines) else 0
            enter.append(f"drawtext@l{slot} reinit {quote('text=' + quote(t) + f':alpha={alpha}')}")
            leave.append(f"drawtext@l{slot} reinit {quote('text=' + quote(' ') + ':alpha=0')}")
        cmds.append(f"{a / 1000:.3f}-{b / 1000:.3f} " + ", ".join(["[enter] " + e for e in enter]
                    + ["[leave] " + x for x in leave]) + ";")
    cmd_file = out_dir / "subs_cmd.txt"
    cmd_file.write_text("\n".join(cmds) + "\n", encoding="utf-8")
    font = filter_path(find_font())
    chain = [f"sendcmd=f={filter_path(cmd_file)}"]
    for slot in range(slots):
        y = f"{margin + slot * line_h}" if top else f"h-{margin}-{(slot + 1) * line_h}+({line_h}-th)/2"
        deco = (f":box=1:boxcolor=black@0.55:boxborderw={max(size // 5, 3)}" if box
                else f":borderw={max(size // 12, 2)}:bordercolor=black")
        chain.append(f"drawtext@l{slot}=fontfile={font}:text=' ':expansion=none:alpha=0:"
                     f"fontsize={size}:fontcolor={color}{deco}:x=(w-tw)/2:y={y}")
    out = E.sc.unique_path(out_dir / f"{name}_字幕.mp4")
    try:
        tools.encode(E, ["-i", str(video)], ["-map", "0:v:0", "-map", "0:a:0?", "-vf", ",".join(chain)], out,
                     i["dur"], f"燒進 {len(cues)} 句字幕…", "8M" if min(W, H) > 720 else "5M", "22")
    finally:
        cmd_file.unlink(missing_ok=True)
    return [out]


# ───────────── 語音轉字幕（sherpa-onnx ＋ SenseVoice，在手機上辨識，聲音不上傳） ─────────────
MODEL_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
MODEL_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{MODEL_NAME}.tar.bz2"
MODEL_SHA256 = "7d1efa2138a65b0b488df37f8b89e3d91a60676e416f515b952358d83dfd347e"
MODEL_FILES = ("model.int8.onnx", "tokens.txt")
CHUNK = 600                     # 每 10 分鐘一段，長影片不會吃掉大量記憶體
LINE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*--\s*(\d+(?:\.\d+)?)\s*:\s?(.*)$")
HALLUCINATION = re.compile(r"明[鏡镜][與与][點点]{2}|Amara\.org|[請请]不吝[點点][贊讚赞]|字幕由.{0,12}提供")


def ensure_model(E):
    root = Path(os.environ.get("VT_MODELS") or Path(os.environ.get("VT_HOME", ".")) / "models")
    d = root / "sense-voice"
    if all((d / f).is_file() for f in MODEL_FILES):
        return d
    root.mkdir(parents=True, exist_ok=True)
    pack = root / "model.tar.bz2"
    E.status("下載語音模型（約 163 MB，只需一次）…")
    digest, got, t0, last = hashlib.sha256(), 0, time.time(), 0
    try:
        with urllib.request.urlopen(urllib.request.Request(MODEL_URL, headers={"User-Agent": "VideoTool"}),
                                    timeout=60) as r, open(pack, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            while True:
                if E.cancelled():
                    raise KeyboardInterrupt
                block = r.read(1 << 18)
                if not block:
                    break
                f.write(block)
                digest.update(block)
                got += len(block)
                if time.time() - last > 0.5:
                    last = time.time()
                    E.emit("progress", pct=got / total if total else 0,
                           speed=E.rate(got, total, got / max(0.1, time.time() - t0)))
        if digest.hexdigest() != MODEL_SHA256:
            raise RuntimeError("下載的語音模型內容不對（可能下載不完整），請再試一次。")
        E.status("解開語音模型…")
        tmp = root / "unpack"
        tmp.mkdir(exist_ok=True)
        with tarfile.open(pack, "r:bz2") as tar:
            for m in tar:
                base = Path(m.name).name
                if m.isfile() and base in MODEL_FILES:
                    with tar.extractfile(m) as src, open(tmp / base, "wb") as dst:
                        shutil.copyfileobj(src, dst, 1 << 20)
        if not all((tmp / f).is_file() for f in MODEL_FILES):
            raise RuntimeError("語音模型壓縮檔裡缺少檔案。")
        shutil.rmtree(d, ignore_errors=True)
        tmp.rename(d)
    finally:
        pack.unlink(missing_ok=True)
        shutil.rmtree(root / "unpack", ignore_errors=True)
    return d


def recognizer_command(model_dir, language, wav):
    vad = Path(os.environ.get("VT_VAD") or Path(__file__).resolve().parent / "silero_vad.onnx")
    threads = max(2, min(4, (os.cpu_count() or 4) // 2))
    return [os.environ.get("SHERPA", "sherpa-onnx-vad-with-offline-asr"),
            f"--silero-vad-model={vad}", "--silero-vad-threshold=0.45", "--silero-vad-min-silence-duration=0.35",
            "--silero-vad-min-speech-duration=0.2", "--silero-vad-max-speech-duration=12",
            f"--num-threads={threads}", "--print-args=false", f"--tokens={model_dir / 'tokens.txt'}",
            f"--sense-voice-model={model_dir / 'model.int8.onnx'}",
            f"--sense-voice-language={language if language in ('zh', 'en', 'ja', 'ko', 'yue') else 'auto'}",
            "--sense-voice-use-itn=true", str(wav)]


def recognize(E, model_dir, language, wav, offset, on_time):
    """辨識一段 WAV，回傳 [(開始秒, 結束秒, 文字)]"""
    env = dict(os.environ)
    exe_dir = str(Path(os.environ.get("SHERPA", ".")).parent)
    env["LD_LIBRARY_PATH"] = exe_dir + os.pathsep + env.get("LD_LIBRARY_PATH", "")
    errfile = Path(str(wav) + ".err")
    got = []
    with open(errfile, "w", encoding="utf-8") as err:
        p = subprocess.Popen(recognizer_command(model_dir, language, wav), stdout=subprocess.PIPE, stderr=err,
                             stdin=subprocess.DEVNULL, env=env)
        # 結果可能印在標準輸出或錯誤訊息裡，兩邊都看
        for raw in p.stdout:
            if E.cancelled():
                p.kill()
                break
            m = LINE.match(raw.decode("utf-8", "replace").strip())
            if m and m.group(3).strip():
                got.append((offset + float(m.group(1)), offset + float(m.group(2)), m.group(3).strip()))
                on_time(got[-1])
        rc = p.wait()
    messages = errfile.read_text("utf-8", "replace")
    errfile.unlink(missing_ok=True)
    if E.cancelled():
        raise KeyboardInterrupt
    if rc != 0:
        raise RuntimeError(f"語音辨識失敗（代碼 {rc}）：{messages.strip()[-300:]}")
    if not got:
        for line in messages.splitlines():
            m = LINE.match(line.strip())
            if m and m.group(3).strip():
                got.append((offset + float(m.group(1)), offset + float(m.group(2)), m.group(3).strip()))
    return got


def split_long(cues, limit):
    """太長的句子在標點處切開，時間依字數比例分配"""
    out = []
    for a, b, text in cues:
        cjk = bool(re.search(r"[぀-鿿가-힯]", text))
        cap = limit if cjk else limit * 2
        if len(text) <= cap:
            out.append((a, b, text))
            continue
        parts = [x for x in re.split(r"(?<=[，。？！、；,.?!;])" if cjk else r"(?<=[,.?!;])\s+|\s+", text) if x]
        chunks, cur = [], ""
        for x in parts:
            joined = cur + x if cjk else f"{cur} {x}".strip()
            if cur and len(joined) > cap:
                chunks.append(cur)
                cur = x
            else:
                cur = joined
        if cur:
            chunks.append(cur)
        chunks = [c[i:i + cap] for c in chunks for i in range(0, len(c), cap)]
        total, t = sum(len(c) for c in chunks) or 1, a
        for c in chunks:
            end = t + (b - a) * len(c) / total
            out.append((t, end, c.strip()))
            t = end
    return out


def finish_cues(raw, traditional=True):
    """辨識結果 → 字幕：移除假署名、簡轉繁、切長句、拿掉句尾的逗號句號。回傳 [[開始毫秒, 結束毫秒, 文字]]"""
    cues = list(raw)
    if traditional:
        cues = [(a, b, zh_convert.s2twp(t) if re.search(r"[一-鿿]", t) and not re.search(r"[぀-ヿ]", t)
                 else t) for a, b, t in cues]
    cues = [(a, b, t) for a, b, t in cues if not HALLUCINATION.search(t)]     # 辨識出來常是簡體，轉完再比對
    out = []
    for a, b, t in split_long(cues, 18):
        t = re.sub(r"[，、。；：,.]+$", "", t.strip())
        if t:
            out.append([a * 1000, b * 1000, t])
    return out


def transcribe(E, tools, src, out_dir, name, opts):
    i = tools.info(E, src)
    if not i["a"]:
        raise RuntimeError("這個檔案沒有聲音，無法轉字幕。")
    model = ensure_model(E)
    language = opts.get("speech") or "auto"
    dur = i["dur"] or 1
    count = max(1, math.ceil(dur / CHUNK - 0.01))
    found, t0 = [], time.time()
    for k in range(count):
        if E.cancelled():
            raise KeyboardInterrupt
        wav = out_dir / f"part{k}.wav"
        tools.ffmpeg(E, ["-ss", str(k * CHUNK), "-t", str(CHUNK), "-i", str(src), "-vn", "-ac", "1", "-ar", "16000",
                         "-c:a", "pcm_s16le"], wav, min(CHUNK, dur), "讀取聲音…")
        E.status(f"辨識中（{k + 1}/{count} 段）…")

        def on_time(cue):
            pct = min(1.0, cue[1] / dur)
            spent = time.time() - t0
            left = ""
            if pct > 0.02:
                m, s = divmod(int(spent * (1 - pct) / pct), 60)
                left = f"剩 {m:02d}:{s:02d}"
            E.emit("progress", pct=pct, speed=left)
            E.log(cue[2])

        try:
            found += recognize(E, model, language, wav, k * CHUNK, on_time)
        finally:
            wav.unlink(missing_ok=True)
    cues = finish_cues(found, opts.get("traditional", True))
    if not cues:
        raise RuntimeError("沒有辨識到任何說話的聲音。")
    out = E.sc.unique_path(out_dir / f"{name}.srt")
    write_srt(out, cues)
    E.log(f"✔ 共 {len(cues)} 句字幕")
    return [out]
