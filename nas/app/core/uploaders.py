"""
上傳到 YouTube、Google 雲端硬碟（Google OAuth 登入）和 B 站（App 掃碼登入）。
只用 Python 內建模組，登入資料存在 %APPDATA%\\VideoTool。
"""
import base64
import hashlib
import json
import os
import random
import re
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")


class Cancelled(Exception):
    pass


class NeedLogin(Exception):
    pass


def conf_dir():
    if os.environ.get("VT_CONFIG"):                      # NAS：登入資料放在 /config，重建映像檔不會遺失
        d = Path(os.environ["VT_CONFIG"])
    else:
        d = Path(os.environ.get("APPDATA", Path.home() / ".config")) / "VideoTool"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _b64url(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _rand(n=24):
    return _b64url(os.urandom(n))


def human(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


class Http:
    """簡單的 HTTP：回傳 (狀態碼, 標頭, 內容)，錯誤碼不丟例外"""
    @staticmethod
    def req(method, url, data=None, headers=None, timeout=60):
        h = {"User-Agent": UA}
        h.update(headers or {})
        if isinstance(data, (dict, list)):
            data = json.dumps(data, ensure_ascii=False).encode("utf-8")
            h.setdefault("Content-Type", "application/json; charset=UTF-8")
        r = urllib.request.Request(url, data=data, headers=h, method=method)
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                return resp.status, resp.headers, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers, e.read()

    @staticmethod
    def js(body):
        try:
            return json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            return {}


def google_error(status, body):
    js = Http.js(body)
    err = js.get("error")
    if isinstance(err, dict):
        msg = err.get("message") or ""
        reason = ((err.get("errors") or [{}])[0]).get("reason", "")
        hints = {
            "quotaExceeded": "今天的 YouTube 上傳次數已經用完（每天上限），明天再試。",
            "uploadLimitExceeded": "這個頻道今天上傳太多部了，YouTube 暫時不讓上傳，明天再試。",
            "youtubeSignupRequired": "這個 Google 帳號還沒有 YouTube 頻道：先到 YouTube 建立頻道再試。",
            "forbidden": "沒有權限：請重新登入 Google，並確認勾選了所有權限。",
            "accessNotConfigured": "Google Cloud 專案還沒啟用這個 API：到「API 和服務」→「程式庫」啟用 "
                                   "YouTube Data API v3 和 Google Drive API。",
            "SERVICE_DISABLED": "Google Cloud 專案還沒啟用這個 API：到「API 和服務」→「程式庫」啟用 "
                                "YouTube Data API v3 和 Google Drive API。",
        }
        for k, v in hints.items():
            if k == reason or k in msg or k in json.dumps(js):
                return f"{v}（{msg}）"
        return f"HTTP {status}：{msg or reason}"
    if isinstance(err, str):
        return f"HTTP {status}：{err} {js.get('error_description', '')}"
    return f"HTTP {status}：{body[:200].decode('utf-8', 'replace')}"


# ═════════════ Google（YouTube、雲端硬碟） ═════════════
# Google 不允許 YouTube 和雲端硬碟權限在同一次授權裡要求，所以分兩次授權、分開存登入資料
GOOGLE_SCOPES = {"yt": ["https://www.googleapis.com/auth/youtube.upload",
                        "https://www.googleapis.com/auth/youtube.force-ssl"],   # force-ssl：上傳字幕要用
                 "drive": ["https://www.googleapis.com/auth/drive.file"]}
# 電視裝置授權只允許這組（沒有 force-ssl，所以不能上傳字幕；要上傳字幕請用「貼上網址」方式登入）
GOOGLE_SCOPES_DEVICE = {"yt": ["https://www.googleapis.com/auth/youtube.upload",
                               "https://www.googleapis.com/auth/youtube"],
                        "drive": ["https://www.googleapis.com/auth/drive.file"]}
GOOGLE_NAMES = {"yt": "YouTube", "drive": "雲端硬碟"}
_G_CLIENT = "google_client.json"
_G_TOKEN = {"yt": "google_token.json", "drive": "google_token_drive.json"}
_g_lock = threading.Lock()


def google_client():
    try:
        js = json.loads((conf_dir() / _G_CLIENT).read_text("utf-8"))
        return js["client_id"], js["client_secret"]
    except (OSError, ValueError, KeyError):
        return None


def set_google_client(path):
    """讀 Google Cloud 下載的 client_secret_xxx.json"""
    js = json.loads(Path(path).read_text("utf-8"))
    c = js.get("installed") or js.get("web") or js
    if "client_id" not in c or "client_secret" not in c:
        raise ValueError("這不是 OAuth 用戶端的 JSON 檔（找不到 client_id）。請在「憑證」下載「電視與受限輸入裝置」類型的 JSON。")
    if "web" in js:
        raise ValueError("這是「網頁應用程式」的憑證，請改建立「電視與受限輸入裝置」類型的 OAuth 用戶端。")
    (conf_dir() / _G_CLIENT).write_text(json.dumps({"client_id": c["client_id"],
                                                    "client_secret": c["client_secret"]}), "utf-8")


def _g_save(part, tok):
    (conf_dir() / _G_TOKEN[part]).write_text(json.dumps(tok), "utf-8")


def _g_load(part):
    try:
        return json.loads((conf_dir() / _G_TOKEN[part]).read_text("utf-8"))
    except (OSError, ValueError):
        return None


def _g_forget(part):
    try:
        (conf_dir() / _G_TOKEN[part]).unlink()
    except OSError:
        pass


def google_logged_in(part):
    t = _g_load(part)
    return bool(t and t.get("refresh_token"))


def google_missing():
    """還沒登入的部分：["yt", "drive"] 的子集合"""
    return [p for p in GOOGLE_SCOPES if not google_logged_in(p)]


def google_logout():
    _yt_new_lists.clear()
    for part in GOOGLE_SCOPES:
        t = _g_load(part)
        if t and t.get("refresh_token"):
            try:
                Http.req("POST", "https://oauth2.googleapis.com/revoke",
                         urllib.parse.urlencode({"token": t["refresh_token"]}).encode(),
                         {"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
            except Exception:
                pass
        _g_forget(part)


def google_login(open_url, part, cancel=lambda: False, timeout=300):
    """在瀏覽器授權 YouTube 或雲端硬碟；本機開一個臨時網址接收登入結果（PKCE）"""
    cl = google_client()
    if not cl:
        raise NeedLogin("還沒設定 Google 憑證檔")
    cid, secret = cl
    verifier = _rand(48)
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    state = _rand(16)
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(5)
    srv.settimeout(1)
    redirect = f"http://127.0.0.1:{srv.getsockname()[1]}"
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": redirect, "response_type": "code", "scope": " ".join(GOOGLE_SCOPES[part]),
        "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        "access_type": "offline", "prompt": "consent"})
    open_url(url)
    code, err, t0 = None, None, time.time()
    try:
        while code is None and err is None:
            if cancel():
                raise Cancelled()
            if time.time() - t0 > timeout:
                raise RuntimeError("等太久沒有完成登入（5 分鐘），請再試一次。")
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            with conn:
                conn.settimeout(10)
                try:
                    head = conn.recv(8192).decode("latin-1", "replace")
                except OSError:
                    continue
                path = head.split(" ")[1] if head.count(" ") >= 2 else "/"
                q = urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)
                if "code" in q or "error" in q:
                    if q.get("state", [""])[0] != state:
                        err = "登入結果不符（state 不一致），請再試一次。"
                    elif "error" in q:
                        err = "登入被取消或拒絕：" + q["error"][0]
                    else:
                        code = q["code"][0]
                    ok = code is not None
                    page = (f"<h2>✔ {GOOGLE_NAMES[part]} 授權完成，可以關閉這個分頁，回到奇奇828 影片工具。</h2>" if ok
                            else f"<h2>✘ 登入失敗：{err}</h2>")
                    body = f"<html><head><meta charset='utf-8'></head><body style='font-family:sans-serif'>{page}</body></html>".encode()
                    conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: "
                                 + str(len(body)).encode() + b"\r\nConnection: close\r\n\r\n" + body)
                else:
                    conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    finally:
        srv.close()
    if err:
        raise RuntimeError(err)
    st, _, body = Http.req("POST", "https://oauth2.googleapis.com/token", urllib.parse.urlencode({
        "code": code, "client_id": cid, "client_secret": secret, "redirect_uri": redirect,
        "grant_type": "authorization_code", "code_verifier": verifier}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"})
    js = Http.js(body)
    if st != 200 or "access_token" not in js:
        raise RuntimeError("Google 登入失敗：" + google_error(st, body))
    granted = js.get("scope", "")
    tok = {"access_token": js["access_token"], "refresh_token": js.get("refresh_token"),
           "expires_at": time.time() + int(js.get("expires_in", 3600)) - 60, "scope": granted}
    missing = [s.rsplit("/", 1)[-1] for s in GOOGLE_SCOPES[part] if s not in granted]
    if len(missing) < len(GOOGLE_SCOPES[part]):
        _g_save(part, tok)
    return missing


def google_token(part):
    with _g_lock:
        t = _g_load(part)
        if not t or not t.get("refresh_token"):
            raise NeedLogin(f"還沒登入 Google（{GOOGLE_NAMES[part]}）")
        if t.get("access_token") and time.time() < t.get("expires_at", 0):
            return t["access_token"]
        cl = google_client()
        if not cl:
            raise NeedLogin("還沒設定 Google 憑證檔")
        st, _, body = Http.req("POST", "https://oauth2.googleapis.com/token", urllib.parse.urlencode({
            "client_id": cl[0], "client_secret": cl[1], "refresh_token": t["refresh_token"],
            "grant_type": "refresh_token"}).encode(), {"Content-Type": "application/x-www-form-urlencoded"})
        js = Http.js(body)
        if st != 200 or "access_token" not in js:
            if js.get("error") == "invalid_grant":
                _g_forget(part)
                raise NeedLogin("Google 登入已過期，請重新登入。（如果每 7 天就過期一次，請到 Google Cloud "
                                "把 OAuth 應用程式「發布」成正式版）")
            raise RuntimeError("Google 驗證失敗：" + google_error(st, body))
        t["access_token"] = js["access_token"]
        t["expires_at"] = time.time() + int(js.get("expires_in", 3600)) - 60
        _g_save(part, t)
        return t["access_token"]


def _g_call(method, url, data=None, headers=None):
    part = "drive" if "/drive/" in urllib.parse.urlsplit(url).path else "yt"
    h = {"Authorization": "Bearer " + google_token(part)}
    h.update(headers or {})
    make = data if callable(data) else (lambda: data)    # 串流內容要能重新產生，重試時才有東西可傳
    st, hd, body = Http.req(method, url, make(), h)
    if st == 401:
        t = _g_load(part) or {}
        t["expires_at"] = 0
        _g_save(part, t)
        h["Authorization"] = "Bearer " + google_token(part)
        st, hd, body = Http.req(method, url, make(), h)
    return st, hd, body


def google_account():
    """回傳 (YouTube 頻道名稱或 None, 說明)"""
    st, _, body = _g_call("GET", "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true")
    js = Http.js(body)
    if st == 200:
        items = js.get("items") or []
        return (items[0]["snippet"]["title"] if items else None), ("" if items else "這個帳號沒有 YouTube 頻道")
    return None, google_error(st, body)


def _received(headers):
    """308 回應的 Range 標頭 → Google 已經收到幾個位元組"""
    r = headers.get("Range")
    return int(r.rsplit("-", 1)[1]) + 1 if r else 0


def resumable_upload(init_url, meta, path, ctype, progress=None, cancel=lambda: False, block=4 << 20):   # 每次讀 4MB（較省 CPU）
    """Google 的續傳上傳：整個檔案用一條連線連續傳（分段傳每段都要重新連線、等回應，比較慢）；
    網路斷掉會問 Google 收到哪裡，從那裡繼續"""
    size = os.path.getsize(path)
    st, hd, body = _g_call("POST", init_url, meta, {"X-Upload-Content-Type": ctype,
                                                   "X-Upload-Content-Length": str(size)})
    if st not in (200, 201) or not hd.get("Location"):
        raise RuntimeError(google_error(st, body))
    loc = hd["Location"]
    off, t0, fails = 0, time.time(), 0

    def stream(start):
        with open(path, "rb") as f:
            f.seek(start)
            sent = start
            while sent < size:
                if cancel():
                    raise Cancelled()
                data = f.read(min(block, size - sent))
                if not data:
                    raise RuntimeError("檔案在上傳途中變小了，請確認檔案已經寫入完成再上傳。")
                yield data
                sent += len(data)
                if progress:
                    progress(sent, size, sent / max(0.1, time.time() - t0))

    while True:
        if cancel():
            raise Cancelled()
        rng = f"bytes {off}-{size - 1}/{size}" if size else "bytes */0"
        try:
            st, hd, body = _g_call("PUT", loc, (lambda start=off: stream(start)) if size else b"",
                                   {"Content-Range": rng, "Content-Type": ctype, "Content-Length": str(size - off)})
        except OSError as e:                    # URLError、逾時、連線中斷
            st, hd, body = 0, {}, str(e).encode()
        if st in (200, 201):
            return Http.js(body)
        if st == 308:                           # 只收了一部分，接著傳
            got = _received(hd)
            if got > off:
                off, fails = got, 0
                continue
        if st not in (0, 308, 500, 502, 503, 504) or fails >= 8:
            raise RuntimeError(google_error(st, body))
        fails += 1
        time.sleep(min(60, 2 ** fails + random.random()))
        try:
            st, hd, body = _g_call("PUT", loc, b"", {"Content-Range": f"bytes */{size}"})
        except OSError:
            continue                            # 還連不上，下一輪再試
        if st in (200, 201):
            return Http.js(body)
        if st == 308:
            got = _received(hd)
            if got > off:
                off, fails = got, 0             # 有進展就重新計算失敗次數


YT_CATEGORIES = [("人物與網誌", "22"), ("遊戲", "20"), ("娛樂", "24"), ("音樂", "10"), ("電影與動畫", "1"),
                 ("教育", "27"), ("科學與技術", "28"), ("旅遊與活動", "19"), ("運動", "17"), ("寵物與動物", "15"),
                 ("喜劇", "23"), ("新聞與政治", "25"), ("DIY 與生活風格", "26"), ("汽車", "2")]
YT_PRIVACY = [("公開", "public"), ("不公開（有連結的人可看）", "unlisted"), ("私人", "private")]
# 影片語言（第一個是預設）
YT_LANGS = [("中文（台灣）", "zh-TW"), ("中文（香港）", "zh-HK"), ("中文（中國）", "zh-CN"), ("粵語", "yue"),
            ("英文", "en"), ("日文", "ja"), ("韓文", "ko"), ("不指定", "")]


_yt_new_lists = {}          # 剛建立的播放清單（YouTube 清單查詢會慢一點才看得到，避免重複建立）


def _is_timeout(e):
    import socket
    txt = str(e).lower()
    return isinstance(e, (socket.timeout, TimeoutError)) or "timed out" in txt or "timeout" in txt


def youtube_playlists():
    """回傳自己頻道的播放清單 [(名稱, ID)]"""
    out, page = [], ""
    while True:
        q = {"part": "snippet", "mine": "true", "maxResults": 50}
        if page:
            q["pageToken"] = page
        for attempt in range(3):           # 網路逾時就再試（每次多等一點）
            try:
                st, _, body = _g_call("GET", "https://www.googleapis.com/youtube/v3/playlists?" + urllib.parse.urlencode(q))
                break
            except Exception as e:
                if attempt == 2 or not _is_timeout(e):
                    raise
                time.sleep(3 * (attempt + 1))
        if st != 200:
            raise RuntimeError(google_error(st, body))
        js = Http.js(body)
        out += [(i["snippet"]["title"], i["id"]) for i in js.get("items") or []]
        page = js.get("nextPageToken")
        if not page:
            return out


def youtube_add_to_playlist(vid, name, privacy="unlisted"):
    """把影片加到指定名稱的播放清單；沒有這個清單就建立一個。回傳是否新建立了清單"""
    pid = _yt_new_lists.get(name) or next((i for t, i in youtube_playlists() if t == name), None)
    created = not pid
    if created:
        st, _, body = _g_call("POST", "https://www.googleapis.com/youtube/v3/playlists?part=snippet,status",
                              {"snippet": {"title": name}, "status": {"privacyStatus": privacy}})
        if st != 200:
            raise RuntimeError(google_error(st, body))
        pid = _yt_new_lists[name] = Http.js(body)["id"]
    st, _, body = _g_call("POST", "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
                          {"snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": vid}}})
    if st != 200:
        raise RuntimeError(google_error(st, body))
    return created


def youtube_upload(path, title, desc, tags, category="22", privacy="unlisted", kids=False, subtitle=None,
                   sub_lang=None, thumbnail=None, progress=None, cancel=lambda: False, log=print, playlist="",
                   language="zh-TW"):
    title = re.sub(r"[<>]", "", title).strip()[:100] or Path(path).stem[:100]
    desc = re.sub(r"[<>]", "", desc)[:5000]
    tags = [t for t in tags if t][:30]
    meta = {"snippet": {"title": title, "description": desc, "tags": tags, "categoryId": str(category)},
            "status": {"privacyStatus": privacy, "selfDeclaredMadeForKids": bool(kids)}}
    if language:                    # 標題／說明的語言、影片裡說的語言
        meta["snippet"]["defaultLanguage"] = language
        meta["snippet"]["defaultAudioLanguage"] = language
    sub_lang = sub_lang or language or "zh-Hant"      # 附上的字幕跟著影片語言
    js = resumable_upload("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
                          meta, path, "video/*", progress, cancel)
    vid = js.get("id")
    if not vid:
        raise RuntimeError("YouTube 沒有回傳影片 ID：" + json.dumps(js)[:200])
    link = f"https://youtu.be/{vid}"
    if language:
        # 讀回來確認 YouTube 有記下影片語言（官方文件沒把它列為可設定欄位，所以要檢查）
        try:
            st, _, body = _g_call("GET", f"https://www.googleapis.com/youtube/v3/videos?part=snippet&id={vid}")
            got = ((Http.js(body).get("items") or [{}])[0].get("snippet") or {}) if st == 200 else {}
            name = next((n for n, c in YT_LANGS if c == language), language)
            if str(got.get("defaultAudioLanguage", "")).lower() == language.lower():
                log(f"  ✔ 影片語言：{name}")
            elif got:
                log(f"  ⚠ YouTube 沒有記下影片語言（{name}），請到 YouTube Studio 確認。")
        except Exception as e:
            log(f"  ⚠ 無法確認影片語言：{e}")
    if thumbnail and Path(thumbnail).is_file():
        data = Path(thumbnail).read_bytes()
        if len(data) > 2 << 20:
            log("⚠ 縮圖超過 2 MB，略過")
        else:
            ct = "image/png" if str(thumbnail).lower().endswith(".png") else "image/jpeg"
            st, _, body = _g_call("POST", f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={vid}"
                                          "&uploadType=media", data, {"Content-Type": ct})
            log("  ✔ 縮圖已設定" if st == 200 else "  ⚠ 縮圖設定失敗（自訂縮圖需要先在 YouTube 驗證電話）："
                + google_error(st, body))
    if subtitle and Path(subtitle).is_file():
        b = "vt" + _rand(12)
        meta = json.dumps({"snippet": {"videoId": vid, "language": sub_lang, "name": "", "isDraft": False}})
        body = (f"--{b}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{meta}\r\n"
                f"--{b}\r\nContent-Type: application/octet-stream\r\n\r\n").encode() + \
            Path(subtitle).read_bytes() + f"\r\n--{b}--\r\n".encode()
        st, _, rb = _g_call("POST", "https://www.googleapis.com/upload/youtube/v3/captions?uploadType=multipart&part=snippet",
                            body, {"Content-Type": f"multipart/related; boundary={b}"})
        if st == 200:
            log(f"  ✔ 字幕已上傳：{Path(subtitle).name}")
        elif st == 403 and "scope" in rb.decode("utf-8", "replace").lower():
            log("  ⚠ 字幕上傳失敗：目前的 YouTube 登入沒有上傳字幕的權限（用「電視裝置代碼」登入的帳號不能傳字幕）。"
                "影片已上傳成功；字幕檔在原資料夾（已上傳／同名 .srt）。要自動附字幕，請到 ⚙ 設定 → YouTube 登出後，"
                "改用「貼上網址」方式重新登入。")
        else:
            log("  ⚠ 字幕上傳失敗：" + google_error(st, rb))
    playlist = re.sub(r"[<>]", "", playlist).strip()[:150]
    if playlist:
        # 影片已經傳上去了，加清單失敗只提醒，不能算上傳失敗（否則重試會傳出第二支）
        try:
            created = youtube_add_to_playlist(vid, playlist, privacy)
            log(f"  ✔ 已{'建立並' if created else ''}加入播放清單：{playlist}")
        except Exception as e:
            log(f"  ⚠ 加入播放清單失敗：{e}")
    return link


def drive_folder(name):
    q = (f"name = '{name.replace(chr(39), chr(92) + chr(39))}' and mimeType = 'application/vnd.google-apps.folder'"
         " and trashed = false")
    st, _, body = _g_call("GET", "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(
        {"q": q, "fields": "files(id,name)", "spaces": "drive"}))
    if st != 200:
        raise RuntimeError(google_error(st, body))
    files = Http.js(body).get("files") or []
    if files:
        return files[0]["id"]
    st, _, body = _g_call("POST", "https://www.googleapis.com/drive/v3/files?fields=id",
                          {"name": name, "mimeType": "application/vnd.google-apps.folder"})
    if st != 200:
        raise RuntimeError(google_error(st, body))
    return Http.js(body)["id"]


def drive_upload(path, folder="VideoTool", share=False, progress=None, cancel=lambda: False, log=print):
    import mimetypes
    fid = drive_folder(folder or "VideoTool")
    ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    js = resumable_upload("https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,webViewLink",
                          {"name": Path(path).name, "parents": [fid]}, path, ctype, progress, cancel)
    link = js.get("webViewLink") or f"https://drive.google.com/file/d/{js.get('id')}/view"
    if share and js.get("id"):
        st, _, body = _g_call("POST", f"https://www.googleapis.com/drive/v3/files/{js['id']}/permissions",
                              {"role": "reader", "type": "anyone"})
        log("  ✔ 已開啟「知道連結的人都能看」" if st == 200 else "  ⚠ 分享設定失敗：" + google_error(st, body))
    return link


# ═════════════ B 站 ═════════════
_B_FILE = "bilibili.json"
_TV_KEY, _TV_SEC = "4409e2ce8ffd12b8", "59b43e04ad6965f34319062b478f83dd"
BILI_TIDS = [("日常", 21), ("單機遊戲", 17), ("網路遊戲", 65), ("手機遊戲", 172), ("電子競技", 171), ("搞笑", 138),
             ("美食製作", 76), ("動物圈", 218), ("翻唱", 31), ("演奏", 59), ("科學科普", 201), ("野生技能協會", 122),
             ("影視雜談", 182), ("運動綜合", 238), ("出行", 250), ("三農", 251)]


def _tv_sign(params):
    params["sign"] = hashlib.md5((urllib.parse.urlencode(params) + _TV_SEC).encode()).hexdigest()
    return urllib.parse.urlencode(params).encode()


def bili_qr_start():
    st, _, body = Http.req("POST", "https://passport.bilibili.com/x/passport-tv-login/qrcode/auth_code",
                           _tv_sign({"appkey": _TV_KEY, "local_id": "0", "ts": str(int(time.time()))}),
                           {"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
    js = Http.js(body)
    if js.get("code") != 0:
        raise RuntimeError(f"B 站產生 QR Code 失敗：{js.get('message') or st}")
    return js["data"]["url"], js["data"]["auth_code"]


def bili_qr_poll(auth_code):
    """回傳 ('ok', 名稱) / ('wait', 說明) / ('expired', 說明)"""
    st, _, body = Http.req("POST", "https://passport.bilibili.com/x/passport-tv-login/qrcode/poll",
                           _tv_sign({"appkey": _TV_KEY, "auth_code": auth_code, "local_id": "0",
                                     "ts": str(int(time.time()))}),
                           {"Content-Type": "application/x-www-form-urlencoded"}, timeout=30)
    js = Http.js(body)
    c = js.get("code")
    if c == 0:
        (conf_dir() / _B_FILE).write_text(json.dumps(js["data"], ensure_ascii=False), "utf-8")
        return "ok", bili_user() or "已登入"
    if c == 86038:
        return "expired", "QR Code 已過期，請重新產生"
    if c == 86090:
        return "wait", "已掃描，請在手機上按「確認登入」"
    return "wait", "請用 B 站 App 掃描（App 首頁左上角 → 掃一掃）"


def _b_cookies():
    try:
        d = json.loads((conf_dir() / _B_FILE).read_text("utf-8"))
        return {c["name"]: c["value"] for c in d["cookie_info"]["cookies"]}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    # 手機版：在 App 的「登入網站」登入 B 站後，登入狀態存在 cookies.txt
    home = os.environ.get("VT_HOME")
    if home:
        ck = {}
        try:
            for line in (Path(home) / "cookies.txt").read_text("utf-8").splitlines():
                f = line.split("\t")
                if len(f) >= 7 and "bilibili.com" in f[0]:
                    ck[f[5]] = f[6].strip()
        except OSError:
            pass
        return ck
    return {}


def bili_logged_in():
    return bool(_b_cookies().get("SESSDATA"))


def bili_logout():
    try:
        (conf_dir() / _B_FILE).unlink()
    except OSError:
        pass


def _b_headers(extra=None):
    ck = _b_cookies()
    if not ck.get("SESSDATA"):
        raise NeedLogin("還沒登入 B 站")
    h = {"Cookie": "; ".join(f"{k}={v}" for k, v in ck.items()), "Referer": "https://member.bilibili.com/",
         "Origin": "https://member.bilibili.com"}
    h.update(extra or {})
    return h


def bili_user():
    st, _, body = Http.req("GET", "https://api.bilibili.com/x/web-interface/nav", headers=_b_headers(), timeout=15)
    d = Http.js(body).get("data") or {}
    if not d.get("isLogin"):
        return None
    return d.get("uname")


def _bili_line():
    """測試哪條上傳線路最快"""
    default = "upcdn=bda2&probe_version=20221109"
    try:
        st, _, body = Http.req("GET", "https://member.bilibili.com/preupload?r=probe", headers=_b_headers(), timeout=10)
        lines = [ln for ln in (Http.js(body).get("lines") or []) if ln.get("os") == "upos"]
        best, cost = None, 1e9
        for ln in lines[:6]:
            t = time.time()
            try:
                Http.req("GET", "https:" + ln["probe_url"], timeout=6)
            except Exception:
                continue
            if time.time() - t < cost:
                best, cost = ln, time.time() - t
        return best["query"] if best else default
    except Exception:
        return default


def _bili_put_file(path, progress, cancel, log, threads=3):
    size = os.path.getsize(path)
    name = Path(path).name
    q = _bili_line()
    st, _, body = Http.req("GET", f"https://member.bilibili.com/preupload?{q}&" + urllib.parse.urlencode({
        "r": "upos", "profile": "ugcupos/bup", "ssl": 0, "version": "2.8.12", "build": 2081200,
        "name": name, "size": size}), headers=_b_headers(), timeout=20)
    ret = Http.js(body)
    if ret.get("OK") != 1 or not ret.get("endpoint"):
        raise RuntimeError(f"B 站拒絕上傳：{ret.get('message') or body[:200].decode('utf-8', 'replace')}")
    url = f"https:{ret['endpoint']}/{ret['upos_uri'].replace('upos://', '')}"
    auth = {"X-Upos-Auth": ret["auth"]}
    st, _, body = Http.req("POST", url + "?uploads&output=json", b"", auth, timeout=30)
    upload_id = Http.js(body).get("upload_id")
    if not upload_id:
        raise RuntimeError(f"B 站上傳初始化失敗：HTTP {st}")
    csize = int(ret.get("chunk_size") or 10 << 20)
    n = (size + csize - 1) // csize
    nxt, done, sent, errs = [0], [0], [0], []
    lock, t0 = threading.Lock(), time.time()

    def worker():
        with open(path, "rb") as f:
            while True:
                with lock:
                    i = nxt[0]
                    nxt[0] += 1
                if i >= n or errs or cancel():
                    return
                f.seek(i * csize)
                data = f.read(csize)
                qs = urllib.parse.urlencode({"partNumber": i + 1, "uploadId": upload_id, "chunk": i, "chunks": n,
                                             "size": len(data), "start": i * csize, "end": i * csize + len(data),
                                             "total": size})
                for k in range(8):
                    if cancel():
                        return
                    try:
                        st, _, _b = Http.req("PUT", f"{url}?{qs}", data, auth, timeout=120)
                        if st == 200:
                            break
                    except Exception:
                        st = 0
                    time.sleep(min(30, 2 ** k))
                else:
                    errs.append(f"第 {i + 1}/{n} 段上傳失敗（HTTP {st}）")
                    return
                with lock:
                    done[0] += 1
                    sent[0] += len(data)
                    if progress:
                        progress(sent[0], size, sent[0] / max(0.1, time.time() - t0))
    ts = [threading.Thread(target=worker, daemon=True) for _ in range(threads)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    if cancel():
        raise Cancelled()
    if errs:
        raise RuntimeError(errs[0])
    parts = {"parts": [{"partNumber": i + 1, "eTag": "etag"} for i in range(n)]}
    qs = urllib.parse.urlencode({"name": name, "uploadId": upload_id, "biz_id": ret["biz_id"], "output": "json",
                                 "profile": "ugcupos/bup"})
    for k in range(5):
        st, _, body = Http.req("POST", f"{url}?{qs}", parts, auth, timeout=60)
        if Http.js(body).get("OK") == 1:
            return Path(ret["upos_uri"]).stem
        log(f"  合併分段時出了問題，重試 {k + 1}…")
        time.sleep(10)
    raise RuntimeError("B 站合併上傳的分段失敗")


def make_cover(video, ffmpeg, ffprobe, out):
    """從影片 10% 的位置截一張 16:10 的封面"""
    try:
        r = subprocess.run([ffprobe, "-v", "error",
                            "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                           capture_output=True, text=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        t = float(r.stdout.strip()) * 0.1
    except Exception:
        t = 3
    subprocess.run([ffmpeg, "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                    "-vf", "crop='if(gt(iw/ih,1.6),ih*1.6,iw)':'if(gt(iw/ih,1.6),ih,iw/1.6)',scale=1146:716",
                    "-q:v", "3", str(out)], capture_output=True, timeout=120,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return out if Path(out).is_file() else None


def bili_cover(img, ffmpeg, tmp):
    """上傳封面；圖片先裁成 16:10"""
    out = Path(tmp) / "bili_cover.jpg"
    subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(img), "-vf",
                    "crop='if(gt(iw/ih,1.6),ih*1.6,iw)':'if(gt(iw/ih,1.6),ih,iw/1.6)',scale=1146:716",
                    "-q:v", "3", str(out)], capture_output=True, timeout=60,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    data = out.read_bytes() if out.is_file() else Path(img).read_bytes()
    form = urllib.parse.urlencode({"cover": "data:image/jpeg;base64," + base64.b64encode(data).decode(),
                                   "csrf": _b_cookies().get("bili_jct", "")}).encode()
    st, _, body = Http.req("POST", "https://member.bilibili.com/x/vu/web/cover/up", form,
                           _b_headers({"Content-Type": "application/x-www-form-urlencoded"}), timeout=60)
    js = Http.js(body)
    if not (js.get("data") or {}).get("url"):
        raise RuntimeError(f"封面上傳失敗：{js.get('message') or st}")
    return js["data"]["url"]


def bili_upload(path, title, desc, tags, tid=21, copyright=1, source="", cover=None, ffmpeg="ffmpeg",
                ffprobe="ffprobe", tmp=None,
                progress=None, cancel=lambda: False, log=print):
    tmp = Path(tmp or conf_dir())
    if not bili_user():
        raise NeedLogin("B 站登入已過期，請重新掃碼登入。")
    log("  連線 B 站上傳伺服器…")
    fname = _bili_put_file(path, progress, cancel, log)
    log("  影片已上傳，準備封面…")
    if not (cover and Path(cover).is_file()):
        cover = make_cover(path, ffmpeg, ffprobe, tmp / "bili_frame.jpg")
    cover_url = bili_cover(cover, ffmpeg, tmp) if cover else ""
    tags = [t.strip()[:20] for t in tags if t.strip()][:10] or ["日常"]
    data = {"copyright": int(copyright), "source": (source or "")[:200] if int(copyright) == 2 else "",
            "tid": int(tid), "cover": cover_url, "title": (title or Path(path).stem).strip()[:80],
            "desc_format_id": 0, "desc": (desc or "")[:2000], "dynamic": "", "subtitle": {"open": 0, "lan": ""},
            "tag": ",".join(tags), "videos": [{"title": Path(path).stem[:80], "filename": fname, "desc": ""}]}
    Http.req("GET", "https://member.bilibili.com/x/geetest/pre/add", headers=_b_headers(), timeout=15)
    st, _, body = Http.req("POST", f"https://member.bilibili.com/x/vu/web/add?csrf={_b_cookies().get('bili_jct', '')}",
                           data, _b_headers(), timeout=30)
    js = Http.js(body)
    if js.get("code") != 0:
        msg = js.get("message") or f"HTTP {st}"
        if js.get("code") == 21070:
            msg += "（投稿太頻繁，請稍後再試）"
        raise RuntimeError(f"B 站投稿失敗：{msg}（代碼 {js.get('code')}）")
    bvid = (js.get("data") or {}).get("bvid")
    return f"https://www.bilibili.com/video/{bvid}" if bvid else "https://member.bilibili.com/platform/upload-manager/article"


# ───────── NAS 網頁版：Google 登入改成「貼上網址」（不需要在 Google 後台加網址）─────────
# 電腦版的 Google 登入會在本機開一個臨時網址接收結果；NAS 的瀏覽器在別台電腦，
# 所以這裡讓 Google 把結果導到 127.0.0.1（會顯示無法連線），使用者把網址列整段貼回網頁即可。
G_REDIRECT = "http://127.0.0.1:53682"
_G_PENDING = {}


def google_web_start(part):
    cl = google_client()
    if not cl:
        raise NeedLogin("還沒設定 Google 憑證檔")
    verifier = _rand(48)
    challenge = _b64url(hashlib.sha256(verifier.encode()).digest())
    state = _rand(16)
    _G_PENDING[part] = (verifier, state)
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cl[0], "redirect_uri": G_REDIRECT, "response_type": "code",
        "scope": " ".join(GOOGLE_SCOPES[part]), "code_challenge": challenge, "code_challenge_method": "S256",
        "state": state, "access_type": "offline", "prompt": "consent"})


def google_web_finish(part, pasted):
    pend = _G_PENDING.pop(part, None)
    if not pend:
        raise RuntimeError("請先按「取得登入網址」，再把登入後的網址貼回來")
    verifier, state = pend
    q = urllib.parse.parse_qs(urllib.parse.urlparse((pasted or "").strip()).query)
    if q.get("error"):
        raise RuntimeError("Google 登入被取消或失敗：" + q["error"][0])
    if q.get("state", [""])[0] != state or not q.get("code"):
        raise RuntimeError("網址不對：請複製「登入後頁面」的完整網址（會以 127.0.0.1 開頭，內容有 code= 和 state=）")
    cid, secret = google_client()
    st, _, body = Http.req("POST", "https://oauth2.googleapis.com/token", urllib.parse.urlencode({
        "code": q["code"][0], "client_id": cid, "client_secret": secret, "redirect_uri": G_REDIRECT,
        "grant_type": "authorization_code", "code_verifier": verifier}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"})
    js = Http.js(body)
    if st != 200 or "access_token" not in js:
        raise RuntimeError("Google 登入失敗：" + google_error(st, body))
    granted = js.get("scope", "")
    tok = {"access_token": js["access_token"], "refresh_token": js.get("refresh_token"),
           "expires_at": time.time() + int(js.get("expires_in", 3600)) - 60, "scope": granted}
    missing = [s.rsplit("/", 1)[-1] for s in GOOGLE_SCOPES[part] if s not in granted]
    if len(missing) < len(GOOGLE_SCOPES[part]):
        _g_save(part, tok)
    if missing:
        raise RuntimeError("授權時沒有勾選全部權限（缺：" + "、".join(missing) + "），請重新登入並全部勾選")
    return True


# ───────── NAS 網頁版：裝置授權流程（顯示代碼，到 google.com/device 輸入即可）─────────
_G_DEVICE = {}


def google_device_start(part):
    cl = google_client()
    if not cl:
        raise NeedLogin("還沒設定 Google 憑證檔")
    st, _, body = Http.req("POST", "https://oauth2.googleapis.com/device/code", urllib.parse.urlencode({
        "client_id": cl[0], "scope": " ".join(GOOGLE_SCOPES_DEVICE[part])}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"})
    js = Http.js(body)
    if st != 200 or "device_code" not in js:
        raise RuntimeError("無法開始 Google 登入：" + google_error(st, body) +
                           "（請確認憑證是「電視與受限輸入裝置」類型）")
    _G_DEVICE[part] = {"code": js["device_code"], "interval": int(js.get("interval", 5)),
                       "expires": time.time() + int(js.get("expires_in", 1800))}
    return {"user_code": js["user_code"], "url": js.get("verification_url", "https://www.google.com/device")}


def google_device_poll(part):
    """回傳 ('ok', 缺少的權限清單) / ('wait', 說明) / ('expired', 說明) / ('denied', 說明)"""
    p = _G_DEVICE.get(part)
    if not p:
        return "expired", "請先按「登入 Google」取得代碼"
    if time.time() > p["expires"]:
        _G_DEVICE.pop(part, None)
        return "expired", "代碼已過期，請重新產生"
    cl = google_client()
    st, _, body = Http.req("POST", "https://oauth2.googleapis.com/token", urllib.parse.urlencode({
        "client_id": cl[0], "client_secret": cl[1], "device_code": p["code"],
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code"}).encode(),
        {"Content-Type": "application/x-www-form-urlencoded"})
    js = Http.js(body)
    err = js.get("error")
    if err in ("authorization_pending", "slow_down"):
        return "wait", "請到 google.com/device 輸入代碼並按同意"
    if err == "access_denied":
        _G_DEVICE.pop(part, None)
        return "denied", "你拒絕了授權，或沒有勾選全部權限"
    if err == "expired_token":
        _G_DEVICE.pop(part, None)
        return "expired", "代碼已過期，請重新產生"
    if st != 200 or "access_token" not in js:
        _G_DEVICE.pop(part, None)
        return "denied", "Google 登入失敗：" + google_error(st, body)
    _G_DEVICE.pop(part, None)
    granted = js.get("scope", "")
    tok = {"access_token": js["access_token"], "refresh_token": js.get("refresh_token"),
           "expires_at": time.time() + int(js.get("expires_in", 3600)) - 60, "scope": granted}
    missing = [s.rsplit("/", 1)[-1] for s in GOOGLE_SCOPES_DEVICE[part] if s not in granted]
    if len(missing) < len(GOOGLE_SCOPES_DEVICE[part]):
        _g_save(part, tok)
    if missing:
        return "denied", "授權時沒有勾選全部權限（缺：" + "、".join(missing) + "），請重新登入"
    return "ok", ""
