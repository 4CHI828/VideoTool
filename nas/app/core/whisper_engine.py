"""
奇奇828 影片工具 — 語音轉字幕引擎 (whisper_engine.py)

使用 whisper.cpp 的 whisper-cli（放在程式旁的 whisper 資料夾），完全在自己的電腦上辨識，
不會把聲音上傳到網路。模型第一次使用時自動從 Hugging Face 下載並驗證 SHA-1。
"""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import sys
import threading
import time
import urllib.request
from pathlib import Path

import video_tool as vt

# 模型清單：engine = whisper（whisper.cpp）或 sherpa（sherpa-onnx：SenseVoice、Qwen3-ASR）
HF = "https://huggingface.co/{repo}/resolve/main/{f}"
HFM = "https://hf-mirror.com/{repo}/resolve/main/{f}"
GH_SHERPA = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{f}"


def _w(fname, sha1, mb, repo="ggerganov/whisper.cpp"):
    return dict(engine="whisper", file=fname, sha1=sha1, mb=mb,
                urls=[HF.format(repo=repo, f=fname), HFM.format(repo=repo, f=fname)])


def _s(kind, folder, mb, files):
    return dict(engine="sherpa", kind=kind, file=folder, mb=mb, files=files,
                urls=[GH_SHERPA.format(f=folder + ".tar.bz2")])


MODELS = {
    "★ SenseVoice（中文快又準，大陸口音／粵語，約 230 MB）":
        _s("sense_voice", "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17", 230,
           ["model.int8.onnx", "tokens.txt"]),
    "★ Breeze ASR 25（台灣口音、中英夾雜，1.1 GB）":
        _w("ggml-breeze-asr-25-q5_k.bin", None, 1100, repo="shdennlin/breeze-asr-25-ggml"),
    "★ Qwen3-ASR（最準、支援方言，約 1 GB，較慢）":
        _s("qwen3", "sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25", 1000,
           ["conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx", "tokenizer"]),
    "Whisper 標準（large-v3-turbo-q5，547 MB，多國語言）":
        _w("ggml-large-v3-turbo-q5_0.bin", "e050f7970618a659205450ad97eb95a18d69c9ee", 547),
    "Whisper 高準確（large-v3-turbo，1.5 GB）":
        _w("ggml-large-v3-turbo.bin", "4af2b29d7ec73d781377bfd1758ca957a807e941", 1550),
    "Whisper 中（medium，1.5 GB，較慢）":
        _w("ggml-medium.bin", "fd9727b6e1217c2f614f9b698455c4ffd82463b4", 1500),
    "Whisper 小（small，466 MB）": _w("ggml-small.bin", "55356645c2b361a969dfd0ef2c5a50d530afd8d5", 466),
    "Whisper 快速（base，142 MB，準確度較低）":
        _w("ggml-base.bin", "465707469ff3a37a2b9b8d8f89f2f99de7299dac", 142),
    "Whisper 最快（tiny，75 MB，只適合測試）":
        _w("ggml-tiny.bin", "bd577a113a864445d4c299885e0cb97d4ba92b5f", 75),
}
# 舊版設定檔裡的名稱 → 新名稱
OLD_NAMES = {"標準（large-v3-turbo-q5，547 MB，建議）": "Whisper 標準（large-v3-turbo-q5，547 MB，多國語言）",
             "高準確（large-v3-turbo，1.5 GB）": "Whisper 高準確（large-v3-turbo，1.5 GB）",
             "中（medium，1.5 GB，較慢）": "Whisper 中（medium，1.5 GB，較慢）",
             "小（small，466 MB）": "Whisper 小（small，466 MB）",
             "快速（base，142 MB，準確度較低）": "Whisper 快速（base，142 MB，準確度較低）",
             "最快（tiny，75 MB，只適合測試）": "Whisper 最快（tiny，75 MB，只適合測試）"}
CUSTOM_MODEL = "自訂 Whisper 模型檔（.bin）"
VAD_FILE = "ggml-silero-v6.2.0.bin"
VAD_MIRRORS = [HF.format(repo="ggml-org/whisper-vad", f="{f}"), HFM.format(repo="ggml-org/whisper-vad", f="{f}")]


def spec(choice):
    choice = OLD_NAMES.get(choice, choice)
    return MODELS.get(choice) or next(iter(MODELS.values()))


class WhisperError(Exception):
    pass


def whisper_dir():
    return vt._app_dir() / "whisper"


def _lowprio():
    """NAS：辨識很吃 CPU，降低優先權，不要拖慢上傳、錄影和網頁操作"""
    if os.name == "nt" or os.environ.get("VT_PLATFORM") != "nas":
        return None
    return lambda: os.nice(10)


def find_cli(gpu=False):
    exe = "whisper-cli" + (".exe" if os.name == "nt" else "")
    if gpu:
        d = gpu_dir()
        if d and (d / exe).is_file():
            return d / exe
    env = os.environ.get("VIDEOTOOL_WHISPER")
    if os.environ.get("VT_PLATFORM") == "nas" and not env:
        return _nas_whisper(exe)         # NAS：沒有 whisper-cli 執行檔，用 Python 版（pywhispercpp）的替身
    for c in ([Path(env)] if env else []) + [whisper_dir() / exe, vt._app_dir() / exe]:
        if c.is_file():
            return c
    w = shutil.which("whisper-cli")
    if w:
        return Path(w)
    raise WhisperError(f"找不到語音辨識程式 {exe}。\n請確認程式資料夾裡有 whisper 資料夾（解壓縮時要整個資料夾一起解出來）。")


def find_sherpa():
    exe = "sherpa-onnx-vad-with-offline-asr" + (".exe" if os.name == "nt" else "")
    env = os.environ.get("VIDEOTOOL_SHERPA")
    if os.environ.get("VT_PLATFORM") == "nas" and not env:
        return _nas_sherpa(exe)          # NAS：一律用 Python 版（會先確認套件已安裝、更新啟動檔）
    for c in ([Path(env)] if env else []) + [vt._app_dir() / "sherpa" / exe]:
        if c.is_file():
            return c
    if os.environ.get("VT_PLATFORM") == "nas" or _has_py_sherpa():
        return _nas_sherpa(exe)
    raise WhisperError(f"找不到 {exe}。\n請確認程式資料夾裡有 sherpa 資料夾（解壓縮時要整個資料夾一起解出來）。")


