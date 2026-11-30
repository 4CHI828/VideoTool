"""
奇奇828 影片工具 — 用電腦裡的 Edge／Chrome（背景、看不到視窗）開網頁取資料（browser_grab.py）

抖音等網站會檢查「是不是真的瀏覽器」，程式直接連線常被擋。這裡用 Chrome DevTools Protocol：
1. 用暫時的設定檔開一個看不到的 Edge／Chrome，打開網址
2. 在網頁裡執行 JavaScript（網頁本身會自動幫請求加上簽章）取回資料
3. 用完關掉瀏覽器、刪除暫時設定檔（不會動到你平常的瀏覽器資料）
只用標準函式庫（自己實作最小的 WebSocket 用戶端）。
"""

import base64
import json
import os
import shutil
import socket
try:
    import struct
except ImportError:          # 打包的程式裡沒有 struct.py，用內建的 _struct
    import _struct as struct
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}


def find_browser():
    """找 Edge（Windows 一定有）或 Chrome"""
    cands = []
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
            if base:
                cands += [Path(base) / "Microsoft/Edge/Application/msedge.exe",
                          Path(base) / "Google/Chrome/Application/chrome.exe"]
    else:
        cands += [Path(p) for p in ("/usr/bin/microsoft-edge", "/usr/bin/google-chrome", "/usr/bin/chromium",
                                    "/usr/bin/chromium-browser")]
    for c in cands:
        if c.is_file():
            return c
    for name in ("msedge", "chrome", "google-chrome", "chromium"):
        p = shutil.which(name)
        if p:
            return Path(p)
    return None


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _WS:
    """最小的 WebSocket 用戶端（只支援文字訊息，夠 DevTools 使用）"""

    def __init__(self, url, timeout=30):
        assert url.startswith("ws://")
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.sock = socket.create_connection((host, int(port or 80)), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET /{path} HTTP/1.1\r\nHost: {hostport}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise OSError("WebSocket 連線被關閉")
            buf += chunk
        head, _, self.rest = buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0]:
            raise OSError("WebSocket 握手失敗：" + head.split(b"\r\n")[0].decode(errors="replace"))

    def _recv_exact(self, n):
        out = b""
        if self.rest:
            out, self.rest = self.rest[:n], self.rest[n:]
        while len(out) < n:
            chunk = self.sock.recv(max(65536, n - len(out)))
            if not chunk:
                raise OSError("WebSocket 連線被關閉")
            out += chunk
        if len(out) > n:
            self.rest = out[n:] + self.rest
            out = out[:n]
        return out

    def send(self, text):
        data = text.encode("utf-8")
        hdr = bytearray([0x81])
        n = len(data)
        if n < 126:
            hdr.append(0x80 | n)
        elif n < 65536:
            hdr.append(0x80 | 126)
            hdr += struct.pack(">H", n)
        else:
            hdr.append(0x80 | 127)
            hdr += struct.pack(">Q", n)
        mask = os.urandom(4)
        hdr += mask
        self.sock.sendall(bytes(hdr) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv(self):
        msg = b""
        while True:
            b1, b2 = self._recv_exact(2)
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._recv_exact(8))[0]
            if b2 & 0x80:
                mask = self._recv_exact(4)
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(self._recv_exact(n)))
            else:
                payload = self._recv_exact(n)
            if op == 0x8:
                raise OSError("瀏覽器關閉了連線")
            if op == 0x9:                       # ping → pong
                continue
            if op in (0x1, 0x0, 0x2):
                msg += payload
                if fin:
                    return msg.decode("utf-8", "replace")

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


