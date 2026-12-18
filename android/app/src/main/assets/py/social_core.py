"""手機版：由電腦版 download_tab.py 自動產生，請勿手動修改。"""
"""
奇奇828 影片工具 — 下載分頁 (download_tab.py)

用 yt-dlp 下載 YouTube（含播放清單）、Bilibili 等網站的影片或 MP3。
yt-dlp 第一次使用時從官方 GitHub 下載到程式資料夾；轉檔使用程式內建的 ffmpeg。
"""

import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import video_tool as vt
try:
    import zh_convert
except Exception:
    zh_convert = None

IS_WIN = os.name == "nt"
EXE = ".exe" if IS_WIN else ""
YTDLP_URLS = [f"https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp{EXE if IS_WIN else '_linux'}"]
DENO_URLS = ["https://github.com/denoland/deno/releases/latest/download/deno-x86_64-pc-windows-msvc.zip"]
YT_ENV = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
URL_RE = re.compile(r"https?://[^\s\"'<>]+")
WATCH_SITES = ("youtube.com", "youtu.be", "bilibili.com", "b23.tv", "threads.net", "threads.com",
               "instagram.com", "x.com/", "twitter.com", "facebook.com", "fb.watch", "xiaohongshu.com", "xhslink.com",
               "douyin.com", "tiktok.com", "rednote.com")
RATES = ["不限", "0.5", "1", "2", "5", "10", "20"]
LIMIT = {"bps": 0}            # 每個下載的速度上限（位元組／秒），0＝不限
FORMATS = {"MP3（音樂）": "mp3", "MP4（影片）": "mp4", "兩者都要": "both"}
AUDIO_Q = ["320", "256", "192", "128"]
VIDEO_Q = ["最高", "2160", "1440", "1080", "720", "480", "360"]
SUB_LANGS = {"中文（自動轉繁體）": "zh-Hant,zh-TW,zh-HK,zh-Hans,zh-CN,zh.*", "英文": "en.*",
             "中文＋英文": "zh-Hant,zh-TW,zh-HK,zh-Hans,zh-CN,zh.*,en.*", "日文": "ja.*", "韓文": "ko.*",
             "全部語言": "all,-live_chat"}
ST_COLORS = {"done": "#2e7d32", "fail": "#c62828", "run": "#2f6fdb", "cancel": "#6b7280", "wait": "#6b7280"}


def ytdlp_path():
    return vt._app_dir() / f"yt-dlp{EXE}"


def deno_path():
    return vt._app_dir() / f"deno{EXE}"


def ffmpeg_dir():
    p = Path(vt.FFMPEG)
    if not p.is_absolute():
        w = shutil.which(vt.FFMPEG)
        p = Path(w) if w else p
    return p.parent


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, env=YT_ENV, **vt.NOWIN, **kw)


def clean_url(url):
    url = url.strip().rstrip(".,;)")
    m = re.match(r"https?://(?:www\.|m\.)?instagram\.com/(?:[\w.]+/)?(p|reels?|tv)/([\w-]+)", url)
    if m:       # 分享連結後面的追蹤參數（igsh、fqnt…）拿掉
        return f"https://www.instagram.com/{'reel' if m.group(1).startswith('reel') else m.group(1)}/{m.group(2)}/"
    m = re.search(r"(?:youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})", url)
    if m and ("list=" not in url or re.search(r"[?&]list=(?:RD|UL)", url)):
        return f"https://www.youtube.com/watch?v={m.group(1)}"
    # 抖音：精選、搜尋、個人頁上點開的影片網址是 ?modal_id=…，下載引擎只認 /video/ID
    if re.search(r"(?:^|\.)(?:douyin|iesdouyin)\.com/", url):
        m = (re.search(r"[?&](?:modal_id|vid|aweme_id|item_id)=(\d{8,})", url) or
             re.search(r"/(?:video|note|share/video|share/note)/(\d{8,})", url))
        if m:
            kind = "note" if re.search(r"/(?:share/)?note/", url) else "video"
            return f"https://www.douyin.com/{kind}/{m.group(1)}"
    # TikTok 網址後面的追蹤參數去掉
    m = re.match(r"(https?://(?:www\.)?tiktok\.com/@[\w.-]+/(?:video|photo)/\d+)", url)
    if m:
        return m.group(1)
    return url


YT_CHANNEL_RE = re.compile(r"https?://(?:www\.|m\.)?youtube\.com/(?:@[^/?#]+|channel/[^/?#]+|c/[^/?#]+|user/[^/?#]+)"
                           r"(?:/(?:videos|shorts|streams|featured|playlists)?)?/?(?:[?#].*)?$", re.I)


def is_playlist(url):
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        if "v" in q and q.get("list", [""])[0].startswith(("RD", "UL")):
            return False            # 「合輯」自動播放清單（無限長）→ 只下載這一部
        return "list" in q or "/playlist" in url or bool(YT_CHANNEL_RE.match(url))
    except Exception:
        return False


def firefox_profile():
    """這台電腦有沒有 Firefox 的使用者資料（有的話 yt-dlp 可以讀它的 cookies）"""
    base = Path(os.environ.get("APPDATA", "")) / "Mozilla" / "Firefox" / "Profiles" if IS_WIN \
        else Path.home() / ".mozilla" / "firefox"
    try:
        return any(base.glob("*/cookies.sqlite"))
    except OSError:
        return False


# ───────────── Threads（脆）影片、照片下載 ─────────────
THREADS_RE = re.compile(r"https?://(?:www\.)?threads\.(?:net|com)/(?:@([\w.]+)/)?(?:post|t)/([A-Za-z0-9_-]+)")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")


def is_threads(url):
    return bool(THREADS_RE.search(url))


def _unescape(s):
    s = re.sub(r"&#[xX]([0-9a-fA-F]+);", lambda m: chr(int(m.group(1), 16)), s)
    s = re.sub(r"&#(\d+);", lambda m: chr(int(m.group(1))), s)
    for a, b in (("&amp;", "&"), ("&quot;", '"'), ("&#039;", "'"), ("&#x27;", "'"), ("&lt;", "<"), ("&gt;", ">")):
        s = s.replace(a, b)
    return s


def _opener():
    import http.cookiejar
    jar = http.cookiejar.MozillaCookieJar()
    ck = vt._app_dir() / "cookies.txt"
    if ck.is_file():
        try:
            jar.load(str(ck), ignore_discard=True, ignore_expires=True)
        except Exception:
            pass
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar),
                                       urllib.request.HTTPSHandler(context=ssl.create_default_context()))


UA_MOBILE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1")
UA_ANDROID = ("Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0.0.0 Mobile Safari/537.36")
UA_BOT = "facebookexternalhit/1.1 (+http://www.facebook.com/externalhit_uatext.php)"


