"""啟動器：執行網頁伺服器；從網頁按「更新」後（結束代碼 42）換成新版程式再啟動"""
import subprocess
import sys
import time
from pathlib import Path

APP = Path(__file__).resolve().parent
CONF = Path("/config")


def version(d):
    try:
        return (d / "version.txt").read_text().strip()
    except OSError:
        return ""


while True:
    over = CONF / "app"
    base = over if (over / "server.py").is_file() and version(over) > version(APP) else APP
    t = time.time()
    rc = subprocess.call([sys.executable, str(base / "server.py")])
    if rc == 42:
        continue                    # 更新完成，重新啟動
    if time.time() - t < 10:
        time.sleep(5)               # 一直當掉的話不要瘋狂重啟