class Browser:
    """with Browser(url) as b: b.eval("js")"""

    def __init__(self, url, log=None, headless=True, user_agent=None):
        self.url, self.log, self.headless, self.ua = url, log, headless, user_agent
        self.proc = self.ws = None
        self.n = 0

    def __enter__(self):
        exe = find_browser()
        if not exe:
            raise RuntimeError("找不到 Edge 或 Chrome 瀏覽器。")
        self.tmp = tempfile.mkdtemp(prefix="videotool_browser_")
        port = _free_port()
        args = [str(exe), f"--remote-debugging-port={port}", f"--user-data-dir={self.tmp}", "--no-first-run",
                "--no-default-browser-check", "--mute-audio", "--disable-extensions", "--disable-sync",
                "--remote-allow-origins=*", "--lang=zh-CN", "--window-size=1280,900",
                "--disable-blink-features=AutomationControlled"]
        if self.headless:
            args.append("--headless=new")
        if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0:
            args += ["--no-sandbox", "--disable-dev-shm-usage"]      # NAS 的 Docker 裡用 root 執行
        else:                                       # 視窗放在螢幕外面，使用者看不到
            args += ["--window-position=-3000,-3000"]
        if self.ua:
            args.append(f"--user-agent={self.ua}")
        args.append("about:blank")
        self.proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, **NOWIN)
        ws_url = None
        for _ in range(60):                         # 最多等 15 秒讓瀏覽器啟動
            time.sleep(0.25)
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=3) as r:
                    for t in json.loads(r.read().decode()):
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                            ws_url = t["webSocketDebuggerUrl"]
                            break
            except OSError:
                continue
            if ws_url:
                break
        if not ws_url:
            self.__exit__(None, None, None)
            raise RuntimeError("背景瀏覽器沒有回應。")
        self.ws = _WS(ws_url)
        # 隱藏「自動化控制」的痕跡，讓網站當成一般瀏覽器
        self.call("Page.addScriptToEvaluateOnNewDocument",
                  {"source": "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"})
        self.call("Page.navigate", {"url": self.url})
        return self

    def call(self, method, params=None, timeout=40):
        self.n += 1
        my = self.n
        self.ws.send(json.dumps({"id": my, "method": method, "params": params or {}}))
        end = time.time() + timeout
        while time.time() < end:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == my:
                if "error" in msg:
                    raise RuntimeError(msg["error"].get("message", "瀏覽器指令失敗"))
                return msg.get("result") or {}
        raise RuntimeError("瀏覽器回應逾時")

    def eval(self, js, timeout=40):
        r = self.call("Runtime.evaluate", {"expression": js, "awaitPromise": True, "returnByValue": True},
                      timeout=timeout)
        return (r.get("result") or {}).get("value")

    def cookies(self):
        return self.call("Network.getAllCookies").get("cookies") or []

    def __exit__(self, *a):
        if self.ws:
            try:
                self.call("Browser.close", timeout=5)
            except Exception:
                pass
            self.ws.close()
        if self.proc:
            try:
                self.proc.wait(timeout=5)
            except Exception:
                try:
                    self.proc.kill()
                except OSError:
                    pass
        for _ in range(10):                          # 瀏覽器關閉後才刪得掉暫時設定檔
            try:
                shutil.rmtree(self.tmp)
                break
            except OSError:
                time.sleep(0.5)
        return False


DOUYIN_JS = r"""
(async () => {
  const id = "%s";
  const out = {title: document.title};
  try {
    const q = `device_platform=webapp&aid=6383&channel=channel_pc_web&aweme_id=${id}&pc_client_type=1&version_code=190500&version_name=19.5.0`;
    const r = await fetch(`/aweme/v1/web/aweme/detail/?${q}`, {credentials: "include"});
    const t = await r.text();
    if (t && t.indexOf("aweme_detail") >= 0) out.api = t;
  } catch (e) { out.err = String(e); }
  const vids = [...document.querySelectorAll("video")];
  out.srcs = vids.flatMap(v => [v.currentSrc, v.src, ...[...v.querySelectorAll("source")].map(s => s.src)])
                 .filter(x => x && x.startsWith("http"));
  out.captcha = !!document.querySelector("#captcha_container, .captcha_verify_container, [class*='captcha']");
  return JSON.stringify(out);
})()
"""


def douyin_detail(aweme_id, log=None, timeout=35):
    """用背景瀏覽器取得抖音作品資料。回傳 ("api", aweme_detail dict) 或 ("srcs", [影片網址], 標題)"""
    last = None
    for headless in (True, False):
        try:
            with Browser(f"https://www.douyin.com/video/{aweme_id}", log, headless=headless) as b:
                end = time.time() + timeout
                time.sleep(3)
                while time.time() < end:
                    try:
                        raw = b.eval(DOUYIN_JS % aweme_id, timeout=20)
                    except RuntimeError as e:          # 網頁還在載入、轉址
                        last = str(e)
                        time.sleep(2)
                        continue
                    res = json.loads(raw or "{}")
                    if res.get("api"):
                        try:
                            det = json.loads(res["api"]).get("aweme_detail")
                        except ValueError:
                            det = None
                        if det:
                            return "api", det, res.get("title", "")
                    if res.get("srcs"):
                        return "srcs", list(dict.fromkeys(res["srcs"])), res.get("title", "")
                    last = "網頁出現驗證碼" if res.get("captcha") else (res.get("err") or "還沒讀到影片")
                    time.sleep(2)
        except RuntimeError as e:
            last = str(e)
            if "找不到" in last:
                break
        if log:
            log(f"（背景瀏覽器{'（無視窗）' if headless else '（螢幕外視窗）'}沒取到：{last}）")
    raise RuntimeError(f"背景瀏覽器也讀不到：{last}")


SCRIPT_JS = r"""
(() => {
  const m = %s;
  const s = [...document.scripts].find(x => (x.id && x.id === m) || x.textContent.indexOf(m) >= 0);
  return s ? s.textContent : "";
})()
"""


def page_script(url, marker, log=None, timeout=30):
    """用背景瀏覽器打開網頁，回傳含有 marker 的 <script> 內容（小紅書、TikTok 備援用）"""
    last = None
    for headless in (True, False):
        try:
            with Browser(url, log, headless=headless) as b:
                end = time.time() + timeout
                time.sleep(3)
                while time.time() < end:
                    try:
                        txt = b.eval(SCRIPT_JS % json.dumps(marker), timeout=15)
                    except RuntimeError as e:
                        last = str(e)
                        time.sleep(1.5)
                        continue
                    if txt:
                        return txt
                    last = "網頁裡沒有找到資料"
                    time.sleep(1.5)
        except RuntimeError as e:
            last = str(e)
            if "找不到" in last:
                break
    raise RuntimeError(f"背景瀏覽器也讀不到：{last}")