def _get(url, referer=None, timeout=30, ua=None):
    h = {"User-Agent": ua or UA, "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
         "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8", "Sec-Fetch-Mode": "navigate"}
    if referer:
        h["Referer"] = referer
    with _opener().open(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def _best_image(m):
    cands = ((m.get("image_versions2") or {}).get("candidates")) or []
    cands = [c for c in cands if c.get("url")]
    if not cands:
        return None
    c = max(cands, key=lambda c: (c.get("width") or 0) * (c.get("height") or 0))
    return dict(kind="photo", url=c["url"], w=c.get("width"), h=c.get("height"))


def _dash_best(manifest):
    """從 DASH 清單挑最高畫質的影像與聲音（通常比一般影片網址畫質更高）"""
    reps = re.findall(r"<Representation\b([^>]*)>(.*?)</Representation>", manifest, re.S)
    vids, auds = [], []
    for attrs, body in reps:
        u = re.search(r"<BaseURL>(.*?)</BaseURL>", body, re.S)
        if not u:
            continue
        url = _unescape(u.group(1).strip())
        bw = int((re.search(r'bandwidth="(\d+)"', attrs) or [0, 0])[1])
        h = int((re.search(r'height="(\d+)"', attrs) or [0, 0])[1])
        w = int((re.search(r'width="(\d+)"', attrs) or [0, 0])[1])
        mime = (re.search(r'mimeType="([^"]+)"', attrs) or [0, ""])[1]
        if "audio" in mime or (not h and "audio" in attrs):
            auds.append((bw, url))
        else:
            vids.append((h * w, bw, url, w, h))
    if not vids:
        return None
    v = max(vids)
    return dict(video=v[2], audio=max(auds)[1] if auds else None, w=v[3], h=v[4])


def _media_of(post):
    """一則貼文（或輪播裡的一項）→ 媒體清單"""
    out = []
    items = post.get("carousel_media") or [post]
    for m in items:
        if not isinstance(m, dict):
            continue
        vv = [v for v in (m.get("video_versions") or []) if v.get("url")]
        if vv:
            best = max(vv, key=lambda v: (v.get("width") or 0) * (v.get("height") or 0))
            d = dict(kind="video", url=best["url"], w=best.get("width"), h=best.get("height"))
            if m.get("video_dash_manifest"):
                dash = _dash_best(m["video_dash_manifest"])
                if dash and dash["audio"] and (dash["w"] or 0) * (dash["h"] or 0) > (d["w"] or 0) * (d["h"] or 0):
                    d.update(url=dash["video"], audio=dash["audio"], w=dash["w"], h=dash["h"])
            cover = _best_image(m)                    # 影片封面（預覽挑選時顯示縮圖用）
            if cover:
                d["thumb"] = cover["url"]
            out.append(d)
        else:
            img = _best_image(m)
            if img:
                out.append(img)
    return out


def threads_extract(url, log=None):
    """解析 Threads 貼文，回傳 (使用者, 貼文代碼, 標題文字, [媒體…])"""
    m = THREADS_RE.search(url)
    user, code = m.group(1) or "threads", m.group(2)
    page = url.split("?")[0].replace("threads.net", "threads.com")
    media, text, html, errs = [], "", "", []
    # 依序嘗試：電腦版 → 手機版 → 舊網域 threads.net；Threads 常改版或偶爾擋特定瀏覽器
    tries = [(page, UA), (page, UA_MOBILE), (page.replace("threads.com", "threads.net"), UA),
             (page, UA_BOT)]
    for k, (pg, ua) in enumerate(tries):
        try:
            h = _get(pg, ua=ua)
        except Exception as e:
            errs.append(f"{pg}：{e}")
            continue
        html = html if len(html) > len(h) and not media else h
        post = _threads_post(h, code)
        if post:
            media = _media_of(post)
            cap = post.get("caption") or {}
            text = (cap.get("text") if isinstance(cap, dict) else "") or ""
            user = ((post.get("user") or {}).get("username")) or user
        if media:
            if k and log:
                log(f"（第 {k + 1} 種方式成功取得）")
            break
        time.sleep(0.6)
    if not media:
        # 備援：嵌入頁面（不需要登入，但畫質可能較低）
        try:
            emb = _get(page.rstrip("/") + "/embed", referer=page)
            for src in re.findall(r'<source[^>]+src="([^"]+)"', emb):
                media.append(dict(kind="video", url=_unescape(src), w=None, h=None))
            for src in re.findall(r'<img[^>]+src="(https://[^"]*(?:cdninstagram|fbcdn)[^"]+)"', emb):
                u = _unescape(src)
                if "s150x150" not in u and "profile" not in u and all(x["url"] != u for x in media):
                    media.append(dict(kind="photo", url=u, w=None, h=None))
            if media and log:
                log("（使用嵌入頁面取得，畫質可能不是最高）")
        except Exception:
            pass
    if not media:
        dbg = None
        for d in (vt._app_dir(), Path(os.environ.get("TEMP", "/tmp"))):
            try:
                dbg = d / f"threads_debug_{code}.html"
                dbg.write_text(html or "\n".join(errs), encoding="utf-8")
                break
            except OSError:
                dbg = None
        if errs and not html:
            raise RuntimeError("連不上 Threads：" + errs[-1])
        raise RuntimeError("找不到影片或照片（可能是私人帳號、需要登入，或 Threads 網頁改版）。"
                           + (f"\n網頁已存到 {dbg}，可以傳給開發者檢查。" if dbg else "")
                           + "\n需要登入的貼文：把瀏覽器匯出的 cookies.txt 放在程式資料夾。")
    return user, code, text.strip().splitlines()[0][:60] if text.strip() else "", media


def _threads_post(html, code):
    posts = []
    for blob in re.findall(r'<script[^>]*type="application/json"[^>]*>(.*?)</script>', html, re.S):
        if "image_versions2" not in blob and "video_versions" not in blob:
            continue
        try:
            data = json.loads(blob)
        except ValueError:
            continue
        for d in _walk(data):
            if ("image_versions2" in d or "video_versions" in d or "carousel_media" in d) and "code" in d:
                posts.append(d)
    return next((p for p in posts if p.get("code") == code), None) or (posts[0] if posts else None)


def fetch_media(m, dest, referer, progress=None, cancel=lambda: False):
    """先下載最好的網址（原圖／無浮水印），失敗再用備用網址"""
    try:
        return fetch_file(m["url"], dest, referer, progress, cancel)
    except Exception:
        if cancel() or not m.get("alt") or m["alt"] == m["url"]:
            raise
        return fetch_file(m["alt"], dest, referer, progress, cancel)


def fetch_file(url, dest, referer, progress=None, cancel=lambda: False, parts=6):
    """下載檔案。大檔案（8 MB 以上）而且伺服器支援分段時，開多條連線一起下載（抖音、小紅書等
    CDN 常會限制每條連線的速度，分段下載可以快好幾倍）"""
    ua = UA_ANDROID if re.search(r"snssdk\.com|douyinpic|iesdouyin|amemv\.com|douyin\.com/aweme", url) else UA
    hdr = {"User-Agent": ua, "Referer": referer}
    req = urllib.request.Request(url, headers=hdr)
    with _opener().open(req, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or 0)
        ranges = (r.headers.get("Accept-Ranges") or "").lower() == "bytes"
        final = r.geturl()
        if not (ranges and total >= 8 << 20 and parts > 1 and not LIMIT["bps"]):
            return _fetch_single(r, dest, total, progress, cancel)
    try:
        return _fetch_parts(final, hdr, dest, total, parts, progress, cancel)
    except RuntimeError:
        raise
    except Exception:                                 # 分段失敗 → 改回一條連線
        with _opener().open(urllib.request.Request(url, headers=hdr), timeout=60) as r:
            return _fetch_single(r, dest, total, progress, cancel)


def _fetch_single(r, dest, total, progress, cancel):
    got, t0, last = 0, time.time(), 0
    with open(dest, "wb") as f:
        while True:
            if cancel():
                raise RuntimeError("已取消")
            b = r.read(1 << 18)
            if not b:
                break
            f.write(b)
            got += len(b)
            if LIMIT["bps"]:                           # 限速：下載太快就稍等
                ahead = got / LIMIT["bps"] - (time.time() - t0)
                if ahead > 0:
                    time.sleep(min(ahead, 2))
            if progress and time.time() - last > 0.3:
                last = time.time()
                progress(got, total, got / max(time.time() - t0, 0.01))
    return got


def _fetch_parts(url, hdr, dest, total, parts, progress, cancel):
    size = -(-total // parts)
    done = [0] * parts
    err = []
    t0 = time.time()
    with open(dest, "wb") as f:
        f.truncate(total)
    lock = threading.Lock()

    def worker(k):
        a, b = k * size, min(total, (k + 1) * size) - 1
        pos = a
        for attempt in range(4):
            try:
                rq = urllib.request.Request(url, headers=dict(hdr, Range=f"bytes={pos}-{b}"))
                with _opener().open(rq, timeout=60) as r, open(dest, "r+b") as f:
                    if r.status != 206:
                        raise OSError("伺服器不支援分段")
                    f.seek(pos)
                    while pos <= b:
                        if cancel() or err:
                            return
                        chunk = r.read(1 << 18)
                        if not chunk:
                            break
                        f.write(chunk)
                        pos += len(chunk)
                        done[k] = pos - a
                if pos > b:
                    return
            except Exception as e:
                if attempt == 3:
                    with lock:
                        err.append(e)
                    return
                time.sleep(1 + attempt)
    ths = [threading.Thread(target=worker, args=(k,), daemon=True) for k in range(parts)]
    for t in ths:
        t.start()
    while any(t.is_alive() for t in ths):
        time.sleep(0.3)
        if progress:
            got = sum(done)
            progress(got, total, got / max(time.time() - t0, 0.01))
    if cancel():
        raise RuntimeError("已取消")
    if err or sum(done) < total:
        raise OSError(f"分段下載不完整：{err[0] if err else sum(done)}")
    return total


# ───────────── Instagram（貼文、Reels、IGTV、限時動態、公開帳號） ─────────────
IG_POST_RE = re.compile(r"https?://(?:www\.)?instagram\.com/(?:[\w.]+/)?(?:p|reels?|tv)/([A-Za-z0-9_-]+)")
IG_STORY_RE = re.compile(r"https?://(?:www\.)?instagram\.com/stories/")
IG_PROFILE_RE = re.compile(r"https?://(?:www\.)?instagram\.com/([A-Za-z0-9_.]{2,30})/?(?:\?.*)?$")
IG_NOT_USER = {"p", "reel", "reels", "tv", "stories", "explore", "accounts", "direct", "about", "developer"}
IG_APP_ID = "936619743392459"


SHARE_RE = re.compile(r"https?://(?:www\.)?(threads\.(?:net|com)|instagram\.com)/share/", re.I)
POST_IN_PAGE = re.compile(r"https?://(?:www\.)?(?:threads\.(?:net|com)/@[\w.]+/post|instagram\.com/(?:[\w.]+/)?(?:p|reels?|tv))"
                          r"/[A-Za-z0-9_-]+")


def resolve_share(url, log=None):
    """分享短網址（threads.com/share/…、instagram.com/share/…）→ 真正的貼文網址"""
    final, html = url, ""
    for ua in (UA, UA_MOBILE):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Language": "zh-TW,zh;q=0.9"})
            with _opener().open(req, timeout=30) as r:
                final = r.geturl()
                html = r.read(400_000).decode("utf-8", "replace")
        except Exception as e:
            if log:
                log(f"（讀取分享網址失敗：{e}）")
            continue
        if not SHARE_RE.search(final):
            break
        m = POST_IN_PAGE.search(_unescape(html))      # 用網頁裡的 og:url／canonical
        if m:
            final = m.group(0)
            break
    if SHARE_RE.search(final):
        raise RuntimeError("無法把分享網址轉成貼文網址，請在 App 裡按「複製連結」後改貼完整的貼文網址。")
    final = final.split("?")[0]
    if log:
        log(f"分享網址 → {final}")
    return final


DIRECT_RE = re.compile(r"https?://[^/]*(?:fbcdn\.net|cdninstagram\.com|video\.twimg\.com|pbs\.twimg\.com)/", re.I)


def direct_extract(url):
    """直接貼上的圖片／影片檔網址（例如 scontent…fbcdn.net/…mp4）：直接下載原檔"""
    path = urllib.parse.urlsplit(url).path
    name = path.rsplit("/", 1)[-1]
    stem, _, ext = name.rpartition(".")
    ext = ext.lower()
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    if "format" in q:                          # pbs.twimg.com/media/xxx?format=jpg
        ext = q["format"][0].lower()
    kind = "photo" if ext in ("jpg", "jpeg", "png", "webp", "heic", "gif") else "video"
    host = urllib.parse.urlsplit(url).netloc.lower()
    site = "instagram" if "instagram" in host else ("x" if "twimg" in host else "facebook")
    return site, (stem or "media")[:24], "", [dict(kind=kind, url=url, w=None, h=None)]


XHS_RE = re.compile(r"https?://(?:www\.)?(?:(?:xiaohongshu|rednote)\.com/(?:explore|discovery/item|user/profile/\w+)/|"
                    r"xhslink\.com/)", re.I)


def _is_login(u):
    return bool(re.search(r"website-login|/login\b|/login\?", u or ""))


def _xhs_token(u):
    """小紅書圖片網址 → 圖片代碼（去掉 ! 後面的浮水印、縮圖參數）"""
    return "/".join((u or "").split("/")[5:]).split("!")[0]


def _xhs_state(html):
    """取出 window.__INITIAL_STATE__（JavaScript 物件，要先換掉 undefined、new Map 等）"""
    i = html.find("__INITIAL_STATE__")
    if i < 0:
        return None
    j = html.find("</script>", i)
    txt = html[html.find("=", i) + 1:j].strip().rstrip(";")
    txt = (txt.replace("new Map([])", "[]").replace("new Set([])", "[]"))
    txt = re.sub(r"(?<=[:\[,])undefined(?=[,}\]])", "null", txt)
    try:
        return json.loads(txt, strict=False)
    except ValueError:
        return None


def xhs_extract(url, log=None):
    """小紅書（做法參考開源專案 XHS-Downloader）：
    讀筆記網頁的 __INITIAL_STATE__；圖片用圖片代碼組出無浮水印原圖網址，影片優先用 originVideoKey 原檔"""
    html = ""
    hdr = {"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
           "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8", "Referer": "https://www.xiaohongshu.com/"}
    data = None
    orig = url
    # 小紅書國際版網域 rednote.com 和 xiaohongshu.com 是同一個站：兩個都試
    cands = [url]
    alt = re.sub(r"//(?:www\.)?rednote\.com/", "//www.xiaohongshu.com/", url)
    if alt != url:
        cands.append(alt)
    login = False
    for cu in cands:
        for ua in (UA, UA_MOBILE):
            try:
                req = urllib.request.Request(cu, headers=dict(hdr, **{"User-Agent": ua}))
                with _opener().open(req, timeout=30) as r:
                    final = r.geturl()
                    html = r.read().decode("utf-8", "replace")
            except Exception as e:
                if log:
                    log(f"（讀取小紅書網頁失敗：{e}）")
                continue
            if _is_login(final):
                login = True
                continue
            url = final
            data = _xhs_state(html)
            if data:
                break
        if data:
            break
    if not data:
        try:                                         # 用背景瀏覽器開（網站會當成一般瀏覽器）
            import browser_grab
            if log:
                log("小紅書網頁讀不到，改用背景瀏覽器讀取…")
            data = _xhs_state(f"<script>{browser_grab.page_script(cands[-1], '__INITIAL_STATE__', log)}</script>")
        except Exception as e:
            if log:
                log(f"（背景瀏覽器：{str(e)[:120]}）")
    if not data:
        no_token = "xsec_token" not in orig
        if login or no_token:
            raise RuntimeError("小紅書要求登入才能看這則筆記" + ("（這個網址沒有 xsec_token）" if no_token else "") +
                               "。請改用 App 的「分享 → 複製連結」（網址要有 xsec_token=…，或是 xhslink.com 短網址）；"
                               "或在瀏覽器登入小紅書後，用 Get cookies.txt LOCALLY 匯出 cookies.txt 放在程式資料夾。")
        raise RuntimeError("讀不到小紅書筆記內容（網址可能已失效，或需要登入）。"
                           "請在 App 或網頁按「分享 → 複製連結」，貼完整網址再試。")
    note = None
    for path in (("noteData", "data", "noteData"), ("note", "noteDetailMap")):     # 手機版、電腦版
        d = data
        for k in path:
            d = d.get(k) if isinstance(d, dict) else None
        if isinstance(d, dict) and path[-1] == "noteDetailMap":
            vals = [v.get("note") for v in d.values() if isinstance(v, dict) and v.get("note")]
            d = vals[-1] if vals else None
        if isinstance(d, dict) and (d.get("imageList") or d.get("video")):
            note = d
            break
    if not note:
        for d in _walk(data):
            if isinstance(d, dict) and d.get("noteId") and (d.get("imageList") or d.get("video")):
                note = d
                break
    if not note:
        raise RuntimeError("這則小紅書筆記沒有圖片或影片，或需要登入才能看（請放 cookies.txt）。")
    media = []
    if note.get("type") == "video" and note.get("video"):
        v = note["video"]
        key = ((v.get("consumer") or {}).get("originVideoKey"))
        if key:                                        # 原始上傳的影片（畫質最好、沒有浮水印）
            media.append(dict(kind="video", url=f"https://sns-video-bd.xhscdn.com/{key}", w=None, h=None))
        else:
            items = []
            for lst in ((v.get("media") or {}).get("stream") or {}).values():
                items += [x for x in (lst or []) if isinstance(x, dict)]
            items.sort(key=lambda x: (x.get("height") or 0, x.get("videoBitrate") or 0))
            if items:
                b = items[-1]
                u = (b.get("backupUrls") or [None])[0] or b.get("masterUrl")
                if u:
                    media.append(dict(kind="video", url=u, w=b.get("width"), h=b.get("height")))
    else:
        for im in note.get("imageList") or []:
            tok = im.get("fileId") or _xhs_token(im.get("urlDefault")) or _xhs_token(im.get("urlPre"))
            if not tok:
                continue
            # 原圖（沒有浮水印）；下載失敗時 _save_media 會改用網頁上的圖片
            media.append(dict(kind="photo", url=f"https://ci.xiaohongshu.com/{tok}?imageView2/format/jpeg",
                              alt=(im.get("urlDefault") or "").replace("http:", "https:", 1),
                              w=im.get("width"), h=im.get("height")))
            for lst in (im.get("stream") or {}).values():          # 原況照片（Live Photo）
                if lst and isinstance(lst[0], dict):
                    lu = (lst[0].get("backupUrls") or [None])[0] or lst[0].get("masterUrl")
                    if lu:
                        media.append(dict(kind="video", url=lu, w=None, h=None))
                    break
    for m in media:
        if m["url"].startswith("http:"):
            m["url"] = "https:" + m["url"][5:]
    if not media:
        raise RuntimeError("找不到圖片或影片。")
    user = ((note.get("user") or {}).get("nickname") or (note.get("user") or {}).get("nickName") or "小紅書")
    code = note.get("noteId") or re.sub(r"\W", "", url)[-16:]
    title = clean_title(note.get("title") or note.get("desc") or "")
    return user, code, title, media

DOUYIN_RE = re.compile(r"https?://(?:www\.)?(?:douyin\.com/(?:video|note)/\d+|iesdouyin\.com/share/(?:video|note)/\d+|"
                       r"v\.douyin\.com/\w+)", re.I)


def _json_after(html, marker):
    """從 marker（例如 window._ROUTER_DATA =）後面取出完整的 JSON 物件（用括號配對，不怕結尾格式不同）"""
    i = html.find(marker)
    if i < 0:
        return None
    i = html.find("{", i)
    if i < 0:
        return None
    depth, instr, esc = 0, False, False
    for j in range(i, len(html)):
        ch = html[j]
        if instr:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                instr = False
        elif ch == '"':
            instr = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[i:j + 1])
                except ValueError:
                    return None
    return None


DOUYIN_STATE = {}


def douyin_extract(url, log=None):
    """抖音：用分享頁（iesdouyin.com）取得無浮水印影片或圖文照片，不需要 cookies"""
    m = re.search(r"/(?:video|note)/(\d+)", url)
    if not m:                                      # v.douyin.com 短網址 → 跟著轉址拿到 ID
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA_MOBILE})
            with _opener().open(req, timeout=30) as r:
                final = r.geturl()
        except Exception as e:
            raise RuntimeError(f"DOUYIN_SHARE_FAIL 打不開抖音短網址：{e}")
        if log:
            log(f"短網址 → {final.split('?')[0]}")
        m = re.search(r"/(?:video|note|slides)/(\d+)", final) or re.search(r"(?:modal_id|item_ids?)=(\d+)", final)
        if not m:
            raise RuntimeError("DOUYIN_SHARE_FAIL 無法從抖音短網址取得影片編號。")
    vid = m.group(1)
    html, data = "", None
    pages = (f"https://www.iesdouyin.com/share/video/{vid}/", f"https://www.iesdouyin.com/share/note/{vid}/")
    if DOUYIN_STATE.get("share_fail", 0) >= 2:      # 這台電腦連分享頁一直失敗 → 直接用背景瀏覽器，省時間
        pages = ()
    for page in pages:
        try:
            req = urllib.request.Request(page, headers={"User-Agent": UA_ANDROID,
                                                        "Referer": "https://www.douyin.com/?is_from_mobile_home=1&recommend=1",
                                                        "Accept-Language": "zh-CN,zh;q=0.9"})
            with _opener().open(req, timeout=30) as r:
                html = r.read().decode("utf-8", "replace")
        except Exception as e:
            if log:
                log(f"（讀取抖音分享頁失敗：{e}）")
            continue
        data = _json_after(html, "_ROUTER_DATA")
        if not data:                                    # 電腦版網頁：RENDER_DATA 是網址編碼的 JSON
            mm = re.search(r'<script id="RENDER_DATA"[^>]*>([^<]+)</script>', html)
            if mm:
                try:
                    data = json.loads(urllib.parse.unquote(mm.group(1)))
                except ValueError:
                    data = None
        if data and any(isinstance(d.get("item_list"), list) and d["item_list"] for d in _walk(data)):
            break
    item = None
    for d in _walk(data or {}):
        if isinstance(d.get("item_list"), list) and d["item_list"]:
            item = d["item_list"][0]
            break
        if isinstance(d.get("aweme_detail"), dict):
            item = d["aweme_detail"]
            break
    if not item and pages:
        DOUYIN_STATE["share_fail"] = DOUYIN_STATE.get("share_fail", 0) + 1
    elif item:
        DOUYIN_STATE["share_fail"] = 0
    if not item:
        dbg = vt._app_dir() / f"douyin_debug_{vid}.html"
        try:
            dbg.write_text(html, encoding="utf-8")
        except OSError:
            dbg = None
        # 分享頁讀不到 → 用電腦裡的 Edge／Chrome 在背景開抖音網頁取資料（網頁會自己通過驗證、加上簽章）
        if log:
            log("分享頁讀不到，改用背景瀏覽器（Edge／Chrome，看不到視窗）讀取…")
        try:
            import browser_grab
            kind, got, page_title = browser_grab.douyin_detail(vid, log)
        except Exception as e:
            raise RuntimeError("DOUYIN_SHARE_FAIL 抖音分享頁和背景瀏覽器都讀不到這部影片：" + str(e)[:150] +
                               (f"（分享頁已存成 {dbg.name}，可以傳給開發者）" if dbg else ""))
        if kind == "srcs":
            title = clean_title(re.sub(r"\s*-\s*抖音\s*$", "", page_title or ""))
            return "抖音", vid, title, [dict(kind="video", url=u, w=None, h=None) for u in got[:1]]
        item = got
    media = _douyin_media(item)
    if not media:
        raise RuntimeError("這部抖音作品沒有可以下載的影片或圖片。")
    user = ((item.get("author") or {}).get("nickname")) or "抖音"
    title = clean_title(item.get("desc") or "")
    return user, vid, title, media