def _has_py_sherpa():
    import importlib.util
    return importlib.util.find_spec("sherpa_onnx") is not None


def _ensure_py_sherpa():
    """確認 sherpa-onnx、numpy 可以用；映像檔裡沒有（只按了網頁的「立即更新」、沒重建映像檔）
    就自動安裝到 /config/pylib，之後更新程式或重建映像檔都不會不見。回傳要加進 PYTHONPATH 的資料夾。"""
    lib = Path(os.environ.get("VT_CONFIG", "/config")) / "pylib"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(lib) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    test = [sys.executable, "-c", "import numpy, sherpa_onnx"]
    if subprocess.run(test, env=env, capture_output=True).returncode == 0:
        return lib
    print("第一次使用語音辨識：正在安裝辨識套件（sherpa-onnx、numpy，約 50 MB，只需要一次）…", flush=True)
    lib.mkdir(parents=True, exist_ok=True)
    if subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode != 0:
        subprocess.run([sys.executable, "-m", "ensurepip", "--upgrade"], capture_output=True)
    r = subprocess.run([sys.executable, "-m", "pip", "install", "--no-cache-dir", "--upgrade", "--target", str(lib),
                        "sherpa-onnx", "numpy"], capture_output=True, text=True)
    if r.returncode != 0 or subprocess.run(test, env=env, capture_output=True).returncode != 0:
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
        raise WhisperError("安裝語音辨識套件失敗，請確認 NAS 可以連上網路。\n" + "\n".join(tail))
    print("辨識套件安裝完成。", flush=True)
    return lib


