"""手機版的 video_tool 替身：只提供下載程式需要的路徑和小工具。"""
import os
from pathlib import Path

FFMPEG = os.environ.get("FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("FFPROBE", "ffprobe")
NOWIN = {}


def _app_dir():
    p = Path(os.environ.get("VT_HOME", "."))
    p.mkdir(parents=True, exist_ok=True)
    return p


def human_size(n):
    n = float(n or 0)
    for u in ("B", "KB", "MB", "GB"):
        if n < 1024 or u == "GB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024