def _douyin_media(item):
    """抖音作品資料（分享頁或網頁 API 的格式相同）→ 下載清單"""
    media = []
    for im in item.get("images") or []:
        urls = im.get("url_list") or []
        if urls:
            media.append(dict(kind="photo", url=urls[0], alt=urls[-1], w=im.get("width"), h=im.get("height")))
            vid_ = (im.get("video") or {}).get("play_addr") or {}       # 原況照片
            if vid_.get("url_list"):
                media.append(dict(kind="video", url=vid_["url_list"][0], w=None, h=None))
    if media:
        return media
    v = item.get("video") or {}
    pa = v.get("play_addr") or {}
    urls = pa.get("url_list") or []
    cands = []
    # 網頁 API：bit_rate 列出各種畫質（沒有浮水印），挑最高的
    rates = [b for b in (v.get("bit_rate") or []) if (b.get("play_addr") or {}).get("url_list")]

    def is_h265(b):
        return bool(b.get("is_h265") or b.get("is_bytevc1")) or "bytevc1" in str(b.get("gear_name", "")) or \
            "h265" in str(b.get("gear_name", ""))
    # 優先選 H.264：H.265 很多播放器不支援，程式要再花很久轉檔；同樣是 H.264 才比畫質
    rates.sort(key=lambda b: (not is_h265(b), (b.get("play_addr") or {}).get("height") or b.get("height") or 0,
                              b.get("bit_rate") or 0))
    if rates:
        cands += rates[-1]["play_addr"]["url_list"][:2]
    if pa.get("uri") and "mp3" not in pa["uri"]:          # 用影片代碼組出無浮水印網址
        cands.append(f"https://www.douyin.com/aweme/v1/play/?video_id={pa['uri']}&ratio=1080p&line=0")
    cands += [u.replace("playwm", "play") for u in urls[:1]]      # playwm＝有浮水印
    cands = [("https:" + u[5:]) if u.startswith("http:") else u for u in cands if u]
    cands = list(dict.fromkeys(cands))
    if cands:
        media.append(dict(kind="video", url=cands[0], alt=cands[1] if len(cands) > 1 else None,
                          w=v.get("width"), h=v.get("height")))
    return media


