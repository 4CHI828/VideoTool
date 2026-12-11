"""NAS 網頁版的上傳工作：讀一個 JSON 規格檔，依序上傳到 YouTube／Google 雲端硬碟／B 站。
進度用和其他工作一樣的 @@PROGRESS 行輸出，網頁就能顯示分色進度。"""
import fcntl
import glob
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import uploaders as U  # noqa: E402


_LOCKS = []


def phase(name, lock=None, wait_msg=""):
    """告訴網頁版現在做到哪（讓排程知道可以開始下一支）；lock 是跨工作的鎖：字幕、上傳各自一次只做一個"""
    print(f"@@PHASE {name}", flush=True)
    if lock:
        f = open(f"/tmp/vt_{lock}.lock", "w")
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print(wait_msg, flush=True)
            fcntl.flock(f, fcntl.LOCK_EX)
        _LOCKS.append(f)             # 一直握著到工作結束（程式結束會自動放開）
    return f if lock else None


def main():
    spec = json.load(open(sys.argv[1], encoding="utf-8"))
    t0 = time.time()
    last = [0.0]

    def prog(sent, size, speed):
        now = time.time()
        if now - last[0] < 0.5 and sent < size:
            return
        last[0] = now
        pct = sent * 100 / size if size else 0
        eta = (size - sent) / speed if speed > 0 else -1
        print(f"@@PROGRESS {pct:.1f} {sent} {speed:.0f} {eta:.0f} - {now - t0:.1f}", flush=True)

    path = spec["path"]
    parts = spec.get("parts") or []
    phase("merge")
    if parts:
        if not merge_parts(parts, path):
            sys.exit(1)
    if spec.get("playlist_auto") and "yt" in spec["targets"]:
        spec["playlist"] = auto_playlist(path, spec.get("watch_root", ""))
    srt = None
    if spec.get("subs") and "yt" in spec["targets"]:
        phase("sub", "subs", "（前一支還在產生字幕，排隊等它做完）")
        srt = make_subs(path, spec.get("sub_model"))
        _LOCKS.pop().close()                       # 字幕做完就放開，下一支可以開始轉字幕
    phase("up", "up", "（前一支還在上傳，排隊等它傳完）")
    title = spec.get("title") or os.path.splitext(os.path.basename(path))[0]
    desc = spec.get("desc", "")
    tags = [t.strip() for t in (spec.get("tags") or "").replace("，", ",").split(",") if t.strip()]
    failed = 0
    for tg in spec["targets"]:
        tries = 3
        for attempt in range(1, tries + 1):
            try:
                one_target(tg, spec, path, title, desc, tags, prog, srt)
                break
            except U.NeedLogin as e:
                failed += 1
                print(f"✘ {tg}：{e}", flush=True)
                break
            except Exception as e:
                msg = str(e)
                print(f"✘ {tg} 上傳失敗：{msg[:300]}", flush=True)
                quota = tg == "yt" and ("每天上限" in msg or "上傳太多" in msg or "quotaExceeded" in msg or "uploadLimitExceeded" in msg)
                if quota:
                    print("@@QUOTA", flush=True)          # 網頁版會等額度重置後自動重試
                if quota or attempt == tries:
                    failed += 1
                    break
                wait = 30 * attempt * attempt
                print(f"⟳ {wait} 秒後自動重試（第 {attempt + 1}/{tries} 次）…", flush=True)
                time.sleep(wait)
    if srt and os.path.isfile(srt) and spec.get("move_done") and not failed:
        move_done(srt, spec["move_done"], spec.get("done_delete"))                 # 字幕檔跟著影片一起收進「已上傳」
    if spec.get("move_done") and not failed:
        if parts:                                  # 原本的片段搬到「已上傳」，合併出來的暫存檔刪掉（不佔兩倍空間）
            for p in parts:
                if os.path.isfile(p):
                    move_done(p, spec["move_done"], spec.get("done_delete"))
            try:
                os.remove(path)
                print(f"已刪除合併暫存檔：{os.path.basename(path)}", flush=True)
            except OSError:
                pass
        elif os.path.isfile(path):
            move_done(path, spec["move_done"], spec.get("done_delete"))
    sys.exit(1 if failed == len(spec["targets"]) else 0)


