#!/usr/bin/env python3
"""NAS 用的 whisper-cli 替身：用 pywhispercpp（whisper.cpp 的 Python 版）模擬 whisper-cli 的命令列，
讓 whisper_engine.py 不用改就能在沒有 whisper-cli 執行檔的 NAS 上辨識（Whisper、Breeze 模型）。
只實作引擎有用到的參數：-m -f -l -t -of -pp -osrt/-ovtt/-otxt/-olrc -bs -bo -tr --prompt --vad -vm -ml -sow
輸出格式和 whisper-cli 相同：每句印一行「[00:00:01.000 --> 00:00:03.000]  文字」，最後寫出字幕檔。"""
import sys


def ts(cs, sep="."):
    ms = int(cs) * 10
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def parse(argv):
    a = dict(m=None, f=None, l="auto", t=4, of=None, fmt=set(), bs=5, tr=False, prompt="", vad=False, vm=None, ml=0, sow=False)
    i = 0
    while i < len(argv):
        x = argv[i]
        nxt = argv[i + 1] if i + 1 < len(argv) else ""
        if x == "-m": a["m"] = nxt; i += 1
        elif x == "-f": a["f"] = nxt; i += 1
        elif x == "-l": a["l"] = nxt; i += 1
        elif x == "-t": a["t"] = int(nxt); i += 1
        elif x == "-of": a["of"] = nxt; i += 1
        elif x == "-bs": a["bs"] = int(nxt); i += 1
        elif x == "-bo": i += 1
        elif x == "-tr": a["tr"] = True
        elif x == "--prompt": a["prompt"] = nxt; i += 1
        elif x == "--vad": a["vad"] = True
        elif x == "-vm": a["vm"] = nxt; i += 1
        elif x == "-ml": a["ml"] = int(nxt); i += 1
        elif x == "-sow": a["sow"] = True
        elif x in ("-osrt", "-ovtt", "-otxt", "-olrc"): a["fmt"].add(x[2:])
        i += 1
    return a


def main():
    a = parse(sys.argv[1:])
    if not a["m"] or not a["f"] or not a["of"]:
        print("用法：whisper-cli -m 模型 -f 音檔 -of 輸出檔名 -osrt", file=sys.stderr)
        return 2
    from pywhispercpp.model import Model
    kw = dict(n_threads=a["t"], print_progress=False, print_realtime=False, print_timestamps=False,
              translate=a["tr"], language=a["l"] if a["l"] != "auto" else "")
    if a["prompt"]:
        kw["initial_prompt"] = a["prompt"]
    if a["ml"]:
        kw.update(max_len=a["ml"], split_on_word=a["sow"], token_timestamps=True)
    if a["vad"] and a["vm"]:
        kw.update(vad=True, vad_model_path=a["vm"])
    if a["bs"] > 1:
        model = Model(a["m"], params_sampling_strategy=1, redirect_whispercpp_logs_to=sys.stderr, **kw)
        model.params = getattr(model, "params", None)
        kw["beam_search"] = {"beam_size": a["bs"], "patience": -1.0}
    else:
        model = Model(a["m"], params_sampling_strategy=0, redirect_whispercpp_logs_to=sys.stderr, **kw)
    segs = []

    def on_seg(s):
        t = s.text.strip()
        if t:
            segs.append((s.t0, s.t1, t))
            print(f"[{ts(s.t0)} --> {ts(s.t1)}]  {t}", flush=True)

    if a["l"] == "auto":
        try:
            (lang, _), _ = model.auto_detect_lang(a["f"])
            print(f"auto-detected language: {lang} (p = 1.0)", flush=True)
        except Exception:
            pass
    model.transcribe(a["f"], new_segment_callback=on_seg, **({"beam_search": kw["beam_search"]} if "beam_search" in kw else {}))
    base = a["of"]
    for f in (a["fmt"] or {"srt"}):
        with open(f"{base}.{f}", "w", encoding="utf-8") as fh:
            for i, (t0, t1, t) in enumerate(segs, 1):
                if f == "srt":
                    fh.write(f"{i}\n{ts(t0, ',')} --> {ts(t1, ',')}\n{t}\n\n")
                elif f == "vtt":
                    if i == 1:
                        fh.write("WEBVTT\n\n")
                    fh.write(f"{ts(t0)} --> {ts(t1)}\n{t}\n\n")
                elif f == "lrc":
                    m, s = divmod(int(t0) / 100, 60)
                    fh.write(f"[{int(m):02d}:{s:05.2f}]{t}\n")
                else:
                    fh.write(t + "\n")
    print("progress = 100%", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