TIKTOK_PHOTO_RE = re.compile(r"https?://(?:www\.)?tiktok\.com/@[\w.-]+/photo/(\d+)", re.I)


def tiktok_photo_extract(url, log=None):
    """TikTok 圖文（照片輪播）：下載引擎不支援，改從網頁的 __UNIVERSAL_DATA_FOR_REHYDRATION__ 取出照片"""
    html = ""
    for ua in (UA, UA_MOBILE):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
                                                       "Referer": "https://www.tiktok.com/"})
            with _opener().open(req, timeout=30) as r:
                html = r.read().decode("utf-8", "replace")
        except Exception as e:
            if log:
                log(f"（讀取 TikTok 網頁失敗：{e}）")
            continue
        m = re.search(r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>', html, re.S)
        if m:
            break
    else:
        m = None
    if not m:
        try:
            import browser_grab
            if log:
                log("TikTok 網頁讀不到，改用背景瀏覽器讀取…")
            txt = browser_grab.page_script(url, "__UNIVERSAL_DATA_FOR_REHYDRATION__", log)
            m = re.match(r"(.*)", txt, re.S)
        except Exception as e:
            if log:
                log(f"（背景瀏覽器：{str(e)[:120]}）")
    if not m:
        raise RuntimeError("讀不到 TikTok 圖文內容（TikTok 可能擋下了程式的連線）。可以把瀏覽器匯出的 cookies.txt "
                           "放在程式資料夾再試。")
    data = json.loads(m.group(1))
    item = None
    for d in _walk(data):
        if isinstance(d, dict) and isinstance(d.get("itemStruct"), dict):
            item = d["itemStruct"]
            break
    if not item:
        raise RuntimeError("這則 TikTok 貼文讀不到（可能已刪除、私人或有年齡限制）。")
    media = []
    for im in ((item.get("imagePost") or {}).get("images") or []):
        ul = ((im.get("imageURL") or {}).get("urlList") or [])
        if ul:
            media.append(dict(kind="photo", url=ul[0], alt=ul[-1], w=im.get("imageWidth"), h=im.get("imageHeight")))
    if not media:
        v = item.get("video") or {}
        u = v.get("playAddr") or v.get("downloadAddr")
        if u:
            media.append(dict(kind="video", url=u, w=v.get("width"), h=v.get("height")))
    if not media:
        raise RuntimeError("這則 TikTok 貼文沒有可以下載的照片。")
    user = ((item.get("author") or {}).get("uniqueId")) or "tiktok"
    return user, item.get("id") or "tiktok", clean_title(item.get("desc") or ""), media


def social_kind(url):
    if TIKTOK_PHOTO_RE.search(url):
        return "tiktok_photo"
    if DIRECT_RE.search(url):
        return "direct"
    if DOUYIN_RE.search(url):
        return "douyin"
    if XHS_RE.search(url):
        return "xhs"
    m = SHARE_RE.search(url)
    if m:
        return "threads" if m.group(1).lower().startswith("threads") else "ig"
    if THREADS_RE.search(url):
        return "threads"
    if X_RE.search(url):
        return "x"
    if FB_RE.search(url):
        return "fb"
    if IG_POST_RE.search(url) or IG_STORY_RE.search(url):
        return "ig"
    m = IG_PROFILE_RE.match(url)
    if m and m.group(1).lower() not in IG_NOT_USER:
        return "ig_profile"
    return None


def _cookie_value(name):
    ck = vt._app_dir() / "cookies.txt"
    if not ck.is_file():
        return None
    try:
        for line in ck.read_text("utf-8", "replace").splitlines():
            f = line.split("\t")
            if len(f) >= 7 and "instagram.com" in f[0] and f[5] == name:
                return f[6].strip()
    except OSError:
        pass
    return None


def _ig_api(url):
    h = {"User-Agent": UA, "X-IG-App-ID": IG_APP_ID, "X-ASBD-ID": "359341", "X-IG-WWW-Claim": "0",
         "Accept": "*/*", "Referer": "https://www.instagram.com/", "Origin": "https://www.instagram.com"}
    tok = _cookie_value("csrftoken")
    if tok:
        h["X-CSRFToken"] = tok
    with _opener().open(urllib.request.Request(url, headers=h), timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def ig_profile_posts(username, log=None, limit=2000):
    """公開帳號的貼文代碼（未登入只能取得最新 12 則；有 cookies.txt 登入可以取得全部）"""
    data = _ig_api(f"https://www.instagram.com/api/v1/users/web_profile_info/?username={username}")
    user = (data.get("data") or {}).get("user") or {}
    if not user:
        raise RuntimeError("找不到這個帳號，或帳號是私人的。")
    tl = user.get("edge_owner_to_timeline_media") or {}
    codes = [e["node"]["shortcode"] for e in tl.get("edges", []) if e.get("node", {}).get("shortcode")]
    total = tl.get("count") or len(codes)
    if total > len(codes):
        if _cookie_value("sessionid"):
            uid, max_id = user.get("id"), ""
            codes = []
            while len(codes) < limit:
                d = _ig_api(f"https://www.instagram.com/api/v1/feed/user/{uid}/?count=33" +
                            (f"&max_id={max_id}" if max_id else ""))
                codes += [it["code"] for it in d.get("items", []) if it.get("code")]
                if log:
                    log(f"  讀取貼文清單… {len(codes)}/{total}")
                if not d.get("more_available") or not d.get("next_max_id"):
                    break
                max_id = d["next_max_id"]
                time.sleep(1.0)
        elif log:
            log(f"⚠ 這個帳號共 {total} 則貼文，未登入只能取得最新 {len(codes)} 則。"
                "要下載全部，請把登入 Instagram 後匯出的 cookies.txt 放在程式資料夾。")
    return user.get("username") or username, codes


def _pick_formats(fmts):
    """從 yt-dlp 的格式清單挑最高畫質（影像＋聲音分開時會合併）"""
    def hv(f):
        return ((f.get("height") or 0) * (f.get("width") or 1), f.get("tbr") or 0)
    vids = [f for f in fmts if f.get("url") and f.get("vcodec") != "none"]
    vonly = [f for f in vids if f.get("acodec") == "none"]
    comb = [f for f in vids if f.get("acodec") != "none"]
    auds = [f for f in fmts if f.get("url") and f.get("vcodec") == "none" and f.get("acodec") != "none"]
    bc = max(comb, key=hv) if comb else None
    if vonly and auds:
        bv = max(vonly, key=hv)
        if not bc or hv(bv) > hv(bc):
            ba = max(auds, key=lambda f: f.get("abr") or f.get("tbr") or 0)
            return dict(kind="video", url=bv["url"], audio=ba["url"], w=bv.get("width"), h=bv.get("height"),
                        headers=bv.get("http_headers"))
    if bc:
        return dict(kind="video", url=bc["url"], w=bc.get("width"), h=bc.get("height"), headers=bc.get("http_headers"))
    return None


def ig_extract(url, log=None):
    """用 yt-dlp 取得 Instagram 貼文／Reels／IGTV／限時動態的資訊，照片也一起取出"""
    cmd = [str(ytdlp_path()), "-J", "--ignore-no-formats-error", "--no-warnings", "--encoding", "utf-8"]
    ck = vt._app_dir() / "cookies.txt"
    if ck.is_file():
        cmd += ["--cookies", str(ck)]
    r = run(cmd + [url], timeout=300)
    if r.returncode != 0 or not r.stdout.strip():
        err = (r.stderr.strip().splitlines() or ["未知錯誤"])[-1].replace("ERROR: ", "")
        if "login" in err.lower() or "log in" in err.lower() or "cookies" in err.lower():
            err += "\n（這個內容需要登入，例如限時動態或私人帳號：請把登入 Instagram 後用瀏覽器擴充功能" \
                   "匯出的 cookies.txt 放在程式資料夾）"
        raise RuntimeError(err)
    info = json.loads(r.stdout)
    ents = [e for e in (info.get("entries") or [info]) if isinstance(e, dict)]
    media = []
    for e in ents:
        v = _pick_formats(e.get("formats") or [])
        if v:
            media.append(v)
            continue
        th = [t for t in (e.get("thumbnails") or []) if t.get("url")]
        if th:
            t = max(th, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
            media.append(dict(kind="photo", url=t["url"], w=t.get("width"), h=t.get("height")))
    if not media:
        raise RuntimeError("這則貼文裡找不到影片或照片。")
    user = info.get("channel") or (ents[0].get("channel") if ents else None) or "instagram"
    m = IG_POST_RE.search(url)
    code = m.group(1) if m else str(info.get("id") or "story")
    title = ((info.get("description") or "").strip().splitlines() or [""])[0][:60]
    if not title:
        title = clean_title(info.get("title") or (ents[0].get("title") if ents else "") or "")
    user = info.get("uploader") or user if user in ("instagram", None) else user
    return user, code, title, media


def ARCHIVE_DIR():
    d = Path(os.environ.get("APPDATA", Path.home() / ".config")) / "VideoTool"
    d.mkdir(parents=True, exist_ok=True)
    return d


def archive_file(kind):
    return ARCHIVE_DIR() / f"archive_{kind}.txt"


def read_archive(kind):
    try:
        return set(archive_file(kind).read_text("utf-8").split())
    except OSError:
        return set()


def add_archive(kind, key):
    try:
        with open(archive_file(kind), "a", encoding="utf-8") as f:
            f.write(key + "\n")
    except OSError:
        pass


def swap_hosts(info, host):
    """把 B 站影片資訊裡所有下載網址的主機換成指定的 CDN（簽章和主機無關，路徑與參數保留）"""
    def fix(u):
        if not isinstance(u, str) or not u.startswith("http"):
            return u
        sp = urllib.parse.urlsplit(u)
        if not re.search(r"bilivideo\.(com|cn)|akamaized\.net|mcdn|szbdyd\.com|:\d{4,5}$", sp.netloc):
            return u
        return urllib.parse.urlunsplit(("https", host, sp.path, sp.query, sp.fragment))
    info = json.loads(json.dumps(info))
    for f in info.get("formats") or []:
        f["url"] = fix(f.get("url"))
        for kk in ("fragment_base_url", "manifest_url"):
            if kk in f:
                f[kk] = fix(f[kk])
    for kk in ("url",):
        if kk in info:
            info[kk] = fix(info[kk])
    for rf in info.get("requested_formats") or []:
        rf["url"] = fix(rf.get("url"))
    return info


SITE_GROUPS = {"youtu.be": "youtube", "youtube": "youtube", "b23.tv": "bilibili", "bilibili": "bilibili",
               "threads": "threads", "instagram": "instagram", "cdninstagram": "instagram", "twitter": "x",
               "x.com": "x", "twimg": "x", "facebook": "facebook", "fb.watch": "facebook", "fbcdn": "facebook",
               "xiaohongshu": "xiaohongshu", "rednote": "xiaohongshu", "xhslink": "xiaohongshu",
               "douyin": "douyin", "tiktok": "tiktok"}


def site_of(url):
    """網址屬於哪個網站（同一個網站的不同網域算同一個，例如 youtu.be 和 youtube.com）"""
    host = urllib.parse.urlsplit(url).netloc.lower()
    for k, v in SITE_GROUPS.items():
        if k in host:
            return v
    parts = host.split(":")[0].split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def sub_url(u):
    """YouTube 頻道首頁 → 影片分頁（不然會抓到「首頁」的推薦內容）"""
    u = u.strip().split("#")[0]
    m = re.match(r"(https?://(?:www\.)?youtube\.com/(?:@[\w.-]+|channel/[\w-]+|c/[\w-]+|user/[\w-]+))/?(?:featured)?/?$", u)
    return m.group(1) + "/videos" if m else u


def list_channel(url, log=None, limit=20):
    """回傳 (頻道名稱, [(影片 ID, 網址, 標題), …])，最新的在前面"""
    m = IG_PROFILE_RE.match(url)
    if m and m.group(1).lower() not in IG_NOT_USER:
        user, codes = ig_profile_posts(m.group(1), log)
        return "@" + user, [(c, f"https://www.instagram.com/p/{c}/", c) for c in codes[:limit]]
    cmd = [str(ytdlp_path()), "--flat-playlist", "-J", "--playlist-end", str(limit), "--no-warnings",
           "--encoding", "utf-8"]
    ck = vt._app_dir() / "cookies.txt"
    if ck.is_file():
        cmd += ["--cookies", str(ck)]
    r = run(cmd + [url], timeout=300)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError((r.stderr.strip().splitlines() or ["讀取失敗"])[-1])
    data = json.loads(r.stdout)
    name = data.get("channel") or data.get("uploader") or data.get("title") or url
    out = []
    for e in data.get("entries") or []:
        if not e:
            continue
        if e.get("_type") == "playlist":         # 頻道底下還有分頁：取第一層的影片
            continue
        vid = e.get("id") or e.get("url")
        u = e.get("url") or e.get("webpage_url") or ""
        if u and not u.startswith("http"):
            u = f"https://www.youtube.com/watch?v={u}" if "youtube" in url else u
        if vid and u:
            out.append((str(vid), clean_url(u), e.get("title") or u))
    return name, out


def social_key(url):
    """同一則貼文不同寫法（threads.net／.com、?igsh=…）視為同一個"""
    u = urllib.parse.urlsplit(url.strip())
    host = u.netloc.lower().replace("www.", "").replace("m.", "", 1).replace("threads.net", "threads.com")
    host = host.replace("twitter.com", "x.com").replace("mobile.", "")
    return host + u.path.rstrip("/")


def _safe(name):
    return re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", name).strip(" ._") or "file"


# ───────────── X（Twitter）影片、照片 ─────────────
X_RE = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter|fxtwitter|vxtwitter|fixupx)\.com/([A-Za-z0-9_]+)/status(?:es)?/(\d+)")


def _orig_photo(u):
    """pbs.twimg.com 的照片改成原始解析度"""
    m = re.match(r"(https://pbs\.twimg\.com/media/[^.?]+)(?:\.(\w+))?(?:\?.*)?$", u)
    if not m:
        return u
    fmt = m.group(2) or (re.search(r"format=(\w+)", u) or [0, "jpg"])[1]
    return f"{m.group(1)}?format={fmt}&name=orig"


def _json_get(url):
    with _opener().open(urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"}),
                        timeout=30) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def x_extract(url, log=None):
    m = X_RE.search(url)
    user, tid = m.group(1), m.group(2)
    media, title, err = [], "", None
    # 1) FxTwitter 公開 API（不用登入，照片、影片都有）
    try:
        d = _json_get(f"https://api.fxtwitter.com/{user}/status/{tid}")
        tw = d.get("tweet") or {}
        user = (tw.get("author") or {}).get("screen_name") or user
        title = (tw.get("text") or "").strip().splitlines()[0][:60] if (tw.get("text") or "").strip() else ""
        for it in ((tw.get("media") or {}).get("all") or []):
            if it.get("type") == "photo" and it.get("url"):
                media.append(dict(kind="photo", url=_orig_photo(it["url"]), w=it.get("width"), h=it.get("height")))
            elif it.get("type") in ("video", "gif") and it.get("url"):
                best = it["url"]
                vs = [v for v in (it.get("variants") or []) if "mp4" in (v.get("content_type") or "") and v.get("url")]
                if vs:
                    best = max(vs, key=lambda v: v.get("bitrate") or 0)["url"]
                media.append(dict(kind="video", url=best, w=it.get("width"), h=it.get("height")))
    except Exception as e:
        err = e
    # 2) vxTwitter 公開 API
    if not media:
        try:
            d = _json_get(f"https://api.vxtwitter.com/{user}/status/{tid}")
            user = d.get("user_screen_name") or user
            title = title or (d.get("text") or "").strip()[:60]
            for it in d.get("media_extended") or []:
                if it.get("type") == "image":
                    media.append(dict(kind="photo", url=_orig_photo(it["url"]), w=None, h=None))
                elif it.get("url"):
                    media.append(dict(kind="video", url=it["url"], w=None, h=None))
        except Exception as e:
            err = err or e
    # 3) yt-dlp（只有影片）
    if not media and ytdlp_path().is_file():
        try:
            _, _, t2, media = ig_extract(f"https://x.com/{user}/status/{tid}", log)
            title = title or t2
        except Exception as e:
            err = e
    if not media:
        raise RuntimeError(f"找不到影片或照片（可能是私人帳號、已刪除，或需要登入）。{err or ''}")
    return user, tid, title, media


IG_ALPHA = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"


def ig_code_to_pk(code):
    n = 0
    for c in code[:11]:
        n = n * 64 + IG_ALPHA.index(c)
    return n


IG_GQL_DOCS = ["8845758582119845", "10015901848480474", "25531498899829322"]


def ig_graphql(code):
    """不登入也常常可以用的網頁版 GraphQL 查詢（Instagram 網頁打開貼文時用的同一個查詢）"""
    lsd = "AVqbxe3J_YA"
    var = {"shortcode": code, "fetch_tagged_user_count": None, "hoisted_comment_id": None,
           "hoisted_reply_id": None}
    last = None
    for doc in IG_GQL_DOCS:
        data = urllib.parse.urlencode({
            "av": "0", "__d": "www", "__user": "0", "__a": "1", "__req": "3", "lsd": lsd, "jazoest": "2957",
            "fb_api_caller_class": "RelayModern", "fb_api_req_friendly_name": "PolarisPostActionLoadPostQueryQuery",
            "variables": json.dumps(var), "server_timestamps": "true", "doc_id": doc}).encode()
        h = {"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded", "X-IG-App-ID": IG_APP_ID,
             "X-FB-LSD": lsd, "X-ASBD-ID": "129477", "Sec-Fetch-Site": "same-origin", "Accept": "*/*",
             "Origin": "https://www.instagram.com", "Referer": f"https://www.instagram.com/p/{code}/"}
        tok = _cookie_value("csrftoken")
        if tok:
            h["X-CSRFToken"] = tok
        try:
            req = urllib.request.Request("https://www.instagram.com/graphql/query", data=data, headers=h)
            with _opener().open(req, timeout=30) as r:
                js = json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:
            last = e
            continue
        sm = (js.get("data") or {}).get("xdt_shortcode_media") or (js.get("data") or {}).get("shortcode_media")
        if not sm:
            last = RuntimeError("查詢沒有回傳貼文")
            continue
        kids = [(e or {}).get("node") or {} for e in ((sm.get("edge_sidecar_to_children") or {}).get("edges") or [])]
        media = []
        for nd in kids or [sm]:
            dim = nd.get("dimensions") or {}
            if nd.get("is_video") and nd.get("video_url"):
                media.append(dict(kind="video", url=nd["video_url"], w=dim.get("width"), h=dim.get("height")))
            elif nd.get("display_url"):
                media.append(dict(kind="photo", url=nd["display_url"], w=dim.get("width"), h=dim.get("height")))
        if not media:
            last = RuntimeError("貼文裡沒有影片或照片")
            continue
        caps = ((sm.get("edge_media_to_caption") or {}).get("edges") or [{}])
        text = ((caps[0] or {}).get("node") or {}).get("text") or ""
        return ((sm.get("owner") or {}).get("username") or "instagram"), code, clean_title(text), media
    raise RuntimeError(f"GraphQL：{last}")


def ig_web_extract(code, log=None):
    """yt-dlp 抓不到時的備援：①登入（cookies.txt）用網頁版 API ②嵌入頁面（不需登入，公開貼文）"""
    errs = []
    if _cookie_value("sessionid"):
        try:
            data = _ig_api(f"https://www.instagram.com/api/v1/media/{ig_code_to_pk(code)}/info/")
            post = (data.get("items") or [None])[0]
            if post:
                media = _media_of(post)
                if media:
                    cap = post.get("caption") or {}
                    text = (cap.get("text") if isinstance(cap, dict) else "") or ""
                    user = (post.get("user") or {}).get("username") or "instagram"
                    return user, code, clean_title(text), media
        except Exception as e:
            errs.append(f"API：{e}")
    try:
        got = ig_graphql(code)
        if log:
            log("（使用 Instagram 網頁查詢取得）")
        return got
    except Exception as e:
        errs.append(str(e))
    for page in (f"https://www.instagram.com/p/{code}/embed/captioned/", f"https://www.instagram.com/p/{code}/embed/"):
        try:
            html = _unescape(_get(page, referer="https://www.instagram.com/"))
        except Exception as e:
            errs.append(f"嵌入頁：{e}")
            continue
        media = []
        urls = [_jstr(u) for u in re.findall(r'"display_url":"([^"]+)"', html)]
        urls += [u for u in re.findall(r'class="EmbeddedMediaImage"[^>]*src="([^"]+)"', html)]
        urls += [u for u in re.findall(r'<img[^>]+class="[^"]*EmbeddedMediaImage[^"]*"[^>]+src="([^"]+)"', html)]
        vids = [_jstr(u) for u in re.findall(r'"video_url":"([^"]+)"', html)]
        seen = set()
        for u in vids:
            if u not in seen:
                seen.add(u)
                media.append(dict(kind="video", url=u, w=None, h=None))
        for u in urls:
            k = urllib.parse.urlsplit(u).path.rsplit("/", 1)[-1]
            if k not in seen:
                seen.add(k)
                media.append(dict(kind="photo", url=u, w=None, h=None))
        if media:
            m = re.search(r'class="UsernameText"[^>]*>([^<]+)<', html) or re.search(r'"username":"([\w.]+)"', html)
            cap = re.search(r'class="Caption"[^>]*>.*?</a>(.*?)<div', html, re.S)
            text = re.sub(r"<[^>]+>", " ", re.sub(r"<br\s*/?>", "\n", cap.group(1))).strip() if cap else ""
            if log:
                log("（使用 Instagram 嵌入頁面取得）")
            return (m.group(1).strip() if m else "instagram"), code, clean_title(text), media
    raise RuntimeError("備援方式也抓不到：" + "；".join(errs) if errs else "備援方式也抓不到")


def social_extract(url, log=None):
    if TIKTOK_PHOTO_RE.search(url):
        return tiktok_photo_extract(url, log)
    if DIRECT_RE.search(url):
        return direct_extract(url)
    if DOUYIN_RE.search(url):
        return douyin_extract(url, log)
    if XHS_RE.search(url):
        return xhs_extract(url, log)
    if SHARE_RE.search(url):
        url = resolve_share(url, log)
    if THREADS_RE.search(url):
        return threads_extract(url, log)
    if X_RE.search(url):
        return x_extract(url, log)
    if FB_RE.search(url):
        return fb_extract(url, log)
    try:
        return ig_extract(url, log)
    except Exception as e:
        m = IG_POST_RE.search(url)
        if not m:
            raise
        if log:
            log(f"（下載引擎抓不到，改用備援方式：{str(e)[:120]}）")
        try:
            return ig_web_extract(m.group(1), log)
        except Exception as e2:
            if log:
                log(f"（備援方式也失敗：{str(e2)[:200]}）")
            raise e


def unique_path(p):
    p = Path(p)
    if not p.exists():
        return p
    i = 2
    while True:
        q = p.with_name(f"{p.stem}({i}){p.suffix}")
        if not q.exists():
            return q
        i += 1


# ───────────── Facebook 影片、照片 ─────────────
FB_RE = re.compile(r"https?://(?:[\w-]+\.)?(?:facebook\.com|fb\.watch|fb\.com)/")


def _jstr(s):
    try:
        return json.loads(f'"{s}"')
    except ValueError:
        return s.replace("\\/", "/")


FB_IMG_OBJ = re.compile(r'\{[^{}]{0,600}?"uri":"(https:(?:\\/|/){2}scontent[^"]+)"[^{}]{0,600}?\}')


def _fb_key(u):
    """同一張照片的不同尺寸，網址路徑的檔名相同（只差在 ? 後面的參數）"""
    return urllib.parse.urlsplit(u).path.rsplit("/", 1)[-1]


FB_GENERIC = ("facebook", "log in", "登入", "log into facebook", "facebook – log in or sign up", "")


def clean_title(t):
    """FB／IG 標題常帶「12K views · 300 reactions | … | 名稱」，只留貼文文字的第一行"""
    t = _unescape(t or "").replace("\\n", "\n").strip()
    parts = [x.strip() for x in re.split(r"\s+\|\s+", t) if x.strip()]
    parts = [x for x in parts if not re.search(r"(?i)\b(views?|reactions?|comments?|shares?|次觀看|個心情|則留言|次分享)\b"
                                              r"|觀看次數|^\d[\d.,]*\s*[KkMm萬]?\s*(次|則|個)", x)]
    t = parts[0] if parts else ""
    t = (t.splitlines() or [""])[0].strip()
    if t.lower() in FB_GENERIC or t.lower().startswith(("video by", "photo by", "reel by")):
        return ""
    return t[:80]


def fb_meta(html):
    """從 Facebook 網頁取出（作者, 貼文文字）"""
    author, text = "", ""
    m = re.search(r'"message":\{[^{}]{0,80}?"text":"((?:[^"\\]|\\.){2,})"', html)
    if m:
        text = _jstr(m.group(1))
    if not text:
        m = re.search(r'<meta (?:property|name)="(?:og:description|description)" content="([^"]{2,})"', html)
        if m:
            text = _unescape(m.group(1))
    m = re.search(r'<meta property="og:title" content="([^"]+)"', html)
    og = _unescape(m.group(1)) if m else ""
    for pat in (r'"owning_profile":\{[^{}]*?"name":"((?:[^"\\]|\\.)+)"', r'"actors":\[\{[^{}]*?"name":"((?:[^"\\]|\\.)+)"'):
        m = re.search(pat, html)
        if m:
            author = _jstr(m.group(1))
            break
    if not text and og:
        text = og
    if not author and " - " in og:
        author = og.split(" - ")[0].strip()
    return author, clean_title(text)


def fb_photos(url, log=None):
    """Facebook 照片：從網頁的資料裡找出貼文中所有照片（每張取最大尺寸）"""
    best, count, html_all = {}, 0, ""
    for ua in (UA, UA_MOBILE):
        try:
            html = _get(url, ua=ua)
        except Exception as e:
            if log:
                log(f"（讀取 Facebook 網頁失敗：{e}）")
            continue
        html_all += html
        for m in re.finditer(r'"all_subattachments":\{"count":(\d+)', html):
            count = max(count, int(m.group(1)))
        for m in FB_IMG_OBJ.finditer(html):
            obj = m.group(0)
            u = _jstr(m.group(1))
            path = urllib.parse.urlsplit(u).path
            if "/t39.30808-1/" in path or "/t1.30497-1/" in path:      # 大頭貼
                continue
            w = re.search(r'"width":(\d+)', obj)
            h = re.search(r'"height":(\d+)', obj)
            area = int(w.group(1)) * int(h.group(1)) if w and h else 0
            if w and h and min(int(w.group(1)), int(h.group(1))) < 150:   # 小圖示、縮圖
                continue
            k = _fb_key(u)
            pos = m.start()
            if k not in best:
                best[k] = (u, area, pos)
            elif area > best[k][1]:
                best[k] = (u, area, min(pos, best[k][2]))
        if best and (not count or len(best) >= count):
            break
    if not best:
        for u in re.findall(r'<meta property="og:image" content="([^"]+)"', html_all):
            u = _unescape(u)
            best.setdefault(_fb_key(u), (u, 1, 0))
    items = sorted(best.values(), key=lambda x: x[2])            # 依照網頁裡出現的順序
    fb_photos.meta = fb_meta(html_all)
    if log and count and len(items) < count:
        log(f"⚠ 這則貼文有 {count} 張照片，只取得 {len(items)} 張。沒有登入時 Facebook 只給部分照片："
            "請把登入 Facebook 後匯出的 cookies.txt 放在程式資料夾再試。")
    return [dict(kind="photo", url=u, w=None, h=None) for u, a, _ in items[:80]]


def fb_extract(url, log=None):
    err, res = None, None
    if ytdlp_path().is_file():
        try:
            res = ig_extract(url, log)
            if any(m["kind"] == "video" for m in res[3]):
                user, code, title, media = res     # 影片貼文：用 yt-dlp 的結果
                title = clean_title(title)
                if not title or user in ("facebook", "instagram"):
                    try:
                        a, t = fb_meta(_get(url))
                        title, user = title or t, (a if user in ("facebook", "instagram") and a else user)
                    except Exception:
                        pass
                return user, code, title, media
        except Exception as e:
            err = e
    # 照片貼文：yt-dlp 通常只給一張封面圖，改從網頁取出全部照片
    try:
        media = fb_photos(url, log)
    except Exception as e:
        media, err = [], err or e
    author, text = getattr(fb_photos, "meta", ("", ""))
    if res and len(res[3]) >= len(media):
        return (res[0] if res[0] != "facebook" else author or res[0]), res[1], clean_title(res[2]) or text, res[3]
    if not media:
        raise RuntimeError(f"找不到影片或照片（可能需要登入，請把登入 Facebook 後匯出的 cookies.txt 放在程式資料夾）。{err or ''}")
    m = re.search(r"(?:fbid=|/videos/|/reel/|/posts/|/photos?/[^?]*/|/share/[pv]/)([\w-]+)", url)
    user = (res[0] if res and res[0] not in ("facebook", "instagram") else "") or author or "facebook"
    title = (clean_title(res[2]) if res else "") or text
    return user, (m.group(1) if m else "fb"), title, media



# ───────────── 錯誤訊息翻成中文 ─────────────
ERRORS = [
    (("小紅書要求登入",), "小紅書需要登入或完整網址", None),
    (("your ip address is blocked", "ip address is blocked", "blocked from accessing", "ip is blocked"), "IP 被網站擋住",
     "網站擋住了這台裝置的網路位置（IP）。請切換網路（Wi‑Fi 與行動數據互換）後再試，或過幾個小時再試；"
     "用電腦版或 NAS 網頁版下載也可以（它們用的是另一個網路位置）。"),
    (("universal data for rehydration", "讀不到 tiktok"), "TikTok 讀取失敗",
     "TikTok 擋下了下載引擎（或網頁改版）。請先按「安裝／更新下載引擎」更新；還是不行就把瀏覽器匯出的 cookies.txt "
     "放在程式資料夾再試。"),
    (("could not copy", "failed to decrypt", "cookie database", "cookies database"), "讀不到瀏覽器的 cookies",
     "瀏覽器開著時 cookies 檔案會被鎖住，或新版 Chrome 加密了 cookies。請先關閉瀏覽器再試，"
     "或用擴充功能 Get cookies.txt LOCALLY 在 douyin.com 匯出 cookies.txt 放在程式資料夾。"),
    (("fresh cookies", "s_v_web_id", "douyin_share_fail"), "抖音讀不到影片",
     "分享頁和瀏覽器 cookies 都試過了還是讀不到。請在瀏覽器打開確認影片還在；"
     "最穩的方法：用 Chrome 擴充功能 Get cookies.txt LOCALLY 在 douyin.com 匯出 cookies.txt，放在程式資料夾後再試。"),
    (("http error 567", "unknown status"), "B 站伺服器拒絕",
     "B 站（Bilibili）的影片伺服器拒絕了下載（567）。通常是分配到的 CDN 節點不接受台灣的連線，程式已自動換其他節點重試仍失敗。"
     "請過幾分鐘再試、把「同時下載」調成 1，或放入登入 B 站後匯出的 cookies.txt。"),
    (("instagram sent an empty media response",), "IG 沒有給內容",
     "Instagram 沒有回傳這則貼文的內容。可能是：貼文已刪除或不公開、只開放給登入的人看，"
     "或 Instagram 暫時擋下未登入的連線。請先在 Instagram App 確認這則貼文還看得到。"
     "電腦版：把登入 Instagram 後匯出的 cookies.txt 放在程式資料夾再試。"),
    (("isn't available to everyone", "is not available to everyone", "certain audiences", "restricted to adults",
      "age-restricted on instagram"), "受眾限制（需登入）",
     "發文者把這則貼文設成只給特定觀眾看（例如限成人或特定地區），沒有登入就看不到。"
     "已經登入還是不行的話，可能是這個帳號不在允許的觀眾範圍（例如年齡設定），請用 Instagram App 確認看不看得到。"
     "請在瀏覽器登入 Instagram，用擴充功能（例如 Get cookies.txt LOCALLY）匯出 cookies.txt，放在程式資料夾後再試。"),
    (("unable to obtain file audio codec", "does not contain any audio", "no audio stream",
      "output file does not contain any stream", "output file #0 does not contain any stream"), "影片沒有聲音",
     "這個影片沒有聲音軌（例如 Instagram／Facebook 直接複製的影片檔網址常常只有畫面），無法轉成 MP3。"
     "請把格式改成「MP4（影片）」，或改貼貼文本身的網址。"),
    # (要找的文字（小寫）, 清單上的簡短原因, 詳細說明與建議)
    (("not a bot", "confirm you’re not", "confirm you're not", "confirm that you're not"), "被認為是機器人",
     "YouTube 要求確認你不是機器人（下載太頻繁或網路被標記）。請過一段時間再試、減少「同時下載」數量；"
     "最有效的是登入：用 Firefox 登入 YouTube（程式會自動讀 Firefox 的登入狀態），"
     "或把登入後用擴充功能匯出的 cookies.txt 放在程式資料夾。Chrome／Edge 的登入狀態讀不到。"),
    (("confirm your age", "age-restricted", "age restricted", "inappropriate for some users"), "年齡限制",
     "這部影片有年齡限制，需要登入才能看。請把登入後用瀏覽器擴充功能匯出的 cookies.txt 放在程式資料夾。"),
    (("private video", "this video is private", "private account", "is private"), "私人影片",
     "這是私人影片或私人帳號，只有被分享的人才能看。需要用有權限的帳號登入（cookies.txt）。"),
    (("members-only", "members only", "join this channel", "available to this channel's members"), "會員限定",
     "這是頻道會員限定的影片，需要用已加入會員的帳號登入（cookies.txt）。"),
    (("not available in your country", "blocked it in your country", "geo restrict", "geo-restrict",
      "not made this video available in your country"), "地區限制",
     "這部影片在台灣（你的地區）無法觀看，是上傳者或版權方設定的地區限制。"),
    (("copyright", "removed by the uploader", "has been removed", "account associated with this video has been terminated"),
     "已被移除", "影片因為版權或違規已被移除，或上傳者的帳號已被停用。"),
    (("premieres in", "live event will begin", "this live event", "is upcoming", "will begin in"), "還沒開始",
     "這是還沒開始的直播或首映，開始之後才能下載。"),
    (("is live", "live stream recording is not available", "--live-from-start"), "直播中",
     "這是正在進行中的直播，請等直播結束、影片處理完成後再下載。"),
    (("requested format is not available", "requested format not available", "no video formats found",
      "format is not available"), "沒有這個畫質",
     "找不到指定的畫質或格式。請把「畫質」改成「最高」再試；如果是貼文，可能裡面沒有影片。"),
    (("there is no video in this post", "no video could be found", "no media found"), "沒有影片",
     "這則貼文裡沒有影片（可能只有文字或照片）。"),
    (("http error 429", "too many requests", "rate-limit", "rate limit", "please wait a few minutes"), "下載太頻繁",
     "網站暫時限制了下載（太頻繁）。請等 10～30 分鐘再試，並把「同時下載」調成 1。登入（cookies.txt）也有幫助。"),
    (("http error 401", "login required", "log in", "login_required", "requires authentication",
      "you need to log in", "use --cookies"), "需要登入",
     "這個內容需要登入才能看（例如限時動態、私人帳號、部分 Facebook 影片）。"
     "請用瀏覽器擴充功能（例如 Get cookies.txt LOCALLY）匯出 cookies.txt，放在程式資料夾後再試。"),
    (("http error 403", "forbidden"), "網站拒絕（403）",
     "網站拒絕了下載要求（403）。通常是網站改版：請按「安裝／更新下載引擎」更新後再試；有些內容則需要登入（cookies.txt）。"),
    (("http error 404", "not found"), "找不到（404）",
     "網站找不到這個內容（404），可能已被刪除或網址打錯。"),
    (("video unavailable", "this video is unavailable", "not available", "content isn't available",
      "has been deleted", "does not exist", "no longer available"), "影片不存在",
     "影片已被刪除、設為私人，或網址不正確。請在瀏覽器開開看這個網址。"),
    (("unsupported url", "is not a valid url", "no suitable extractor", "invalid url"), "不支援的網址",
     "下載引擎不支援這個網址。請確認貼的是影片或貼文的網址（不是首頁或搜尋結果頁）。"),
    (("javascript runtime", "js runtime", "js-runtimes", "n challenge", "nsig", "signature extraction failed",
      "deno"), "缺少 Deno",
     "YouTube 的 JavaScript 驗證沒有解開（需要 Deno）。請確認 deno.exe 和 VideoTool.exe 放在同一個資料夾、"
     "沒有被防毒軟體擋住，再按「安裝／更新下載引擎」更新到最新版。"),
    (("unable to extract", "unable to download webpage", "unable to download json", "failed to parse",
      "jsondecodeerror", "keyerror", "nonetype", "please report this issue"), "網站改版",
     "網站改版了，下載引擎暫時抓不到。請按「安裝／更新下載引擎」更新到最新版後再試。"),
    (("timed out", "timeout", "connection reset", "connection aborted", "connection refused", "getaddrinfo",
      "name or service not known", "network is unreachable", "temporary failure", "urlopen error",
      "remote end closed", "ssl error", "sslerror", "certificate verify failed"), "網路問題",
     "網路連線有問題（逾時或被中斷）。請確認網路正常後再試；用公司或學校網路時可能被防火牆擋住。"),
    (("no space left", "errno 28", "disk full"), "磁碟空間不足",
     "儲存的磁碟空間不夠了，請清出空間或換一個儲存資料夾。"),
    (("permission denied", "errno 13", "access is denied", "存取被拒"), "沒有寫入權限",
     "沒有權限把檔案存到這個資料夾，請換一個儲存資料夾（例如「下載」或「桌面」）。"),
    (("file name too long", "filename too long", "errno 36"), "檔名太長",
     "檔名太長無法存檔，請把儲存資料夾換到比較短的路徑（例如 D:\\下載）。"),
    (("ffmpeg", "ffprobe", "postprocessing"), "轉檔失敗",
     "下載完成但轉檔或合併影音失敗。請確認 ffmpeg 資料夾和 VideoTool.exe 放在一起，或改用其他格式。"),
    (("winerror 2", "no such file or directory: '", "找不到指定的檔案"), "找不到程式",
     "找不到需要的程式（yt-dlp.exe 或 ffmpeg）。請確認 ZIP 裡的檔案都放在同一個資料夾。"),
]


def explain_error(msg):
    """把下載的錯誤訊息翻成中文。回傳 (清單上顯示的簡短原因, 詳細說明)"""
    m = (msg or "").lower()
    for keys, short, detail in ERRORS:
        if any(k in m for k in keys):
            return short, (detail if detail is not None else (msg or "").strip())
    if re.search(r"[\u4e00-\u9fff]", msg or ""):      # 已經是中文說明（例如 Threads／X 的錯誤）
        first = msg.strip().splitlines()[0]
        return first[:14], msg.strip()
    return "未知錯誤", "下載失敗，原因不明。請先按「安裝／更新下載引擎」更新後再試；還是不行的話，把下面的原始訊息貼給開發者。"


# ───────────── 手機版覆寫 ─────────────
import sys as _sys


def ytdlp_path():
    return Path(os.environ["YTDLP"])


def deno_path():
    return Path("/nonexistent")


def ffmpeg_dir():
    return Path(os.environ["FFMPEG"])


def firefox_profile():
    return False


def run(cmd, **kw):
    cmd = [str(c) for c in cmd]
    if cmd and cmd[0] == str(ytdlp_path()):
        cmd = [_sys.executable] + cmd + ["--js-runtimes", os.environ.get("JS_RUNTIMES") or "quickjs:" + os.environ.get("QJS", ""),
                                         "--remote-components", "ejs:github"]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, env=YT_ENV, **kw)