def _nas_whisper(exe):
    """NAS：用 whisper_shim.py（pywhispercpp）假裝成 whisper-cli，Whisper、Breeze 模型就能在 NAS 上辨識。"""
    import stat
    d = Path(os.environ.get("VT_CONFIG", "/config")) / "whisper"
    d.mkdir(parents=True, exist_ok=True)
    lib = Path(os.environ.get("VT_CONFIG", "/config")) / "pylib"
    env = dict(os.environ)
    env["PYTHONPATH"] = str(lib) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    test = [sys.executable, "-c", "import numpy, pywhispercpp"]
    if subprocess.run(test, env=env, capture_output=True).returncode != 0:
        print("第一次使用 Whisper／Breeze：正在安裝辨識套件（pywhispercpp，約 5 MB，只需要一次）…", flush=True)
        lib.mkdir(parents=True, exist_ok=True)
        if subprocess.run([sys.executable, "-m", "pip", "--version"], capture_output=True).returncode != 0:
            subprocess.run([sys.executable, "-m", "ensurepip", "--upgrade"], capture_output=True)
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--no-cache-dir", "--upgrade", "--target", str(lib),
                            "pywhispercpp", "numpy"], capture_output=True, text=True)
        if r.returncode != 0 or subprocess.run(test, env=env, capture_output=True).returncode != 0:
            tail = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
            raise WhisperError("安裝 Whisper 辨識套件失敗，請確認 NAS 可以連上網路。\n" + "\n".join(tail))
        print("辨識套件安裝完成。", flush=True)
    wrap = d / exe
    body = (f'#!/bin/sh\nexport PYTHONPATH="{lib}${{PYTHONPATH:+:$PYTHONPATH}}"\n'
            f'exec "{sys.executable}" "{Path(__file__).parent / "whisper_shim.py"}" "$@"\n')
    if not wrap.is_file() or wrap.read_text("utf-8") != body:
        wrap.write_text(body, "utf-8")
        wrap.chmod(wrap.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return wrap


def _nas_sherpa(exe):
    """NAS：沒有命令列程式，改用 sherpa_shim.py（Python 版 sherpa-onnx）。包一個同名的啟動檔。"""
    import shutil, stat
    d = Path(os.environ.get("VT_CONFIG", "/config")) / "sherpa"
    d.mkdir(parents=True, exist_ok=True)
    wrap = d / exe
    lib = _ensure_py_sherpa()
    body = (f'#!/bin/sh\nexport PYTHONPATH="{lib}${{PYTHONPATH:+:$PYTHONPATH}}"\n'
            f'exec "{sys.executable}" "{Path(__file__).parent / "sherpa_shim.py"}" "$@"\n')
    if not wrap.is_file() or wrap.read_text("utf-8") != body:
        wrap.write_text(body, "utf-8")
        wrap.chmod(wrap.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    vad = d / "silero_vad.onnx"
    if not vad.is_file():                       # sherpa 用的 Silero VAD（和 whisper 的 VAD 檔不同）
        import urllib.request
        url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx"
        tmp = vad.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(tmp, vad)
    return wrap


def sherpa_vad():
    p = find_sherpa().parent / "silero_vad.onnx"
    if not p.is_file():
        raise WhisperError("找不到 sherpa\\silero_vad.onnx。")
    return p


def model_dirs():
    """可以放模型的資料夾：程式旁 whisper/models（優先），其次 %APPDATA%/VideoTool/models"""
    dirs = [whisper_dir() / "models"]
    if os.environ.get("VT_CONFIG"):                      # NAS：模型放在 /config，重建映像檔也不會遺失
        dirs.insert(0, Path(os.environ["VT_CONFIG"]) / "models")
    if os.name == "nt":
        dirs.append(Path(os.environ.get("APPDATA", Path.home())) / "VideoTool" / "models")
    else:
        dirs.append(Path.home() / ".config" / "VideoTool" / "models")
    return dirs


def writable_model_dir():
    for d in model_dirs():
        try:
            d.mkdir(parents=True, exist_ok=True)
            t = d / ".write_test"
            t.write_text("x")
            t.unlink()
            return d
        except OSError:
            continue
    raise WhisperError("找不到可以存放模型的資料夾（沒有寫入權限）。")


def find_local(fname):
    for d in model_dirs():
        if (d / fname).is_file():
            return d / fname
    return None


def sha1_of(path, prog_cb=None):
    h = hashlib.sha1()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(4 << 20)
            if not b:
                break
            h.update(b)
            done += len(b)
            if prog_cb:
                prog_cb(done, total)
    return h.hexdigest()


def _stop_requested():
    sf = os.environ.get("VIDEOTOOL_STOPFILE")
    return bool(sf and os.path.exists(sf))


def _why(e):
    """把下載錯誤翻成看得懂的原因"""
    import urllib.error, socket
    if isinstance(e, urllib.error.HTTPError):
        return {403: "被拒絕（403）", 404: "網址不存在（404）", 429: "太多人下載，被限速（429）"}.get(e.code, f"伺服器回應 {e.code}")
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "連線逾時（網路太慢或中斷）"
    if isinstance(e, urllib.error.URLError):
        return f"連不上伺服器（{e.reason}）"
    return str(e) or e.__class__.__name__


def download(fname, mirrors, sha1=None, approx_mb=0, check=None):
    """下載模型（有進度、可停止、可續傳、失敗自動重試、驗證 SHA-1），回傳檔案路徑"""
    dest_dir = writable_model_dir()
    dest = dest_dir / fname
    part = dest.with_suffix(dest.suffix + ".part")
    machine = os.environ.get("VIDEOTOOL_PROGRESS") == "machine"
    need = int((approx_mb or 1) * 1.3 * 1024 * 1024)
    try:
        free = shutil.disk_usage(dest_dir).free
        have = part.stat().st_size if part.exists() else 0
        if free + have < need:
            raise WhisperError(f"硬碟空間不夠：需要約 {vt.human_size(need)}，目前只剩 {vt.human_size(free)}。")
    except OSError:
        pass
    last_err = None
    for tmpl in mirrors:
        url = tmpl.format(f=fname)
        host = url.split("/")[2]
        for attempt in range(1, 4):                     # 每個來源最多試 3 次，續傳不會從頭來
            got0 = part.stat().st_size if part.exists() else 0
            print((f"下載模型 {fname}（約 {approx_mb} MB，只需要下載一次）" if approx_mb else f"下載 {fname}")
                  + f"… 來源：{host}" + (f"（第 {attempt} 次）" if attempt > 1 else "")
                  + (f"，從 {vt.human_size(got0)} 繼續" if got0 else ""), flush=True)
            try:
                hdr = {"User-Agent": "VideoTool-qq828"}
                if got0:
                    hdr["Range"] = f"bytes={got0}-"
                req = urllib.request.Request(url, headers=hdr)
                with urllib.request.urlopen(req, timeout=45) as r:
                    resumed = got0 > 0 and r.status == 206
                    if got0 and not resumed:            # 伺服器不支援續傳：從頭下載
                        got0 = 0
                    clen = int(r.headers.get("Content-Length") or 0)
                    total = (clen + got0) if clen else approx_mb * 1024 * 1024
                    got = got0
                    t0 = time.time()
                    last = 0
                    samples = [(t0, got)]
                    with open(part, "ab" if resumed else "wb") as f:
                        while True:
                            if _stop_requested():
                                raise WhisperError("已停止下載。（下載到一半的檔案會保留，下次可以繼續）")
                            b = r.read(1 << 20)
                            if not b:
                                break
                            f.write(b)
                            got += len(b)
                            now = time.time()
                            if now - last >= 0.5:
                                last = now
                                samples.append((now, got))
                                while len(samples) > 2 and now - samples[0][0] > 4:
                                    samples.pop(0)
                                spd = (got - samples[0][1]) / max(now - samples[0][0], 0.01)
                                pct = min(got / total * 100, 99.9) if total else -1
                                eta = (total - got) / spd if spd > 0 and total else -1
                                if machine:
                                    print(f"@@PROGRESS {pct:.1f} {got} {spd:.0f} {eta:.0f} 下載中 0", flush=True)
                                else:
                                    sys.stderr.write(f"\r  下載 {pct:5.1f}%  {vt.human_size(got)}  "
                                                     f"{vt.human_size(spd)}/s   ")
                    if not machine:
                        sys.stderr.write("\n")
                if clen and got < total:
                    raise OSError(f"只收到 {vt.human_size(got)}，少了 {vt.human_size(total - got)}")
                if check and not check(part):
                    part.unlink(missing_ok=True)
                    raise WhisperError("下載的檔案不完整或格式不對，請再試一次。")
                if sha1:
                    print("驗證檔案…", flush=True)
                    if sha1_of(part) != sha1:
                        part.unlink(missing_ok=True)
                        raise WhisperError("下載的模型檔驗證失敗（檔案不完整或被修改），請再試一次。")
                os.replace(part, dest)
                print(f"下載完成：{dest.name}", flush=True)
                return dest
            except WhisperError:
                raise
            except Exception as e:
                last_err = _why(e)
                if getattr(e, "code", 0) in (403, 404):        # 這個來源沒有這個檔案，不用重試
                    part.unlink(missing_ok=True)
                    print(f"  從 {host} 下載失敗：{last_err}", flush=True)
                    break
                if getattr(e, "code", 0) == 416:               # 續傳位置不對：從頭來
                    part.unlink(missing_ok=True)
                print(f"  從 {host} 下載中斷：{last_err}" + ("，5 秒後重試…" if attempt < 3 else ""), flush=True)
                if attempt < 3:
                    for _ in range(5):
                        if _stop_requested():
                            raise WhisperError("已停止下載。（下載到一半的檔案會保留，下次可以繼續）")
                        time.sleep(1)
    raise WhisperError(f"模型下載失敗：{last_err}\n"
                       f"請確認 NAS／電腦可以連上網路後再按一次「下載」（會從中斷的地方繼續）。\n"
                       f"也可以手動下載 {fname}，放到「{dest_dir}」資料夾後再執行。")


def _sherpa_ok(d, files):
    return d.is_dir() and all((d / f).exists() for f in files)


def find_model(choice):
    """已下載的模型位置（檔案或資料夾），沒有就回傳 None"""
    m = spec(choice)
    if m["engine"] == "whisper":
        return find_local(m["file"])
    for d in model_dirs():
        if _sherpa_ok(d / m["file"], m["files"]):
            return d / m["file"]
    return None


def model_installed(choice):
    """這個模型是否已經在本機（不會下載）"""
    if choice == GPU_NAME:
        return gpu_dir() is not None
    if choice == CUSTOM_MODEL:
        return False
    return find_model(choice) is not None


def require_model(choice, custom=None):
    """辨識時只使用已經下載好的模型；沒有就直接說明，不會在辨識時偷偷下載。回傳 (spec, 路徑)"""
    if choice == CUSTOM_MODEL:
        if not custom or not Path(custom).is_file():
            raise WhisperError("請選擇模型檔（ggml-*.bin）。")
        return dict(engine="whisper", file=Path(custom).name), Path(custom)
    m = spec(choice)
    p = find_model(choice)
    if not p:
        raise WhisperError(f"模型還沒下載：{m['file']}\n請先在「辨識模型」旁邊按「下載模型」，下載完成後再開始辨識。")
    return m, p


def _ggml_ok(path):
    with open(path, "rb") as f:
        head = f.read(4)
    return head in (b"lmgg", b"ggml", b"GGUF") and os.path.getsize(path) > 10 << 20


def ensure_model(choice, custom=None):
    if choice == CUSTOM_MODEL:
        return require_model(choice, custom)[1]
    m = spec(choice)
    p = find_model(choice)
    if p:
        return p
    if m["engine"] == "whisper":
        return download(m["file"], m["urls"], m["sha1"], m["mb"], check=_ggml_ok)
    # sherpa：下載 .tar.bz2 → 解壓縮 → 檢查檔案 → 刪除壓縮檔
    import tarfile
    tar = download(m["file"] + ".tar.bz2", m["urls"], None, m["mb"])
    print("解壓縮模型…（大約需要一兩分鐘）", flush=True)
    dest = tar.parent
    tmp = dest / (m["file"] + ".extracting")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        with tarfile.open(tar, "r:bz2") as t:
            members = [x for x in t.getmembers() if "test_wavs" not in x.name]
            try:
                t.extractall(tmp, members=members, filter="data")
            except TypeError:
                t.extractall(tmp, members=members)
        inner = tmp / m["file"]
        if not _sherpa_ok(inner, m["files"]):
            raise WhisperError("模型壓縮檔內容不完整，請再下載一次。")
        final = dest / m["file"]
        shutil.rmtree(final, ignore_errors=True)
        os.replace(inner, final)
    except (tarfile.TarError, EOFError, OSError) as e:
        raise WhisperError(f"解壓縮模型失敗：{e}\n請再下載一次。")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        tar.unlink(missing_ok=True)
    print(f"模型已存到：{final}", flush=True)
    return final


def ensure_vad_optional():
    """辨識時不下載：有就用，沒有就不用靜音偵測"""
    return find_local(VAD_FILE)


def ensure_vad():
    p = find_local(VAD_FILE)
    if p:
        return p
    try:
        return download(VAD_FILE, VAD_MIRRORS, None, 1)
    except WhisperError as e:
        print(f"⚠ 無法下載靜音偵測模型，改成不使用靜音偵測。（{e}）", flush=True)
        return None


SEG_RE = re.compile(r"^\[(\d+):(\d+):(\d+)\.(\d+) --> (\d+):(\d+):(\d+)\.(\d+)\]\s*(.*)$")
PROG_RE = re.compile(r"progress\s*=\s*(\d+)%")
LANG_RE = re.compile(r"auto-detected language:\s*([a-z]+)")


def transcribe(wav, model, out_base, duration, language="auto", translate=False, fmt="srt",
               prompt="", vad_model=None, max_len=0, threads=None, on_segment=None, fast=True, gpu=False):
    """執行 whisper-cli。回傳 (輸出檔路徑, 偵測到的語言, 是否被停止)"""
    if gpu and gpu_dir():
        print("使用 NVIDIA 顯示卡加速（第一次使用時要先準備顯示卡程式，可能要等一兩分鐘）", flush=True)
        try:
            return _transcribe(find_cli(gpu=True), wav, model, out_base, duration, language, translate, fmt,
                               prompt, vad_model, max_len, threads, on_segment, fast, gpu=True)
        except WhisperError as e:
            if _stop_requested():
                raise
            print(f"⚠ 顯示卡加速失敗，改用 CPU 繼續辨識。\n（原因：{str(e)[-300:]}）", flush=True)
    return _transcribe(find_cli(), wav, model, out_base, duration, language, translate, fmt,
                       prompt, vad_model, max_len, threads, on_segment, fast)


def _transcribe(cli, wav, model, out_base, duration, language, translate, fmt, prompt, vad_model, max_len,
                threads, on_segment, fast, gpu=False):
    threads = threads or max(1, min(os.cpu_count() or 4, 8))
    cmd = [str(cli), "-m", str(model), "-f", str(wav), "-l", language, "-t", str(threads),
           "-of", str(out_base), "-pp", f"-o{fmt}"]
    if fast:
        # 不用 beam search（每句只算一個候選），速度約快 2~4 倍，準確度差異很小
        cmd += ["-bs", "1", "-bo", "1"]
    if translate:
        cmd.append("-tr")
    if prompt:
        cmd += ["--prompt", prompt]
    if vad_model:
        cmd += ["--vad", "-vm", str(vad_model)]
    if max_len:
        cmd += ["-ml", str(max_len), "-sow"]
    env = dict(os.environ)
    if os.name != "nt":
        env["LD_LIBRARY_PATH"] = str(cli.parent) + os.pathsep + env.get("LD_LIBRARY_PATH", "")
    prog = vt.Progress(duration)
    start = time.time()
    state = {"cur": 0.0, "lang": None, "stopped": False, "tail": []}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            cwd=str(cli.parent), env=env, preexec_fn=_lowprio(), **vt.NOWIN)

    def watch():
        while proc.poll() is None:
            if _stop_requested():
                state["stopped"] = True
                proc.kill()
                return
            time.sleep(0.3)
    threading.Thread(target=watch, daemon=True).start()

    def report():
        el = time.time() - start
        mult = f"{state['cur'] / el:.1f}x" if el > 1 and state["cur"] > 0 else ""
        prog.report(state["cur"], 0, mult)

    buf = b""
    for chunk in iter(lambda: proc.stdout.read1(4096) if hasattr(proc.stdout, "read1") else proc.stdout.read(1), b""):
        buf += chunk
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            line = raw.decode("utf-8", "replace").strip()
            if not line:
                continue
            m = SEG_RE.match(line)
            if m:
                g = [int(x) for x in m.groups()[:8]]
                end = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
                state["cur"] = min(max(state["cur"], end), duration) if duration > 0 else end
                if on_segment:
                    on_segment(line)
                report()
                continue
            m = PROG_RE.search(line)
            if m:
                if duration > 0:
                    state["cur"] = max(state["cur"], duration * int(m.group(1)) / 100)
                report()
                continue
            m = LANG_RE.search(line)
            if m:
                state["lang"] = m.group(1)
            if gpu and "Device 0:" in line:
                print("✔ 顯示卡：" + line.split("Device 0:", 1)[1].strip(), flush=True)
            elif gpu and "found 0 CUDA devices" in line:
                print("⚠ 顯示卡程式找不到可用的 NVIDIA 顯示卡，會用 CPU 辨識（比較慢）。", flush=True)
            state["tail"] = (state["tail"] + [line])[-25:]
    rc = proc.wait()
    if not state["stopped"] and rc == 0 and duration > 0:
        state["cur"] = duration
        report()
    prog.finish()
    if state["stopped"]:
        return None, state["lang"], True
    out = Path(f"{out_base}.{fmt}")
    if rc != 0 or not out.is_file():
        tail = "\n".join(l for l in state["tail"] if not l.startswith(("whisper_", "ggml_", "load_backend")))[-1500:]
        raise WhisperError(f"語音辨識失敗（代碼 {rc}）。\n{tail}")
    return out, state["lang"], False


# ───────────── sherpa-onnx（SenseVoice、Qwen3-ASR） ─────────────
SHERPA_LINE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*--\s*(\d+(?:\.\d+)?)\s*:\s?(.*)$")
SENSE_LANGS = {"zh", "en", "ja", "ko", "yue"}
CHUNK_SEC = 600   # 每 10 分鐘一段辨識，長影片也不會一次吃掉大量記憶體，並能顯示進度


def sherpa_args(m, model_dir, language, prompt, threads):
    d = Path(model_dir)
    a = [f"--silero-vad-model={sherpa_vad()}", "--silero-vad-threshold=0.45",
         "--silero-vad-min-silence-duration=0.35", "--silero-vad-min-speech-duration=0.2",
         "--silero-vad-max-speech-duration=12", f"--num-threads={threads}", "--print-args=false"]
    if m["kind"] == "sense_voice":
        a += [f"--tokens={d / 'tokens.txt'}", f"--sense-voice-model={d / 'model.int8.onnx'}",
              f"--sense-voice-language={language if language in SENSE_LANGS else 'auto'}",
              "--sense-voice-use-itn=true"]
    else:
        a += [f"--qwen3-asr-conv-frontend={d / 'conv_frontend.onnx'}",
              f"--qwen3-asr-encoder={d / 'encoder.int8.onnx'}",
              f"--qwen3-asr-decoder={d / 'decoder.int8.onnx'}",
              f"--qwen3-asr-tokenizer={d / 'tokenizer'}", "--qwen3-asr-max-new-tokens=256"]
        words = [w for w in re.split(r"[,，、\s]+", prompt or "") if w]
        if words:
            a.append("--qwen3-asr-hotwords=" + ",".join(words))
    return a


def free_ram_gb():
    """可用記憶體（GB），讀不到時回傳 None"""
    try:
        if os.name == "nt":
            import ctypes

            class MS(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MS()
            st.dwLength = ctypes.sizeof(MS)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            return st.ullAvailPhys / 2 ** 30
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) / 2 ** 20
    except Exception:
        pass
    return None


# ───────────── 多段同時辨識（CPU 多個程式＋顯示卡一起分工） ─────────────
def cpu_counts():
    logical = os.cpu_count() or 4
    physical = max(1, logical // 2) if logical >= 4 else logical
    return logical, physical


def silence_cuts(wav, duration, seg_len):
    """在接近每 seg_len 秒的「沒聲音」位置切段，避免把一句話切成兩半。回傳 [(開始, 長度), ...]"""
    if duration <= seg_len * 1.3:
        return [(0.0, duration)]
    sil = []
    try:
        r = subprocess.run([vt.FFMPEG, "-hide_banner", "-nostats", "-i", str(wav), "-af",
                            "silencedetect=noise=-35dB:d=0.4", "-f", "null", "-"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           stdin=subprocess.DEVNULL, timeout=1800, **vt.NOWIN)
        st = None
        for line in r.stderr.splitlines():
            m1 = re.search(r"silence_start:\s*([\d.]+)", line)
            m2 = re.search(r"silence_end:\s*([\d.]+)", line)
            if m1:
                st = float(m1.group(1))
            elif m2 and st is not None:
                sil.append((st + float(m2.group(1))) / 2)
                st = None
    except Exception:
        pass
    cuts, last, k = [0.0], 0.0, 1
    while last + seg_len * 1.3 < duration:
        target = last + seg_len
        near = [x for x in sil if abs(x - target) <= seg_len * 0.25 and x > last + 30]
        c = min(near, key=lambda x: abs(x - target)) if near else target
        cuts.append(c)
        last = c
    cuts.append(duration)
    return [(cuts[i], cuts[i + 1] - cuts[i]) for i in range(len(cuts) - 1)]


def run_parallel(wav, duration, lanes, run_one, on_segment=None, seg_len=None, work=None, fallback=None):
    """把音訊切段，交給多條「通道」同時辨識（顯示卡通道做完會幫 CPU 分擔最後幾段）。
    lanes：[{name, kind: 'gpu'|'cpu', threads}]；run_one(lane, chunk_wav, register) → (cues, 語言)
    回傳 (cues, 語言, 是否被停止, 各通道完成段數)"""
    work = Path(work or tempfile.mkdtemp(prefix="videotool_par_"))
    work.mkdir(parents=True, exist_ok=True)
    seg_len = seg_len or CHUNK_SEC
    if len(lanes) > 1 or duration > seg_len * 1.3:
        print("分析說話停頓的位置（讓每段在沒聲音的地方切開）…", flush=True)
    chunks = silence_cuts(wav, duration, seg_len)
    lock = threading.Lock()
    pending = list(range(len(chunks)))
    running = {}           # 段號 → {通道名稱: 程式}
    results, langs, done_by = {}, {}, {}
    errors = []
    state = {"stop": False}

    def kill(p):
        try:
            p.kill()
        except OSError:
            pass

    def worker(lane):
        while True:
            with lock:
                if errors or state["stop"]:
                    return
                if pending:
                    i = pending.pop(0)
                elif lane["kind"] == "gpu":
                    # 顯示卡閒下來了：幫忙重做 CPU 還在跑、最早開始的那一段，誰先做完就用誰的
                    cand = [j for j, ls in running.items() if j not in results and len(ls) == 1
                            and all(not n.startswith("gpu") for n in ls)]
                    if not cand:
                        return
                    i = min(cand)
                else:
                    return
                running.setdefault(i, {})[lane["name"]] = None
            off, ln = chunks[i]
            cw = work / f"c{i}_{lane['name']}.wav"
            r = subprocess.run([vt.FFMPEG, "-v", "error", "-y", "-ss", f"{off:.3f}", "-t", f"{ln:.3f}", "-i",
                                str(wav), "-c:a", "pcm_s16le", "-ar", "16000", "-ac", "1", str(cw)],
                               stdin=subprocess.DEVNULL, capture_output=True, **vt.NOWIN)

            def register(p, i=i):
                with lock:
                    if i in results or state["stop"]:
                        kill(p)
                    running.setdefault(i, {})[lane["name"]] = p
            try:
                if r.returncode != 0 or not cw.is_file() or cw.stat().st_size < 2000:
                    got, lang = [], None
                else:
                    got, lang = run_one(lane, cw, register)
            except WhisperError as e:
                with lock:
                    running.get(i, {}).pop(lane["name"], None)
                    if i in results or state["stop"]:
                        continue            # 另一條通道先做完了，這條被中止，正常
                    if lane["kind"] == "gpu":
                        print(f"⚠ 顯示卡辨識失敗，改用 CPU 繼續。（原因：{str(e)[-200:]}）", flush=True)
                        if not running.get(i):
                            pending.insert(0, i)
                        if not fallback:
                            return
                        lane = dict(fallback)      # 這條通道改用 CPU 繼續做
                        if any(l["kind"] == "cpu" for l in lanes):
                            lane["threads"] = min(lane["threads"], 4)
                        lanes.append(lane)
                        continue
                    errors.append(str(e))
                    for ps in running.values():
                        for p in ps.values():
                            if p:
                                kill(p)
                return
            finally:
                cw.unlink(missing_ok=True)
            with lock:
                others = running.pop(i, {})
                if i in results:
                    continue
                results[i] = [(a + off, b + off, t) for a, b, t in got]
                langs[i] = lang
                done_by[lane["name"]] = done_by.get(lane["name"], 0) + 1
                for n, p in others.items():
                    if n != lane["name"] and p:
                        kill(p)             # 另一條通道還在做同一段，不用了

    prog = vt.Progress(duration)
    start = time.time()
    ths = [threading.Thread(target=worker, args=(ln,), daemon=True) for ln in list(lanes)]
    for t in ths:
        t.start()
    cues, shown = [], 0
    while True:
        alive = any(t.is_alive() for t in ths)
        if _stop_requested() and not state["stop"]:
            state["stop"] = True
            with lock:
                for ps in running.values():
                    for p in ps.values():
                        if p:
                            kill(p)
        with lock:
            while shown in results:          # 依時間順序輸出已完成的段落
                for st, en, text in results[shown]:
                    cues.append((st, en, text))
                    if on_segment:
                        on_segment(f"[{_hms(st)} --> {_hms(en)}]  {text}")
                shown += 1
            done = sum(chunks[j][1] for j in results)
        el = time.time() - start
        prog.report(min(done, duration) if duration > 0 else 0, 0, f"{done / el:.1f}x" if el > 1 and done else "")
        if not alive:
            break
        time.sleep(0.5)
    prog.finish()
    vals = [l for l in langs.values() if l]
    lang = max(set(vals), key=vals.count) if vals else None
    if state["stop"]:
        return cues, lang, True, done_by
    if errors:
        raise WhisperError(errors[0])
    if shown < len(chunks):
        raise WhisperError("有部分段落沒有辨識完成，請再試一次。")
    return cues, lang, False, done_by


def _run_proc(cmd, cwd, env, register, err_path):
    """執行一個辨識程式，回傳 (stdout 文字, 結束代碼)"""
    with open(err_path, "wb") as ef:
        p = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=ef, preexec_fn=_lowprio(), **vt.NOWIN)
        register(p)
        out = p.stdout.read()
        rc = p.wait()
    return out.decode("utf-8", "replace"), rc


def _err_tail(path, rc):
    lines = [l for l in Path(path).read_text("utf-8", "replace").strip().splitlines()
             if l.strip() and not l.startswith(("VadModelConfig", "OfflineRecognizerConfig", "/", "whisper_",
                                                "ggml_", "load_backend"))]
    return f"語音辨識失敗（代碼 {rc}）。\n" + "\n".join(lines[-10:])


def plan_parallel(m, duration):
    """SenseVoice／Qwen3：同時跑幾個、每個幾個執行緒（依 CPU 核心數與可用記憶體）"""
    logical, physical = cpu_counts()
    per_mem = 2.0 if m["kind"] == "qwen3" else 0.8           # 每個程式大約要用的記憶體（GB）
    per_threads = 4 if m["kind"] == "qwen3" else 3
    jobs = max(1, min(6, physical // per_threads))
    ram = free_ram_gb()
    if ram is not None:
        jobs = max(1, min(jobs, int((ram - 1.0) // per_mem)))
    if os.environ.get("VIDEOTOOL_JOBS"):
        jobs = max(1, int(os.environ["VIDEOTOOL_JOBS"]))
    if duration > 0:
        jobs = max(1, min(jobs, int(-(-duration // 120))))     # 太短的檔案不用拆太多
    threads = max(1, min(8, physical // jobs))
    return jobs, threads, logical, ram


def transcribe_sherpa(wav, m, model_dir, duration, language="auto", prompt="", threads=None,
                      on_segment=None, work=None):
    """回傳 ([(開始, 結束, 文字), ...], 是否被停止)。長檔案切段，多段同時辨識。"""
    exe = find_sherpa()
    jobs, per_threads, logical, ram = plan_parallel(m, duration)
    if threads:
        per_threads = threads
    work = Path(work or tempfile.mkdtemp(prefix="videotool_sherpa_"))
    work.mkdir(parents=True, exist_ok=True)
    # 參數寫進 UTF-8 設定檔，中文提示詞在 Windows 才不會變亂碼
    (work / "args.txt").write_text("\n".join(sherpa_args(m, model_dir, language, prompt, per_threads)) + "\n",
                                   encoding="utf-8")
    env = dict(os.environ)
    if os.name != "nt":
        env["LD_LIBRARY_PATH"] = str(exe.parent) + os.pathsep + env.get("LD_LIBRARY_PATH", "")
    if jobs > 1:
        print(f"CPU {logical} 執行緒" + (f"、可用記憶體 {ram:.1f} GB" if ram else "") +
              f"：同時辨識 {jobs} 段（每段 {per_threads} 個執行緒）", flush=True)
    seg_len = CHUNK_SEC if jobs == 1 else max(120, min(CHUNK_SEC, duration / (jobs * 3)))
    if os.environ.get("VT_PLATFORM") == "nas":
        # NAS 的 CPU 較慢：每段切短一點，進度、剩餘時間和辨識出的文字才會常常更新
        seg_len = min(seg_len, 180 if m["kind"] == "qwen3" else 120)

    def run_one(lane, cw, register):
        out, rc = _run_proc([str(exe), "--config=args.txt", cw.name], work, env, register,
                            work / f"err_{lane['name']}.txt")
        if rc != 0:
            raise WhisperError(_err_tail(work / f"err_{lane['name']}.txt", rc))
        got = []
        for line in out.splitlines():
            mm = SHERPA_LINE.match(line.strip())
            if mm and mm.group(3).strip():
                got.append((float(mm.group(1)), float(mm.group(2)), mm.group(3).strip()))
        return got, None

    lanes = [dict(name=f"cpu{k}", kind="cpu", threads=per_threads) for k in range(jobs)]
    cues, _, stopped, _ = run_parallel(wav, duration, lanes, run_one, on_segment, seg_len, work)
    return cues, stopped


def parse_srt_simple(text):
    out = []
    for blk in re.split(r"\n\s*\n", text.replace("\r", "")):
        m = re.search(r"(\d+):(\d+):(\d+)[,.](\d+)\s*-->\s*(\d+):(\d+):(\d+)[,.](\d+)", blk)
        if not m:
            continue
        g = [int(x) for x in m.groups()]
        a = g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000
        b = g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000
        t = " ".join(l.strip() for l in blk[m.end():].strip().splitlines() if l.strip())
        if t:
            out.append((a, b, t))
    return out


def write_srt_simple(cues, path):
    def ts(x):
        ms = int(round(x * 1000))
        h, ms = divmod(ms, 3600000)
        mi, ms = divmod(ms, 60000)
        se, ms = divmod(ms, 1000)
        return f"{h:02d}:{mi:02d}:{se:02d},{ms:03d}"
    Path(path).write_text("".join(f"{i}\n{ts(a)} --> {ts(b)}\n{t}\n\n" for i, (a, b, t) in enumerate(cues, 1)),
                          encoding="utf-8")


def plan_whisper(model, use_gpu):
    """Whisper／Breeze：決定顯示卡通道與 CPU 通道數"""
    logical, physical = cpu_counts()
    size_gb = os.path.getsize(model) / 2 ** 30 if Path(model).is_file() else 1.0
    per_mem = size_gb * 1.3 + 0.4
    reserve = 2 if use_gpu else 0                 # 留給顯示卡通道用的核心
    cpu_jobs = max(0 if use_gpu else 1, min(4, (physical - reserve) // 5))
    ram = free_ram_gb()
    if ram is not None:
        budget = ram - 1.0 - (size_gb * 0.6 if use_gpu else 0)
        cpu_jobs = max(0 if use_gpu else 1, min(cpu_jobs, int(budget // per_mem)))
    if os.environ.get("VIDEOTOOL_JOBS"):
        cpu_jobs = max(0 if use_gpu else 1, int(os.environ["VIDEOTOOL_JOBS"]))
    threads = max(2, min(8, (physical - reserve) // max(cpu_jobs, 1)))
    return cpu_jobs, threads, logical, ram


def transcribe_multi(wav, model, out_base, duration, language="auto", translate=False, prompt="",
                     vad_model=None, on_segment=None, fast=True, gpu=False, work=None):
    """Whisper／Breeze 多段同時辨識：顯示卡（若有）＋多個 CPU 程式。回傳 (srt 路徑, 語言, 是否被停止)"""
    use_gpu = bool(gpu and gpu_dir())
    cpu_jobs, threads, logical, ram = plan_whisper(model, use_gpu)
    total = cpu_jobs + (1 if use_gpu else 0)
    if total <= 1 or duration < 240:
        # 短檔案或只有一條通道：用原本的方式（可以即時顯示每一句）
        return transcribe(wav, model, out_base, duration, language, translate, "srt", prompt, vad_model,
                          0, threads, on_segment, fast, gpu)
    work = Path(work or tempfile.mkdtemp(prefix="videotool_wpar_"))
    work.mkdir(parents=True, exist_ok=True)
    msg = f"CPU {logical} 執行緒" + (f"、可用記憶體 {ram:.1f} GB" if ram else "") + "：同時辨識 "
    msg += (f"顯示卡 1 段＋CPU {cpu_jobs} 段" if use_gpu else f"{cpu_jobs} 段") + f"（CPU 每段 {threads} 個執行緒）"
    print(msg, flush=True)
    if use_gpu:
        print("（第一次使用顯示卡時要先準備顯示卡程式，可能要等一兩分鐘）", flush=True)
    env = dict(os.environ)

    def run_one(lane, cw, register):
        cli = find_cli(gpu=lane["kind"] == "gpu")
        base = cw.with_suffix("")
        cmd = [str(cli), "-m", str(model), "-f", str(cw), "-l", language, "-t", str(lane["threads"]),
               "-of", str(base), "-osrt", "-np"]
        if fast:
            cmd += ["-bs", "1", "-bo", "1"]
        if translate:
            cmd.append("-tr")
        if prompt:
            cmd += ["--prompt", prompt]
        if vad_model:
            cmd += ["--vad", "-vm", str(vad_model)]
        e2 = dict(env)
        if os.name != "nt":
            e2["LD_LIBRARY_PATH"] = str(cli.parent) + os.pathsep + env.get("LD_LIBRARY_PATH", "")
        errp = work / f"err_{lane['name']}.txt"
        out, rc = _run_proc(cmd, cli.parent, e2, register, errp)
        srt = Path(str(base) + ".srt")
        if rc != 0 or not srt.is_file():
            raise WhisperError(_err_tail(errp, rc))
        err = errp.read_text("utf-8", "replace")
        m = LANG_RE.search(err + out)
        if lane["kind"] == "gpu" and not lane.get("shown"):
            lane["shown"] = True
            d0 = re.search(r"Device 0:\s*(.+)", err)
            print(("✔ 顯示卡：" + d0.group(1).strip()) if d0 else "顯示卡通道已開始", flush=True)
        got = parse_srt_simple(srt.read_text("utf-8", "replace"))
        srt.unlink(missing_ok=True)
        return got, (m.group(1) if m else None)

    lanes = ([dict(name="gpu", kind="gpu", threads=4)] if use_gpu else []) + \
            [dict(name=f"cpu{k}", kind="cpu", threads=threads) for k in range(cpu_jobs)]
    fallback = dict(name="cpu_fb", kind="cpu", threads=max(2, min(8, cpu_counts()[1])))
    seg_len = max(120, min(CHUNK_SEC, duration / (total * 3)))
    cues, lang, stopped, done_by = run_parallel(wav, duration, lanes, run_one, on_segment, seg_len, work, fallback)
    if stopped:
        return None, lang, True
    if done_by:
        g = done_by.get("gpu", 0)
        c = sum(v for k, v in done_by.items() if k != "gpu")
        print(f"分工：" + (f"顯示卡完成 {g} 段、" if use_gpu else "") + f"CPU 完成 {c} 段", flush=True)
    out = Path(f"{out_base}.srt")
    write_srt_simple(cues, out)
    return out, lang, False


def _hms(t):
    h, r = divmod(t, 3600)
    m, s = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:06.3f}"


# ───────────── 模型管理 ─────────────
def _path_size(p):
    p = Path(p)
    if p.is_file():
        return p.stat().st_size
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else 0


def model_disk_size(choice):
    if choice == GPU_NAME:
        d = gpu_dir()
        return _path_size(d) if d else 0
    p = find_model(choice)
    return _path_size(p) if p else 0


def delete_model(choice):
    """刪除已下載的模型（所有模型資料夾裡的都刪），回傳釋放的位元組數"""
    if choice == GPU_NAME:
        return delete_gpu_pack()
    m = spec(choice)
    freed = 0
    for d in model_dirs():
        for name in (m["file"], m["file"] + ".part", m["file"] + ".tar.bz2", m["file"] + ".tar.bz2.part",
                     m["file"] + ".extracting"):
            p = d / name
            if p.exists():
                freed += _path_size(p)
                if p.is_dir():
                    shutil.rmtree(p)
                else:
                    p.unlink()
    return freed


def models_folder():
    for d in model_dirs():
        if d.is_dir():
            return d
    return model_dirs()[0]



# ───────────── NVIDIA 顯示卡加速套件（whisper.cpp CUDA 版） ─────────────
GPU_NAME = "⚡ NVIDIA 顯示卡加速套件（CUDA，約 440 MB，只加速 Whisper／Breeze）"
GPU_URL = "https://github.com/ggml-org/whisper.cpp/releases/download/v1.8.2/whisper-cublas-12.4.0-bin-x64.zip"
GPU_SHA256 = "54a3c012e6c567e2e8bed874cdf49c55f018ec8d90bb5d5271568aa573291b2d"
GPU_KEEP = ("whisper-cli.exe", "whisper.dll", "ggml.dll", "ggml-base.dll", "ggml-cpu.dll", "ggml-cuda.dll",
            "cudart64_12.dll", "cublas64_12.dll", "cublasLt64_12.dll", "nvrtc64_120_0.dll",
            "nvrtc-builtins64_124.dll")
GPU_RUNTIME = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll", "vcomp140.dll")


def gpu_dirs():
    dirs = [vt._app_dir() / "whisper_gpu"]
    if os.name == "nt":
        dirs.append(Path(os.environ.get("APPDATA", Path.home())) / "VideoTool" / "whisper_gpu")
    return dirs


def gpu_dir():
    """已安裝的顯示卡加速套件資料夾；沒有就回傳 None"""
    if os.environ.get("VIDEOTOOL_WHISPER_GPU"):
        return Path(os.environ["VIDEOTOOL_WHISPER_GPU"]).parent
    for d in gpu_dirs():
        if all((d / f).is_file() for f in ("whisper-cli.exe", "ggml-cuda.dll", "cublasLt64_12.dll")):
            return d
    return None


def nvidia_gpu():
    """偵測 NVIDIA 顯示卡（用驅動程式附的 nvidia-smi），回傳 '名稱（驅動 版本）' 或 None"""
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total",
                            "--format=csv,noheader"], capture_output=True, text=True, timeout=10, **vt.NOWIN)
        line = r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else ""
        if line:
            name, drv, mem = [x.strip() for x in (line.split(",") + ["", ""])[:3]]
            return f"{name}（{mem}，驅動 {drv}）"
    except Exception:
        pass
    return None


def install_gpu_pack():
    import zipfile
    gpu = nvidia_gpu()
    print(f"偵測到顯示卡：{gpu}" if gpu else "⚠ 沒有偵測到 NVIDIA 顯示卡（或沒有安裝驅動程式），裝了可能無法使用。",
          flush=True)
    dest = None
    for d in gpu_dirs():
        try:
            d.mkdir(parents=True, exist_ok=True)
            (d / ".write_test").write_text("x")
            (d / ".write_test").unlink()
            dest = d
            break
        except OSError:
            continue
    if dest is None:
        raise WhisperError("找不到可以安裝加速套件的資料夾（沒有寫入權限）。")
    zf = download("whisper-cublas-12.4.0-bin-x64.zip", [GPU_URL], None, 440)
    try:
        print("驗證檔案…", flush=True)
        h = hashlib.sha256()
        with open(zf, "rb") as f:
            for b in iter(lambda: f.read(4 << 20), b""):
                h.update(b)
        if h.hexdigest() != GPU_SHA256:
            raise WhisperError("下載的加速套件驗證失敗（檔案不完整或被修改），請再試一次。")
        print("解壓縮…", flush=True)
        with zipfile.ZipFile(zf) as z:
            for info in z.infolist():
                name = info.filename.split("/")[-1]
                if name in GPU_KEEP:
                    with z.open(info) as src, open(dest / name, "wb") as out:
                        shutil.copyfileobj(src, out, 1 << 20)
    finally:
        zf.unlink(missing_ok=True)
    for f in GPU_RUNTIME:   # Visual C++ 執行階段：從一般版 whisper 資料夾複製
        src = whisper_dir() / f
        if src.is_file() and not (dest / f).is_file():
            shutil.copy2(src, dest / f)
    if not gpu_dir():
        raise WhisperError("加速套件安裝不完整，請再試一次。")
    print(f"加速套件已安裝到：{dest}", flush=True)
    return dest


def delete_gpu_pack():
    freed = 0
    for d in gpu_dirs():
        if d.is_dir():
            freed += _path_size(d)
            shutil.rmtree(d)
    return freed