def make_thumb(path):
    """從影片中間擷取一張縮圖（1280 寬 JPEG）；失敗就回傳 None，用 YouTube 自己挑的畫面"""
    import subprocess, tempfile
    try:
        d = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                                 capture_output=True, text=True, timeout=30).stdout.strip() or 0)
        out = os.path.join(tempfile.gettempdir(), "vt_thumb_%d.jpg" % os.getpid())
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(max(1, d / 2)), "-i", path, "-frames:v", "1",
                        "-vf", "scale=1280:-2", "-q:v", "3", out], timeout=120)
        if os.path.getsize(out) > 2_000_000:
            return None
        print("🖼 已自動擷取縮圖", flush=True)
        return out
    except Exception as e:
        print(f"（縮圖擷取失敗，略過：{e}）", flush=True)
        return None


def one_target(tg, spec, path, title, desc, tags, prog, srt):
    if tg == "yt":
        print("【YouTube】上傳中…", flush=True)
        thumb = make_thumb(path) if spec.get("thumb") else None
        r = U.youtube_upload(path, title, desc, tags, privacy=spec.get("privacy", "unlisted"),
                             playlist=spec.get("playlist", ""), language=spec.get("language", "zh-TW"),
                             progress=prog, log=print, subtitle=srt, thumbnail=thumb,
                             sub_lang=spec.get("language", "zh-TW") if srt else None)
        print(f"✔ YouTube 上傳完成：{r}", flush=True)
    elif tg == "drive":
        print("【雲端硬碟】上傳中…", flush=True)
        r = U.drive_upload(path, folder=spec.get("folder") or "VideoTool", progress=prog, log=print)
        print(f"✔ 雲端硬碟上傳完成：{r}", flush=True)
    elif tg == "bili":
        print("【B 站】上傳中…", flush=True)
        r = U.bili_upload(path, title, desc, tags, tid=int(spec.get("tid") or 21), progress=prog,
                          log=print, tmp=U.conf_dir())
        print(f"✔ B 站上傳完成：{r}", flush=True)


def make_subs(path, model=None):
    """上傳前先用 NAS 上的語音辨識產生 SRT 字幕。model＝這個資料夾選的模型（空白＝SenseVoice）；
    找不到模型、下載失敗或辨識失敗就不附字幕"""
    try:
        import whisper_engine as we

        def download(k):
            mb = we.MODELS[k].get("mb", 0)
            print(f"【字幕】還沒有模型「{k.split('（')[0]}」，先下載（約 {mb} MB，只需要一次）…", flush=True)
            subprocess.run([sys.executable, os.path.join(HERE, "video_tool.py"), "op", "model_download", "--json",
                            json.dumps({"model": k}, ensure_ascii=False)], stdin=subprocess.DEVNULL)

        sv = next((k for k, v in we.MODELS.items() if v.get("kind") == "sense_voice"), None)
        key = None
        if model and model in we.MODELS and model != sv:
            if not we.find_model(model):
                download(model)
            if we.find_model(model):
                key = model
            else:
                print(f"⚠ 模型「{model.split('（')[0]}」下載失敗，改用 SenseVoice", flush=True)
        if not key:
            if sv and not we.find_model(sv):
                download(sv)
            key = sv if sv and we.find_model(sv) else \
                next((k for k, v in we.MODELS.items() if v.get("kind") == "qwen3" and we.find_model(k)), None)
        if not key:
            print("⚠ 語音模型下載失敗（可到上方「🧠 模型」手動下載），這次不附字幕、影片照常上傳", flush=True)
            return None
        print(f"【字幕】使用模型：{key.split('（')[0]}", flush=True)
        print("【字幕】先辨識語音產生字幕…", flush=True)
        params = {"input": path, "language": "自動偵測", "model": key, "format": "SRT（最通用）"}
        r = subprocess.run([sys.executable, os.path.join(HERE, "video_tool.py"), "op", "transcribe", "--json",
                            json.dumps(params, ensure_ascii=False)], stdin=subprocess.DEVNULL)
        base = os.path.splitext(path)[0]
        found = sorted(glob.glob(glob.escape(base) + "*.srt"), key=os.path.getmtime, reverse=True)
        if r.returncode != 0 or not found:
            print("⚠ 字幕產生失敗，這次不附字幕（影片照常上傳）", flush=True)
            return None
        if os.path.getsize(found[0]) < 10:
            print("⚠ 沒有辨識到人聲，這次不附字幕（影片照常上傳）", flush=True)
            return None
        print(f"✔ 字幕完成：{os.path.basename(found[0])}", flush=True)
        return found[0]
    except Exception as e:
        print(f"⚠ 字幕產生失敗：{e}，這次不附字幕", flush=True)
        return None


