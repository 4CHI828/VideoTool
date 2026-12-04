#!/usr/bin/env python3
"""檢查／同步三個版本共用的程式模組。

用法：
  python tools/sync_shared.py          檢查（有不一致就回傳 1）
  python tools/sync_shared.py --sync   以「來源」為準，覆蓋同一組的其他副本

每一組 = (來源, [應該和來源完全相同的副本])。
故意不同的模組（各版本自己改過的）列在 INTENTIONAL，只提醒、不覆蓋。
電腦版原始碼在 repo 外面的 /home/claude（可用 --desktop 指定資料夾，預設為 repo 上一層找不到時略過）。
"""
import argparse, hashlib, shutil, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAS = ROOT / "nas/app/core"
AND = ROOT / "android/app/src/main/assets/py"

def groups(desk: Path):
    return [
        ("browser_grab", desk / "browser_grab.py", [NAS / "browser_grab.py"]),
        ("sub_translate", desk / "sub_translate.py", [NAS / "sub_translate.py", AND / "sub_translate.py"]),
        ("zh_convert", desk / "zh_convert.py", [NAS / "zh_convert.py", AND / "zh_convert.py"]),
        ("uploaders", desk / "uploaders.py", [AND / "uploaders.py"]),
        ("engine", NAS / "engine.py", [AND / "engine.py"]),
        ("social_core", NAS / "social_core.py", [AND / "social_core.py"]),
    ]

INTENTIONAL = {
    "whisper_engine.py": "NAS 版有自己的 download()（續傳、重試）和執行環境",
    "video_tool.py": "三個版本各自的入口／介面",
    "uploaders.py (NAS)": "NAS 版和電腦版內容不同",
    "browser_grab.py (手機)": "手機版和電腦版內容不同",
    "tools.py (手機)": "手機版專用的工具分派",
}

def md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest()[:8]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sync", action="store_true")
    ap.add_argument("--desktop", default="/home/claude")
    a = ap.parse_args()
    desk = Path(a.desktop)
    bad = 0
    for name, src, copies in groups(desk):
        if not src.exists():
            print(f"略過 {name}：找不到來源 {src}")
            continue
        for c in copies:
            if c.exists() and md5(c) == md5(src):
                print(f"OK    {name:14} {c.relative_to(ROOT)}")
                continue
            bad += 1
            if a.sync:
                shutil.copyfile(src, c)
                print(f"已同步 {name:14} {c.relative_to(ROOT)}")
            else:
                print(f"不一致 {name:14} {c.relative_to(ROOT)}  ← 來源 {src}")
    print("\n故意不同（不會動）：")
    for k, v in INTENTIONAL.items():
        print(f"  {k}：{v}")
    if bad and not a.sync:
        print(f"\n有 {bad} 個副本不一致；確認後用 --sync 同步。")
        return 1
    return 0

if __name__ == "__main__":
    sys.exit(main())
