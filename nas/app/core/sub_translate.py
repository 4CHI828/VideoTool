"""
奇奇828 影片工具 — 字幕讀寫與翻譯 (sub_translate.py)

不依賴 tkinter，可在 --run-tool 子程序裡使用。
翻譯使用 Google 翻譯的公開網址（translate.googleapis.com），字幕文字會傳到 Google。
"""

import json
import re
import ssl
import time
import urllib.parse
import urllib.request
from pathlib import Path

try:
    import zh_convert
except Exception:
    zh_convert = None

TARGETS = {"繁體中文（台灣）": "zh-TW", "簡體中文": "zh-CN", "英文": "en", "日文": "ja", "韓文": "ko",
           "泰文": "th", "越南文": "vi", "印尼文": "id", "西班牙文": "es", "法文": "fr", "德文": "de"}
SOURCES = {"自動偵測": "auto", "英文": "en", "日文": "ja", "韓文": "ko", "簡體中文": "zh-CN",
           "繁體中文": "zh-TW", "泰文": "th", "越南文": "vi", "西班牙文": "es", "法文": "fr", "德文": "de"}
LAYOUTS = ["只有翻譯", "雙語（翻譯在上、原文在下）", "雙語（原文在上、翻譯在下）"]

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


# ───────────── 字幕讀寫 ─────────────
def decode_text(raw):
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8", "replace")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", "replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    for enc in ("cp950", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


TIME_RE = re.compile(r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})|(\d{1,2}):(\d{1,2})[.,](\d{1,3})")


def parse_time(t):
    m = TIME_RE.search(t.strip())
    if not m:
        raise ValueError(f"時間格式不對：{t}")
    if m.group(1) is not None:
        h, mi, s, ms = m.group(1), m.group(2), m.group(3), m.group(4)
    else:
        h, mi, s, ms = 0, m.group(5), m.group(6), m.group(7)
    return ((int(h) * 60 + int(mi)) * 60 + int(s)) * 1000 + int(ms.ljust(3, "0")[:3])


def fmt_time(ms, sep=","):
    ms = max(0, int(round(ms)))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def parse_subs(text):
    """讀 SRT／VTT，回傳 [[開始毫秒, 結束毫秒, 文字], …]"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cues = []
    for block in re.split(r"\n\s*\n", text):
        lines = [ln for ln in block.split("\n")]
        while lines and not lines[0].strip():
            lines.pop(0)
        idx = next((i for i, ln in enumerate(lines[:3]) if "-->" in ln), None)
        if idx is None:
            continue
        a, b = lines[idx].split("-->", 1)
        try:
            st, en = parse_time(a), parse_time(b.split()[0] if b.split() else b)
        except ValueError:
            continue
        body = "\n".join(ln.rstrip() for ln in lines[idx + 1:]).strip()
        body = re.sub(r"</?(?:c|v|i|b|u)(?:\.[^>]*)?(?: [^>]*)?>", "", body)   # VTT 標籤
        cues.append([st, en, body])
    return cues


def load_subs(path):
    return parse_subs(decode_text(Path(path).read_bytes()))


def to_srt(cues):
    out = []
    for i, (st, en, txt) in enumerate(cues, 1):
        out.append(f"{i}\n{fmt_time(st)} --> {fmt_time(en)}\n{txt.strip()}\n")
    return "\n".join(out)


def to_vtt(cues):
    out = ["WEBVTT\n"]
    for st, en, txt in cues:
        out.append(f"{fmt_time(st, '.')} --> {fmt_time(en, '.')}\n{txt.strip()}\n")
    return "\n".join(out)


def save_subs(path, cues):
    path = Path(path)
    text = to_vtt(cues) if path.suffix.lower() == ".vtt" else to_srt(cues)
    path.write_text(text, encoding="utf-8")


# ───────────── 翻譯 ─────────────
def _request(texts, target, source="auto", timeout=30):
    q = "\n".join(texts)
    url = ("https://translate.googleapis.com/translate_a/single?client=gtx&dt=t&ie=UTF-8&oe=UTF-8"
           f"&sl={source}&tl={target}&" + urllib.parse.urlencode({"q": q}))
    if len(url) < 7000:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
    else:                                   # 太長改用 POST
        base, _, data = url.partition("&q=")
        req = urllib.request.Request(base, data=("q=" + data).encode(),
                                     headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context()) as r:
        res = json.loads(r.read().decode("utf-8"))
    return "".join(seg[0] for seg in (res[0] or []) if seg and seg[0])


def _call(texts, target, source, tries=4):
    err = None
    for k in range(tries):
        try:
            return _request(texts, target, source)
        except Exception as e:      # 429 太頻繁、網路暫時斷線 → 等一下再試
            err = e
            time.sleep(1.5 * (k + 1) ** 2)
    raise RuntimeError(f"翻譯服務連線失敗：{err}")


def translate_lines(lines, target, source="auto", progress=None, stop=lambda: False):
    """翻譯多行文字；每次送一批（用換行分隔），對不上行數時改成一行一行翻"""
    lines = [ln.replace("\n", " ").strip() for ln in lines]
    out = [""] * len(lines)
    todo = [i for i, ln in enumerate(lines) if ln]
    batches, cur, size = [], [], 0
    for i in todo:
        L = len(lines[i].encode("utf-8")) + 1
        if cur and (size + L > 1800 or len(cur) >= 40):
            batches.append(cur)
            cur, size = [], 0
        cur.append(i)
        size += L
    if cur:
        batches.append(cur)
    done = 0
    for b in batches:
        if stop():
            raise RuntimeError("已停止")
        res = _call([lines[i] for i in b], target, source).split("\n")
        if len(res) == len(b):
            for i, t in zip(b, res):
                out[i] = t.strip()
        else:                                   # 行數對不上 → 一行一行翻
            for i in b:
                if stop():
                    raise RuntimeError("已停止")
                out[i] = _call([lines[i]], target, source).strip()
                time.sleep(0.15)
        done += len(b)
        if progress:
            progress(done, len(todo))
        time.sleep(0.3)
    if target == "zh-TW" and zh_convert is not None:      # Google 的繁體偶爾混簡體、大陸用語
        out = [zh_convert.s2twp(t) for t in out]
    return out


def translate_cues(cues, target, source="auto", layout=LAYOUTS[0], progress=None, stop=lambda: False):
    tr = translate_lines([c[2] for c in cues], target, source, progress, stop)
    res = []
    for (st, en, txt), t in zip(cues, tr):
        t = t or txt
        if layout == LAYOUTS[1]:
            body = f"{t}\n{txt.replace(chr(10), ' ')}"
        elif layout == LAYOUTS[2]:
            body = f"{txt.replace(chr(10), ' ')}\n{t}"
        else:
            body = t
        res.append([st, en, body])
    return res


def lang_suffix(target):
    return {"zh-TW": "zh-TW", "zh-CN": "zh-CN"}.get(target, target)