def merge_parts(parts, out):
    """同一場直播被切成好幾個檔：依時間順序合併成一支（能不重新編碼就不重新編碼）"""
    import subprocess
    print(f"【合併】同一場直播有 {len(parts)} 個片段，先合併成一支：", flush=True)
    for i, p in enumerate(parts, 1):
        print(f"  {i}. {os.path.basename(p)}", flush=True)
    env = dict(os.environ, VIDEOTOOL_PROGRESS="machine")
    proc = subprocess.Popen([sys.executable, os.path.join(HERE, "video_tool.py"), "merge", "-o", out, *parts],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env, bufsize=1)
    for line in proc.stdout:
        line = line.rstrip("\n")
        if line.startswith("@@OUTPUT"):
            continue
        print(line, flush=True)
    rc = proc.wait()
    if rc != 0 or not os.path.isfile(out):
        print("✘ 合併失敗，這次不上傳；原本的片段都沒有動", flush=True)
        return False
    print(f"✔ 合併完成：{os.path.basename(out)}", flush=True)
    return True


def _norm(s):
    """比對名稱用：轉成台灣繁體、去掉空白和符號、英文小寫（「静静在夏天」和「靜靜在夏天」視為相同）"""
    import re
    import zh_convert
    s = zh_convert.s2twp(s or "")
    return re.sub(r"[\s\W_]+", "", s).lower()


def auto_playlist(path, root):
    """依主播資料夾或檔名，找名稱相同的 YouTube 播放清單；找不到就不加入"""
    try:
        lists = U.youtube_playlists()
    except Exception as e:
        print(f"（讀不到播放清單，這次不加入播放清單：{e}）", flush=True)
        return ""
    p = os.path.abspath(path)
    rel_dirs = []
    d = os.path.dirname(p)
    while d and (not root or os.path.abspath(d) != os.path.abspath(root)) and d != os.path.dirname(d):
        rel_dirs.append(os.path.basename(d))
        d = os.path.dirname(d)
    names = [_norm(x) for x in rel_dirs]                  # 最近的資料夾優先
    fname = _norm(os.path.basename(p))
    best = ""
    for title, _pid in lists:
        n = _norm(title)
        if n and n in names:
            print(f"播放清單：依資料夾「{rel_dirs[names.index(n)]}」加入「{title}」", flush=True)
            return title
        if n and len(n) >= 2 and n in fname and len(n) > len(_norm(best)):
            best = title
    if best:
        print(f"播放清單：依檔名加入「{best}」", flush=True)
    else:
        print("播放清單：找不到和資料夾或檔名同名的播放清單，這次不加入", flush=True)
    return best


def move_done(path, root, delete=False):
    """上傳成功後移到 <錄影資料夾>/已上傳/，保留原本的子資料夾"""
    import shutil
    if delete:
        os.remove(path)
        print(f"已刪除（上傳成功後刪除）：{os.path.basename(path)}", flush=True)
        return
    root = os.path.abspath(root)
    rel = os.path.relpath(os.path.abspath(path), root)
    if rel.startswith(".."):
        rel = os.path.basename(path)
    dst = os.path.join(root, "已上傳", rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    base, ext = os.path.splitext(dst)
    k = 2
    while os.path.exists(dst):
        dst = f"{base} ({k}){ext}"
        k += 1
    shutil.move(path, dst)
    for side in (".srt", ".vtt", ".ass", ".jpg", ".png", ".json"):    # 同名字幕、封面一起搬
        s = os.path.splitext(path)[0] + side
        if os.path.isfile(s):
            shutil.move(s, os.path.splitext(dst)[0] + side)
    print(f"已移到：{dst}", flush=True)


if __name__ == "__main__":
    main()
