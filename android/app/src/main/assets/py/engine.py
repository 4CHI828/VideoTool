"""
奇奇828 影片工具（手機版）下載引擎
用法：python engine.py download job.json   → 每行輸出一個 JSON 事件
      python engine.py expand URL           → 輸出播放清單的影片網址
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import social_core as sc  # noqa: E402

FFMPEG, FFPROBE = os.environ.get("FFMPEG", "ffmpeg"), os.environ.get("FFPROBE", "ffprobe")
CANCEL = Path(os.environ.get("VT_CANCEL", "/nonexistent"))
HOME = Path(os.environ.get("VT_HOME", "."))
COOKIES = HOME / "cookies.txt"


def emit(ev, **kw):
    kw["ev"] = ev
    sys.stdout.write(json.dumps(kw, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def log(text):
    emit("log", v=phone_text(str(text)))


def status(text):
    emit("status", v=text)


def cancelled():
    return CANCEL.exists()


def rate(got, total, spd):
    """進度顯示用：速度＋這個檔案的剩餘時間（和下載引擎的格式一樣）"""
    text = f"{sc.vt.human_size(spd)}/s"
    if total and spd > 0 and got < total:
        m, s = divmod(int((total - got) / spd), 60)
        h, m = divmod(m, 60)
        text += f" 剩 {h}:{m:02d}:{s:02d}" if h else f" 剩 {m:02d}:{s:02d}"
    return text


SITES = [("youtu", "YouTube", "youtube.com", ("SID", "__Secure-3PSID")),
         ("instagram", "Instagram", "instagram.com", ("sessionid",)),
         ("facebook|fb\\.watch", "Facebook", "facebook.com", ("c_user",)),
         ("threads", "Threads", "threads.", ("sessionid",)),
         ("x\\.com|twitter", "X", "x.com", ("auth_token",)), ("douyin", "抖音", "douyin.com", ("sessionid",)),
         ("xiaohongshu|xhslink|rednote", "小紅書", "xiaohongshu.com", ("web_session",)),
         ("tiktok", "TikTok", "tiktok.com", ("sessionid",)),
         ("bilibili|b23\\.tv", "Bilibili", "bilibili.com", ("SESSDATA",))]
DESKTOP_ONLY = re.compile(r"cookies\.txt|擴充功能|程式資料夾|Firefox|Edge|Chrome|瀏覽器")
CUR_URL = [""]


def site_of(url):
    for pat, name, dom, _ in SITES:
        if re.search(pat, url or "", re.I):
            return name, dom
    return "網站", ""


def logged_in(dom):
    """cookies.txt 裡有沒有這個網站真正的登入憑證（光是打開過網頁也會有其他 cookies）"""
    names = next((n for _, _, d, n in SITES if d == dom), ())
    try:
        for line in COOKIES.read_text(encoding="utf-8").splitlines():
            f = line.split("\t")
            if len(f) >= 7 and dom in f[0] and f[5] in names and f[6].strip():
                return True
    except OSError:
        pass
    return False


def cookie_state(dom):
    """cookies.txt 裡這個網站的登入憑證狀態：("none"|"ok"|"expired", 最晚到期時間或 0)"""
    names = next((n for _, _, d, n in SITES if d == dom), ())
    found, alive, last = False, False, 0
    try:
        for line in COOKIES.read_text(encoding="utf-8").splitlines():
            f = line.split("\t")
            if len(f) >= 7 and dom in f[0] and f[5] in names and f[6].strip():
                found = True
                try:
                    exp = int(float(f[4]))
                except ValueError:
                    exp = 0
                last = max(last, exp)
                if exp == 0 or exp > time.time():          # 0＝只在瀏覽器開著時有效（工作階段 cookie）
                    alive = True
    except OSError:
        pass
    return ("ok" if alive else "expired" if found else "none"), last


# 通常要登入才能看的網站（沒登入貼上網址時先提醒）
LOGIN_USUALLY = {"instagram.com", "facebook.com", "threads.", "x.com", "xiaohongshu.com"}


def login_hint(url):
    """依 cookies.txt 的狀態，說明這個網址的網站需不需要重新登入。回傳 (網站名, 狀態, 提示文字)"""
    name, dom = site_of(url)
    if not dom:
        return name, "", ""
    nas = os.environ.get("VT_PLATFORM") == "nas"
    state, exp = cookie_state(dom)
    if state == "expired":
        day = time.strftime("%Y-%m-%d", time.localtime(exp)) if exp else ""
        how = "請重新匯出 cookies.txt，到「⚙ 設定」上傳" if nas else f"請在選單「登入網站」重新登入 {name}"
        return name, state, f"{name} 的登入已在 {day} 過期，{how}後再試。"
    if state == "none" and dom in LOGIN_USUALLY:
        how = "請先到「⚙ 設定」上傳 cookies.txt" if nas else f"請先在選單「登入網站」登入 {name}"
        return name, state, f"{name} 通常要登入才能下載；還沒有登入的話，{how}。"
    return name, state, ""


SHORT_RE = re.compile(r"https?://(?:xhslink\.com|b23\.tv|bili2233\.cn|vm\.tiktok\.com|vt\.tiktok\.com|"
                      r"(?:www\.)?tiktok\.com/t/|instagr\.am|t\.co|fb\.me|m\.facebook\.com/share|"
                      r"(?:www\.)?facebook\.com/share/|lnkd\.in)/", re.I)


def expand_short(url):
    """短網址（小紅書、B 站、TikTok、X 等）還原成完整網址；失敗就用原本的網址"""
    if not SHORT_RE.match(url):
        return url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": sc.UA_MOBILE})
        with sc._opener().open(req, timeout=20) as r:
            final = r.geturl()
        if final and final != url and final.startswith("http") and not re.search(r"/(?:login|signin)\b", final):
            log(f"短網址已還原：{final[:120]}")
            return final
    except Exception as e:
        log(f"（短網址還原失敗，用原本的網址：{str(e)[:80]}）")
    return url


def phone_text(t):
    """電腦版的說明（cookies.txt、程式資料夾、Firefox…）改成手機版的做法"""
    if os.environ.get("VT_PLATFORM") == "nas":           # NAS 網頁版：cookies.txt 在「設定」上傳
        return (t.replace("按「安裝／更新下載引擎」", "在「⚙ 設定」按「更新下載引擎」")
                 .replace("「安裝／更新下載引擎」", "「⚙ 設定」裡的「更新下載引擎」")
                 .replace("放在程式資料夾", "在「⚙ 設定」上傳").replace("用 Firefox 登入 YouTube（程式會自動讀 Firefox 的登入狀態），", "")
                 .replace("Chrome／Edge 的登入狀態讀不到。", ""))
    t = t.replace("按「安裝／更新下載引擎」", "在選單按「更新下載引擎」").replace("「安裝／更新下載引擎」", "選單裡的「更新下載引擎」")
    if not DESKTOP_ONLY.search(t):
        return t
    parts = re.split(r"(?<=[。；！？）])", t)
    keep = "".join(p for p in parts if not DESKTOP_ONLY.search(p)).strip()
    keep = re.sub(r"[；，、]+(?=。|$)", "", keep).replace("；。", "。")
    if keep and keep[-1] not in "。！？）":
        keep += "。"
    name, dom = site_of(CUR_URL[0])
    logged = bool(dom) and logged_in(dom)
    tip = (f"你已經登入過 {name}，可能登入已過期：請在選單「登入網站」重新登入 {name} 後再試。" if logged
           else f"需要登入的話：在選單「登入網站」登入 {name} 後再試。")
    return (keep + ("\n" if keep else "") + tip).strip()


LOGIN_SHORTS = ("需要登入", "受眾限制（需登入）", "小紅書需要登入或完整網址")


def explain(msg):
    short, detail = sc.explain_error(msg)
    detail = phone_text(detail)
    if short in LOGIN_SHORTS and CUR_URL[0]:
        name, state, hint = login_hint(CUR_URL[0])
        if state == "ok":
            hint = f"{name} 的登入資料還沒到期，但網站可能已經讓它失效。請重新登入 {name}" + (
                "，再匯出新的 cookies.txt。" if os.environ.get("VT_PLATFORM") == "nas" else "後再試。")
        if hint and hint not in detail:
            detail = (detail + "\n" + hint).strip()
    return short, detail


# ─────────── yt-dlp ───────────
def ytdlp_cmd():
    return [sys.executable, os.environ["YTDLP"], "--js-runtimes",
            os.environ.get("JS_RUNTIMES") or "quickjs:" + os.environ.get("QJS", ""),
            "--remote-components", "ejs:github"]     # 不再加 --no-cache-dir：讓 yt-dlp 快取解題元件，啟動較快、離線也能用


def ytdlp_once(job, fmt, k, n, info_json=None, audio_m4a=False, no_imp=False):
    dest = Path(job["out"])
    url = job["url"]
    cmd = ytdlp_cmd() + [
        "--no-playlist", "--newline", "--no-colors", "--encoding", "utf-8",
        "--retries", "5", "--fragment-retries", "5", "--no-simulate", "--no-mtime",
        "--no-quiet", "--progress",      # --print 會自動變成安靜模式，沒有進度：打開
        "--print", "before_dl:@@TITLE %(title)s", "--print", "before_dl:@@DUR %(duration)s",
        "--print", "after_move:@@FILE %(filepath)s",
        "--ffmpeg-location", FFMPEG, "--trim-filenames", "120",
        "--concurrent-fragments", "4",   # 分段的影片（HLS／DASH）同時下載 4 段
        "-o", str(dest / "%(title)s.%(ext)s")]
    if fmt == "mp3":
        cmd += ["-x", "--audio-format", "mp3", "--audio-quality", f"{job.get('aq', '192')}K"]
        if re.search(r"youtube\.com|youtu\.be|bilibili\.com|b23\.tv", url, re.I):
            cmd += ["--ppa", "ExtractAudio:-af aresample=async=1:first_pts=0"]
        if audio_m4a:
            cmd += ["-f", "ba[ext=m4a]/ba/b"]
    else:
        vq = str(job.get("vq", "1080"))
        cmd += ["-f", "bestvideo+bestaudio/best" if not vq.isdigit()
                else f"bestvideo[height<={vq}]+bestaudio/best[height<={vq}]/best",
                "--merge-output-format", "mp4", "--remux-video", "mp4", "-S", "res,fps,vcodec:h264,acodec:m4a"]
    if COOKIES.is_file():
        cmd += ["--cookies", str(COOKIES)]
    cmd += ["--embed-metadata", "--embed-thumbnail", "--convert-thumbnails", "jpg"]
    if fmt == "mp3":
        cmd += ["--ppa", "ThumbnailsConvertor+ffmpeg_o:-c:v mjpeg -vf crop=\"'if(gt(ih,iw),iw,ih)':'if(gt(iw,ih),ih,iw)'\""]
    if re.search(r"tiktok\.com", url, re.I):
        if not no_imp:
            cmd += ["--impersonate", "chrome"]
        if fmt == "mp4":
            cmd[cmd.index("-f") + 1] = "b[format_note!*=watermark]/bv*[format_note!*=watermark]+ba/b"
    cmd += ["--load-info-json", info_json] if info_json else [url]
    status(f"下載 {fmt.upper()}…")
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    out_file, errs, jswarn, dur, last = None, [], None, None, 0
    for raw in p.stdout:
        if cancelled():
            p.kill()
            break
        line = raw.decode("utf-8", "replace").strip()
        if not line:
            continue
        if line.startswith("@@TITLE "):
            emit("title", v=line[8:].strip())
            continue
        if line.startswith("@@DUR "):
            try:
                dur = float(line[6:])
            except ValueError:
                pass
            continue
        if line.startswith("@@FILE "):
            out_file = line[7:].strip()
            continue
        m = re.search(r"\[download\]\s+([\d.]+)%(?:.*?at\s+(\S+))?(?:.*?ETA\s+(\S+))?", line)
        if m:
            if time.time() - last > 0.4:
                last = time.time()
                sp = m.group(2) or ""
                eta = m.group(3) or ""
                emit("progress", pct=(k + float(m.group(1)) / 100) / n,
                     speed=(sp.replace("iB", "B") if "Unknown" not in sp else "") +
                     (f" 剩 {eta}" if eta and "Unknown" not in eta else ""))
            continue
        if "[ExtractAudio]" in line:
            status("轉成 MP3…")
        elif "[Merger]" in line:
            status("合併影音…")
        low = line.lower()
        if "warning" in low and ("javascript runtime" in low or "js runtime" in low or "challenge solving failed" in low
                                 or "n challenge" in low or "signature solving failed" in low):
            jswarn = jswarn or line
        if line.startswith("ERROR") or "error:" in low:
            errs.append(line)
    rc = p.wait()
    if cancelled():
        raise KeyboardInterrupt
    if rc != 0 and not out_file:
        msg = errs[-1] if errs else f"代碼 {rc}"
        if jswarn and explain(msg)[0] in ("網站拒絕（403）", "沒有這個畫質", "網站改版", "影片不存在"):
            msg = jswarn
        raise RuntimeError(msg.replace("ERROR: ", "").replace("WARNING: ", ""))
    if rc != 0 and errs:
        log(f"（部分警告：{errs[-1][:200]}）")
    return out_file, dur


def media_length(path):
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=60)
        return float(r.stdout.strip())
    except Exception:
        return None


TRANSIENT = re.compile(r"http error 429|too many requests|timed out|timeout|connection reset|connection aborted|"
                       r"remote end closed|temporary failure|eof occurred|incomplete read|http error 50[0234]|"
                       r"unable to download (?:webpage|json)", re.I)
RETRY_WAITS = (10, 30)                       # 第 1、2 次重試前等待的秒數（最多共試 3 次）


def with_retry(fn, label=""):
    """網路暫時出問題（逾時、429、5xx）就等一下自動重試；登入、IP 被擋、影片不存在這類不會重試"""
    for i in range(len(RETRY_WAITS) + 1):
        try:
            return fn()
        except RuntimeError as e:
            msg = str(e)
            if i >= len(RETRY_WAITS) or not TRANSIENT.search(msg) or cancelled():
                raise
            if re.search(r"ip (?:address )?is blocked|blocked from accessing", msg, re.I):
                raise
            wait = RETRY_WAITS[i] * (3 if re.search(r"429|too many", msg, re.I) else 1)
            log(f"⚠ {label or '下載'}暫時失敗（{explain(msg)[0]}），{wait} 秒後自動重試（第 {i + 2} 次）…")
            for _ in range(wait):
                if cancelled():
                    raise KeyboardInterrupt
                time.sleep(1)


def hm(t):
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{int(t % 60):02d}"


def ytdlp_download(job, fmt, k, n):
    url = job["url"]
    try:
        out, dur = ytdlp_once(job, fmt, k, n)
    except RuntimeError as e:
        msg = str(e)
        if "impersonat" in msg.lower():
            out, dur = ytdlp_once(job, fmt, k, n, no_imp=True)
        elif re.search(r"bilibili\.com|b23\.tv", url, re.I) and re.search(r"HTTP Error (567|403|404|5\d\d)", msg):
            out, dur = bili_retry(job, fmt, k, n, e)
        else:
            raise
    if fmt == "mp3" and out and dur:
        got = media_length(out)
        if got and dur - got > max(5, dur * 0.01):
            log(f"⚠ MP3 長度 {hm(got)}，比影片 {hm(dur)} 短，改用另一個音訊來源重新下載…")
            Path(out).unlink(missing_ok=True)
            out, _ = ytdlp_once(job, fmt, k, n, audio_m4a=True)
    if fmt == "mp4" and out and Path(out).is_file():
        make_compatible(out)
    return out


BILI_HOSTS = ["upos-sz-mirrorcos.bilivideo.com", "upos-sz-mirrorali.bilivideo.com",
              "upos-sz-mirrorhw.bilivideo.com", "upos-hz-mirrorakam.akamaized.net"]


def bili_retry(job, fmt, k, n, err):
    log("⚠ B 站伺服器拒絕，改用其他 CDN 節點重試…")
    cmd = ytdlp_cmd() + ["-J", "--no-playlist", "--no-warnings"]
    if COOKIES.is_file():
        cmd += ["--cookies", str(COOKIES)]
    r = subprocess.run(cmd + [job["url"]], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        raise err
    info = json.loads(r.stdout)
    for host in BILI_HOSTS:
        path = HOME / f"bili_{os.getpid()}.json"
        path.write_text(json.dumps(sc.swap_hosts(info, host), ensure_ascii=False), encoding="utf-8")
        try:
            return ytdlp_once(job, fmt, k, n, info_json=str(path))
        except RuntimeError as e2:
            log(f"  ✘ {host}：{str(e2)[:80]}")
        finally:
            path.unlink(missing_ok=True)
    raise err


def encoder_ok(name):
    try:
        return subprocess.run([FFMPEG, "-hide_banner", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=320x240:d=0.2",
                               "-pix_fmt", "yuv420p", "-c:v", name, "-f", "null", "-"],
                              capture_output=True, timeout=30).returncode == 0
    except Exception:
        return False


def make_compatible(path):
    """不是 H.264／AAC 的影片轉成手機相簿和大部分播放器都能播的格式（優先用手機的硬體編碼）"""
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-of", "json", path],
                           capture_output=True, text=True, timeout=60)
        streams = json.loads(r.stdout or "{}").get("streams", [])
    except Exception:
        return
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    need_v = bool(v) and v.get("codec_name") != "h264"
    need_a = any(s.get("codec_type") == "audio" and s.get("codec_name") not in ("aac", "mp3") for s in streams)
    if not (need_v or need_a):
        return
    hw_name = os.environ.get("HW_ENC", "h264_mediacodec")       # 手機：mediacodec；NAS：h264_qsv
    hw = need_v and bool(hw_name) and encoder_ok(hw_name)
    status("轉成 H.264…" if need_v else "轉換音訊…")
    log(f"轉成相容格式（{'硬體編碼' if hw else 'CPU'}）：{Path(path).name}")
    if need_v:
        h = int(v.get("height") or 1080)
        br = "20M" if h > 1440 else "12M" if h > 1080 else "8M" if h > 720 else "4M"
        args = (["-c:v", hw_name, "-b:v", br, "-pix_fmt", "nv12" if "qsv" in hw_name else "yuv420p"] if hw else
                ["-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p"])
    else:
        args = ["-c:v", "copy"]
    args += ["-c:a", "aac", "-b:a", "192k"] if need_a else ["-c:a", "copy"]
    tmp = path + ".tmp.mp4"
    dur = media_length(path) or 0
    p = subprocess.Popen([FFMPEG, "-hide_banner", "-v", "error", "-y", "-i", path, "-map", "0:v:0?", "-map", "0:a?"]
                         + args + ["-movflags", "+faststart", "-progress", "pipe:1", "-nostats", tmp],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL, text=True)
    last = 0
    for line in p.stdout:
        if cancelled():
            p.kill()
            break
        if line.startswith("out_time_us=") and dur and time.time() - last > 0.5:
            last = time.time()
            try:
                emit("progress", pct=min(1, int(line.split("=")[1]) / 1e6 / dur), speed="轉檔中")
            except ValueError:
                pass
    err = p.stderr.read()
    if p.wait() == 0 and Path(tmp).is_file() and not cancelled():
        os.replace(tmp, path)
    else:
        Path(tmp).unlink(missing_ok=True)
        if hw and not cancelled():
            log("⚠ 硬體編碼失敗，改用 CPU 轉檔…")
            return make_compatible_cpu(path)
        log(f"⚠ 轉檔失敗，保留原始檔案：{err.strip()[-200:]}")


def make_compatible_cpu(path):
    global encoder_ok
    old = encoder_ok
    encoder_ok = lambda name: False  # noqa: E731
    try:
        make_compatible(path)
    finally:
        encoder_ok = old


# ─────────── 社群網站（Threads、IG、FB、X、抖音、小紅書、TikTok 圖文…） ───────────
REFS = {"threads": "https://www.threads.com/", "x": "https://x.com/", "xhs": "https://www.xiaohongshu.com/",
        "douyin": "https://www.douyin.com/", "tiktok_photo": "https://www.tiktok.com/", "fb": "https://www.facebook.com/"}


def social_download(job):
    status("解析中…")
    url = job["url"]
    user, code, title, media = sc.social_extract(url, log)
    pick = job.get("pick")
    if pick:                                   # 預覽時只勾選了其中幾個
        keep = {int(i) for i in pick}
        media = [m for i, m in enumerate(media) if i in keep]
        if not media:
            raise RuntimeError("勾選的照片或影片已經不在這篇貼文裡了，請重新預覽。")
        log(f"只下載勾選的 {len(media)} 個")
    download_media(job, user, code, title, media, sc.social_kind(url))


def douyin_from_web(job):
    """App 內建瀏覽器從抖音網頁介面拿到的作品資料（分享頁已經不附影片資料）"""
    item = job["browser"]["aweme"]
    media = sc._douyin_media(item)
    if not media:
        raise RuntimeError("這部抖音作品沒有可以下載的影片或圖片。")
    user = (item.get("author") or {}).get("nickname") or "抖音"
    code = str(item.get("aweme_id") or "douyin")
    download_media(job, user, code, sc.clean_title(item.get("desc") or ""), media, "douyin")


def download_media(job, user, code, title, media, site):
    emit("title", v=f"@{user}　" + (title or code))
    n = len(media)
    nv = sum(1 for m in media if m["kind"] == "video")
    log(f"{nv} 部影片、{n - nv} 張照片")
    dest = Path(job["out"])
    ref = REFS.get(site, "https://www.instagram.com/")
    if site == "direct":
        ref = {"facebook": "https://www.facebook.com/", "x": "https://x.com/"}.get(user, "https://www.instagram.com/")
    for j, m in enumerate(media):
        if cancelled():
            raise KeyboardInterrupt
        name = sc._safe(title)[:60].rstrip(" ._") if title else ""
        base = sc._safe((name or f"{user}_{code}") + (f"_{j + 1}" if n > 1 else ""))
        status(f"下載{'影片' if m['kind'] == 'video' else '照片'} {j + 1}/{n}")

        def prog(got, total, spd, j=j):
            emit("progress", pct=(j + (got / total if total else 0.5)) / n, speed=rate(got, total, spd))
        if m["kind"] == "photo":
            ext = (re.search(r"format=(\w+)", m["url"]) or re.search(r"\.(jpe?g|png|webp|heic)(?:\?|$)", m["url"]))
            ext = (ext.group(1) if ext else "jpg").replace("jpeg", "jpg")
            out = sc.unique_path(dest / f"{base}.{ext}")
            sc.fetch_media(m, out, ref, prog, cancelled)
        elif m.get("audio"):
            tv, ta = dest / f".{base}.v.tmp", dest / f".{base}.a.tmp"
            try:
                sc.fetch_file(m["url"], tv, ref, prog, cancelled)
                sc.fetch_file(m["audio"], ta, ref, None, cancelled)
                out = sc.unique_path(dest / f"{base}.mp4")
                status("合併影音…")
                r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(tv), "-i", str(ta), "-map", "0:v:0",
                                    "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", str(out)],
                                   capture_output=True, text=True, encoding="utf-8", errors="replace")
                if r.returncode != 0:
                    raise RuntimeError("影音合併失敗：" + r.stderr.strip()[-200:])
            finally:
                tv.unlink(missing_ok=True)
                ta.unlink(missing_ok=True)
        else:
            out = sc.unique_path(dest / f"{base}.mp4")
            sc.fetch_media(m, out, ref, prog, cancelled)
        if cancelled():
            raise KeyboardInterrupt
        if m["kind"] == "video":
            make_compatible(str(out))
        emit("file", path=str(out), kind=m["kind"])


# ─────────── 內建瀏覽器抓到的網址（App 用手機的瀏覽器元件打開貼文頁面後交給這裡） ───────────
def _strip_range(u):
    """Instagram／Facebook 的影片網址常帶 bytestart／byteend（只要一小段），拿掉就是完整檔案"""
    sp = urllib.parse.urlsplit(u)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(sp.query, keep_blank_values=True) if k not in ("bytestart", "byteend")]
    return urllib.parse.urlunsplit((sp.scheme, sp.netloc, sp.path, urllib.parse.urlencode(q), ""))


def http_get(url, dest, headers, prog=None):
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        got, t0, last = 0, time.time(), 0
        with open(dest, "wb") as f:
            while True:
                if cancelled():
                    raise KeyboardInterrupt
                b = r.read(1 << 18)
                if not b:
                    break
                f.write(b)
                got += len(b)
                if prog and time.time() - last > 0.4:
                    last = time.time()
                    prog(got, total, got / max(0.1, time.time() - t0))
    return dest


def probe(path):
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                           capture_output=True, text=True, timeout=60)
        js = json.loads(r.stdout or "{}")
    except Exception:
        return None
    st = js.get("streams") or []
    v = next((x for x in st if x.get("codec_type") == "video" and x.get("codec_name") not in ("mjpeg", "png")), None)
    a = next((x for x in st if x.get("codec_type") == "audio"), None)
    try:
        dur = float((js.get("format") or {}).get("duration") or 0)
    except ValueError:
        dur = 0
    return {"w": int(v.get("width") or 0) if v else 0, "h": int(v.get("height") or 0) if v else 0,
            "video": bool(v), "audio": bool(a), "dur": dur, "img": bool(st) and not v and not a}


def browser_download(job):
    if job["browser"].get("aweme"):
        douyin_from_web(job)
        return
    br = job["browser"]
    dest = Path(job["out"])
    title = (br.get("title") or "").strip()
    for junk in (" | TikTok", " - 抖音", " - 小红书", " • Instagram", " | Facebook", " on Threads", " / X"):
        title = title.replace(junk, "")
    title = sc.clean_title(title) if hasattr(sc, "clean_title") else title
    emit("title", v=title or job["url"])
    base = sc._safe(title)[:60].rstrip(" ._") or "video"
    ua = br.get("ua") or sc.UA_MOBILE

    def hdr(c):
        h = {"User-Agent": ua, "Referer": br.get("referer") or job["url"], "Accept": "*/*"}
        if c.get("cookie"):
            h["Cookie"] = c["cookie"]
        return h
    tmp = dest / ".browser"
    tmp.mkdir(parents=True, exist_ok=True)
    groups = [g for g in (br.get("groups") or []) if g]
    for gi, group in enumerate(groups):
        seen, cands = set(), []
        for c in group:
            u = _strip_range(c["url"])
            key = urllib.parse.urlsplit(u).path
            if key not in seen:
                seen.add(key)
                cands.append(dict(c, url=u))
        cands = cands[:6]
        status("下載影片…")
        got = []
        for i, c in enumerate(cands):
            if cancelled():
                raise KeyboardInterrupt
            if ".m3u8" in c["url"]:
                out = tmp / f"c{gi}_{i}.mp4"
                h = hdr(c)
                r = subprocess.run([FFMPEG, "-v", "error", "-y", "-user_agent", h["User-Agent"], "-headers",
                                    "".join(f"{k}: {v}\r\n" for k, v in h.items() if k != "User-Agent"),
                                    "-i", c["url"], "-c", "copy", str(out)], capture_output=True, text=True)
                if r.returncode != 0:
                    log(f"  ✘ 串流：{r.stderr.strip()[-120:]}")
                    continue
            else:
                out = tmp / f"c{gi}_{i}.bin"
                try:
                    http_get(c["url"], out, hdr(c), lambda a, b, sp, i=i: emit(
                        "progress", pct=(i + (a / b if b else 0.5)) / len(cands), speed=rate(a, b, sp)))
                except KeyboardInterrupt:
                    raise
                except Exception as e:
                    log(f"  ✘ 候選 {i + 1}：{str(e)[:100]}")
                    continue
            info = probe(out)
            if info and (info["video"] or info["audio"]):
                got.append((out, info))
        vids = [g for g in got if g[1]["video"]]
        if not vids:
            continue
        best_path, best = max(vids, key=lambda g: (g[1]["w"] * g[1]["h"], g[1]["audio"], g[1]["dur"]))
        final = sc.unique_path(dest / f"{base}.mp4")
        if not best["audio"]:
            auds = [g for g in got if g[1]["audio"] and not g[1]["video"]]
            if auds:
                ap = min(auds, key=lambda g: abs(g[1]["dur"] - best["dur"]))[0]
                status("合併影音…")
                r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(best_path), "-i", str(ap), "-map", "0:v:0",
                                    "-map", "1:a:0", "-c", "copy", "-movflags", "+faststart", str(final)],
                                   capture_output=True, text=True)
                if r.returncode != 0:
                    raise RuntimeError("影音合併失敗：" + r.stderr.strip()[-200:])
            else:
                log("⚠ 只抓到畫面，沒有找到聲音")
                os.replace(best_path, final)
        else:
            r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(best_path), "-c", "copy", "-map", "0",
                                "-movflags", "+faststart", str(final)], capture_output=True, text=True)
            if r.returncode != 0:
                os.replace(best_path, final)
        shutil.rmtree(tmp, ignore_errors=True)
        make_compatible(str(final))
        emit("file", path=str(final), kind="video")
        return
    if groups:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("內建瀏覽器找到影片網址，但下載不下來（網站拒絕或影片已失效）")
    imgs = []
    for u in br.get("images") or []:
        if u not in imgs:
            imgs.append(u)
    n = 0
    for i, u in enumerate(imgs[:30]):
        if cancelled():
            raise KeyboardInterrupt
        out = tmp / f"img{i}"
        try:
            http_get(u, out, hdr({"cookie": br.get("img_cookie", "")}))
        except Exception as e:
            log(f"  ✘ 照片 {i + 1}：{str(e)[:100]}")
            continue
        info = probe(out)
        if not info or (info["w"] and info["w"] < 400 and info["h"] < 400) or out.stat().st_size < 15000:
            continue
        head = out.read_bytes()[:16]
        ext = "png" if head.startswith(b"\x89PNG") else "webp" if head[8:12] == b"WEBP" else "jpg"
        n += 1
        final = sc.unique_path(dest / f"{base}_{n}.{ext}")
        os.replace(out, final)
        emit("file", path=str(final), kind="photo")
    shutil.rmtree(tmp, ignore_errors=True)
    if not n:
        raise RuntimeError("內建瀏覽器也找不到影片或照片" + ("（網站要求登入）" if br.get("login") else ""))


def douyin_ytdlp(job):
    url = sc.clean_url(job["url"])
    if "v.douyin.com" in url:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": sc.UA_MOBILE})
            with sc._opener().open(req, timeout=30) as r:
                m = re.search(r"/(?:video|note)/(\d+)", r.geturl())
            if m:
                url = f"https://www.douyin.com/video/{m.group(1)}"
        except Exception:
            pass
    return ytdlp_download(dict(job, url=url), "mp4", 0, 1)


def gdl_available():
    """gallery-dl 有裝才會用（NAS 的 Docker 映像會裝；手機／電腦版沒裝就自動略過）"""
    import importlib.util
    return importlib.util.find_spec("gallery_dl") is not None


# Instagram 限時動態（整個帳號）、精選、頭像：交給 gallery-dl（需要登入的會用 cookies.txt）
IG_GDL_RE = re.compile(r"https?://(?:www\.)?instagram\.com/(?:stories/(?!highlights/)[A-Za-z0-9_.]+/?(?:\?.*)?$|"
                       r"[A-Za-z0-9_.]+/(?:avatar|highlights)/?(?:\?.*)?$)", re.I)
IG_GDL_NAME = {"avatar": "頭像", "highlights": "精選", "stories": "限時動態"}


def ig_gdl_kind(url):
    m = IG_GDL_RE.match(url)
    if not m:
        return ""
    return "stories" if "/stories/" in url.lower() else ("avatar" if "/avatar" in url.lower() else "highlights")


GDL_SITES = re.compile(r"instagram\.com|facebook\.com|fb\.watch|x\.com|twitter\.com|bilibili\.com|tiktok\.com", re.I)
# 沒有影片時的錯誤（圖文貼文）：yt-dlp 或內建流程讀不到影片，gallery-dl 可能抓得到圖片
NO_VIDEO = re.compile(r"no video|there is no video|no video formats|找不到影片|沒有影片|沒有圖片或影片|"
                      r"unable to extract|no media", re.I)
# 個人主頁（不是單一貼文）：用 gallery-dl 下載最近的貼文
PROFILE_RE = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(?!(?:i|home|search|explore|hashtag|share)\b)"
                        r"[A-Za-z0-9_]{1,15}/?(?:media|with_replies)?/?(?:[?#].*)?$", re.I)
GDL_PROFILE_LIMIT = 30


def gdl_download(job, limit=None):
    """yt-dlp 不支援的網址（一般網站的圖片、相簿）改用 gallery-dl 下載。
    只處理網站本身允許下載的內容；不會用來繞過網站的 IP 限制或登入限制。"""
    dest = Path(job["out"])
    dest.mkdir(parents=True, exist_ok=True)
    before = {p for p in dest.rglob("*") if p.is_file()}
    cmd = [sys.executable, "-m", "gallery_dl", "-D", str(dest), "--no-mtime"]
    if COOKIES.is_file():
        cmd += ["-C", str(COOKIES)]
    if limit:
        cmd += ["--range", f"1-{limit}"]
    cmd.append(job["url"])
    log("改用 gallery-dl 下載…" + (f"（最近 {limit} 筆）" if limit else ""))
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    tail = []
    for line in p.stdout:
        if cancelled():
            p.kill()
            raise KeyboardInterrupt
        line = line.rstrip()
        if line:
            tail = (tail + [line])[-8:]
            if not line.startswith("#"):             # 「# 路徑」是已經下載過、略過的檔案
                log(line[:200])
    rc = p.wait()
    new = sorted((x for x in dest.rglob("*") if x.is_file() and x not in before), key=lambda x: x.name)
    if rc != 0 and not new:
        raise RuntimeError("gallery-dl 下載失敗：" + (tail[-1] if tail else f"代碼 {rc}"))
    for x in new:
        kind = "video" if x.suffix.lower() in (".mp4", ".mov", ".webm", ".mkv", ".m4v") else "photo"
        emit("file", path=str(x), kind=kind)
    if not new:
        log("gallery-dl 完成，但沒有新檔案（可能已經下載過）。")


def run_job(job):
    if job.get("tool"):                     # 手機上的影片工具（壓縮、轉 MP3、剪輯、合併）
        import tools
        tools.run(job, sys.modules[__name__])
        return
    job["url"] = sc.clean_url(expand_short(job["url"].strip()))
    CUR_URL[0] = job["url"]
    name, state, hint = login_hint(job["url"])
    if state == "expired":
        log("⚠ " + hint)
    if job.get("browser"):
        Path(job["out"]).mkdir(parents=True, exist_ok=True)
        browser_download(job)
        return
    Path(job["out"]).mkdir(parents=True, exist_ok=True)
    k = ig_gdl_kind(job["url"])
    if k:
        if not gdl_available():
            raise RuntimeError(f"下載 Instagram {IG_GDL_NAME[k]}需要 gallery-dl，請先更新下載引擎（NAS 請更新程式）。")
        emit("title", v=f"Instagram {IG_GDL_NAME[k]}：" + job["url"].rstrip("/").split("/")[-1 if k == "stories" else -2])
        gdl_download(job)
        return
    if PROFILE_RE.match(job["url"]) and gdl_available():
        gdl_download(job, GDL_PROFILE_LIMIT)
        return
    if sc.social_kind(job["url"]) and sc.social_kind(job["url"]) != "ig_profile":
        try:
            with_retry(lambda: social_download(job), "讀取貼文")
        except RuntimeError as e:
            if cancelled():
                raise
            if "DOUYIN_SHARE_FAIL" in str(e):
                log("⚠ 抖音分享頁讀不到，改用下載引擎再試…")
                out = douyin_ytdlp(job)
                if out:
                    emit("file", path=out, kind="video")
            elif gdl_available() and GDL_SITES.search(job["url"]) and NO_VIDEO.search(str(e)):
                log("⚠ 內建流程讀不到內容，改用 gallery-dl 再試…")
                gdl_download(job)
            else:
                raise
        return
    fmts = ["mp3", "mp4"] if job["fmt"] == "both" else [job["fmt"]]
    for k, f in enumerate(fmts):
        try:
            out = with_retry(lambda: ytdlp_download(job, f, k, len(fmts)))
        except RuntimeError as e:
            if gdl_available() and (re.search(r"unsupported url|no suitable extractor", str(e), re.I) or
                                    (GDL_SITES.search(job["url"]) and NO_VIDEO.search(str(e)))):
                gdl_download(job)
                return
            if f != "mp3" or explain(str(e))[0] != "影片沒有聲音":
                raise
            if "mp4" in fmts:
                log("⚠ 影片沒有聲音，略過 MP3。")
                continue
            log("⚠ 影片沒有聲音，無法轉成 MP3，改下載 MP4。")
            f, out = "mp4", ytdlp_download(job, "mp4", k, len(fmts))
        if out:
            emit("file", path=out, kind="audio" if f == "mp3" else "video")


def expand(url):
    """播放清單／頻道 → 每部影片的網址（最多 500 部）"""
    cmd = ytdlp_cmd() + ["--flat-playlist", "-J", "--playlist-end", "500", "--no-warnings"]
    if COOKIES.is_file():
        cmd += ["--cookies", str(COOKIES)]
    r = subprocess.run(cmd + [url], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        emit("error", short=explain(r.stderr)[0], detail=explain(r.stderr)[1], raw=r.stderr.strip()[-400:])
        return
    info = json.loads(r.stdout)
    items = []
    for e in info.get("entries") or []:
        u = e.get("url") or e.get("webpage_url")
        if u and not u.startswith("http"):
            u = f"https://www.youtube.com/watch?v={e.get('id')}"
        if u:
            items.append({"url": u, "title": e.get("title") or u})
    emit("playlist", title=info.get("title") or "", items=items)


def channel(url, limit=20):
    """訂閱用：頻道／播放清單最近的影片（新的在前面）"""
    try:
        url = sc.sub_url(sc.clean_url(url))
        m = sc.IG_PROFILE_RE.match(url)
        if m and m.group(1).lower() not in sc.IG_NOT_USER:
            user, codes = sc.ig_profile_posts(m.group(1), None)
            emit("channel", name="@" + user,
                 items=[{"id": c, "url": f"https://www.instagram.com/p/{c}/", "title": c} for c in codes[:limit]])
            return
        cmd = ytdlp_cmd() + ["--flat-playlist", "-J", "--playlist-end", str(limit), "--no-warnings"]
        if COOKIES.is_file():
            cmd += ["--cookies", str(COOKIES)]
        r = subprocess.run(cmd + [url], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=300)
        if r.returncode != 0 or not r.stdout.strip():
            raise RuntimeError((r.stderr.strip().splitlines() or ["讀取失敗"])[-1])
        info = json.loads(r.stdout)
        items = []
        for e in info.get("entries") or []:
            u = e.get("url") or e.get("webpage_url")
            if u and not u.startswith("http"):
                u = f"https://www.youtube.com/watch?v={e.get('id')}"
            if u and e.get("id"):
                items.append({"id": str(e["id"]), "url": u, "title": e.get("title") or u})
        if not items:
            raise RuntimeError("這個網址裡沒有影片清單（請貼頻道或播放清單的網址）。")
        emit("channel", name=info.get("channel") or info.get("uploader") or info.get("title") or "", items=items)
    except Exception as e:
        short, detail = explain(str(e))
        emit("error", short=short, detail=detail, raw=str(e)[:400])


def siteinfo(urls):
    """貼上網址時先辨識網站與登入狀態，下載前就知道有沒有問題"""
    out = []
    for u in urls[:50]:
        u = sc.clean_url(u)
        name, state, hint = login_hint(u)
        note = hint
        k = ig_gdl_kind(u)
        if k:
            note = (note + "\n" if note else "") + f"Instagram {IG_GDL_NAME[k]}：會用 gallery-dl 下載" + (
                "（要登入才能看）" if k != "avatar" else "")
        if PROFILE_RE.match(u):
            note = (note + "\n" if note else "") + f"這是 X 的個人主頁：會用 gallery-dl 下載最近 {GDL_PROFILE_LIMIT} 筆貼文。"
        out.append({"url": u, "site": name, "login": state, "note": note, "short": bool(SHORT_RE.match(u))})
    emit("siteinfo", items=out)


PREVIEW_DIR = Path(os.environ.get("VT_PREVIEW") or (HOME / "preview"))
NO_PREVIEW = "這個網址不能預覽（只有 Instagram、Threads、Facebook、X、抖音、小紅書、TikTok 圖文這類貼文可以），直接按下載就好。"


def preview(url):
    """先列出貼文裡的照片／影片和縮圖（不下載本體），讓使用者勾選要哪幾個"""
    import hashlib
    from concurrent.futures import ThreadPoolExecutor
    url = sc.clean_url(expand_short(url.strip()))
    CUR_URL[0] = url
    kind = sc.social_kind(url)
    if not kind or kind == "ig_profile" or ig_gdl_kind(url):
        emit("preview", ok=False, url=url, msg=NO_PREVIEW)
        return
    try:
        user, code, title, media = sc.social_extract(url, log)
    except Exception as e:
        short, detail = explain(str(e))
        emit("preview", ok=False, url=url, msg=f"{short}：{detail}")
        return
    # 一小時前的預覽縮圖清掉
    PREVIEW_DIR.mkdir(parents=True, exist_ok=True)
    for d in PREVIEW_DIR.iterdir():
        try:
            if time.time() - d.stat().st_mtime > 3600:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
    key = hashlib.md5(url.encode()).hexdigest()[:12]
    dest = PREVIEW_DIR / key
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    ref = REFS.get(kind, "https://www.instagram.com/")

    def thumb(i_m):
        i, m = i_m
        src = m["url"] if m["kind"] == "photo" else m.get("thumb")
        if not src:
            return ""
        raw, png = dest / f"{i}.raw", dest / f"{i}.png"
        try:
            sc.fetch_file(src, raw, ref, None, lambda: False, parts=1)
            r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(raw), "-frames:v", "1",
                                "-vf", "scale=240:240:force_original_aspect_ratio=decrease", str(png)],
                               capture_output=True, timeout=60)
            return png.name if r.returncode == 0 and png.is_file() else ""
        except Exception:
            return ""
        finally:
            raw.unlink(missing_ok=True)
    with ThreadPoolExecutor(4) as ex:
        thumbs = list(ex.map(thumb, list(enumerate(media))[:60]))
    items = [{"i": i, "kind": m["kind"], "thumb": thumbs[i] if i < len(thumbs) else "", "w": m.get("w"), "h": m.get("h")}
             for i, m in enumerate(media)]
    emit("preview", ok=True, url=url, user=user, code=code, title=title or "", site=kind, key=key, dir=str(dest), items=items)


def selftest(site, url):
    """用 yt-dlp 只讀取資訊（不下載），看這個網站現在還能不能解析。沒有網址或解析失敗都會回報原因"""
    t0 = time.time()
    CUR_URL[0] = url
    cmd = ytdlp_cmd() + ["-J", "--no-playlist", "--no-warnings", "--skip-download"]
    if COOKIES.is_file():
        cmd += ["--cookies", str(COOKIES)]
    if re.search(r"tiktok\.com", url, re.I):
        cmd += ["--impersonate", "chrome"]
    try:
        r = subprocess.run(cmd + [url], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
        if r.returncode == 0 and r.stdout.strip():
            info = json.loads(r.stdout)
            emit("selftest", site=site, ok=True, title=(info.get("title") or "")[:60], secs=round(time.time() - t0, 1))
            return
        raw = (r.stderr.strip().splitlines() or ["讀取失敗"])[-1]
    except subprocess.TimeoutExpired:
        raw = "timed out"
    except Exception as e:
        raw = str(e)
    short, detail = explain(raw)
    if short == "未知錯誤" and gdl_available() and GDL_SITES.search(url):
        short = "yt-dlp 讀不到（可改用 gallery-dl）"
    emit("selftest", site=site, ok=False, short=short, detail=detail[:300], raw=raw[:200], secs=round(time.time() - t0, 1))


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "preview":
        preview(sys.argv[2])
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "siteinfo":
        siteinfo(sys.argv[2:])
        return
    if len(sys.argv) >= 4 and sys.argv[1] == "selftest":
        selftest(sys.argv[2], sys.argv[3])
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "channel":
        channel(sys.argv[2])
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "classify":
        u = sc.clean_url(sys.argv[2])
        kind = sc.social_kind(u)
        emit("classify", url=u, social=kind or "", playlist=bool(sc.is_playlist(u)),
             channel=bool(sc.YT_CHANNEL_RE.match(u)))
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "expand":
        expand(sys.argv[2])
        return
    if len(sys.argv) >= 3 and sys.argv[1] == "account":
        account(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "")
        return
    job = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    try:
        run_job(job)
        emit("done")
    except KeyboardInterrupt:
        emit("cancelled")
    except Exception as e:
        if job.get("tool") in ("upload", "glogin"):
            emit("error", short="上傳失敗" if job["tool"] == "upload" else "登入失敗", detail=str(e)[:1500],
                 raw=str(e).strip()[:500])
            return
        short, detail = explain(str(e))
        emit("error", short=short, detail=detail, raw=str(e).strip()[:500])


def account(action, arg):
    """上傳帳號：status（狀態）、set_client 檔案（Google 憑證檔）、google_logout"""
    import uploaders as up
    try:
        if action == "set_client":
            up.set_google_client(arg)
            emit("ok", v="已設定 Google 憑證檔")
        elif action == "playlists":
            emit("playlists", items=[t for t, _ in up.youtube_playlists()])
            return
        elif action == "google_logout":
            up.google_logout()
            emit("ok", v="已登出 Google")
        g = {"client": bool(up.google_client()), "yt": up.google_logged_in("yt"),
             "drive": up.google_logged_in("drive"), "channel": ""}
        if g["yt"] and action == "status":
            try:
                g["channel"] = up.google_account()[0] or ""
            except Exception:
                pass
        b = ""
        if up.bili_logged_in():
            try:
                b = up.bili_user() or "（登入已過期）"
            except Exception:
                b = "已登入"
        emit("account", google=g, bili=b)
    except Exception as e:
        emit("error", short="設定失敗", detail=str(e), raw=str(e))


if __name__ == "__main__":
    main()
