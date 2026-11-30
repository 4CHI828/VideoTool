"""NAS 網頁版的上傳工作：讀一個 JSON 規格檔，依序上傳到 YouTube／Google 雲端硬碟／B 站。
進度用和其他工作一樣的 @@PROGRESS 行輸出，網頁就能顯示分色進度。"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import uploaders as U  # noqa: E402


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
    title = spec.get("title") or os.path.splitext(os.path.basename(path))[0]
    desc = spec.get("desc", "")
    tags = [t.strip() for t in (spec.get("tags") or "").replace("，", ",").split(",") if t.strip()]
    failed = 0
    for tg in spec["targets"]:
        try:
            if tg == "yt":
                print("【YouTube】上傳中…", flush=True)
                r = U.youtube_upload(path, title, desc, tags, privacy=spec.get("privacy", "unlisted"),
                                     playlist=spec.get("playlist", ""), language=spec.get("language", "zh-TW"),
                                     progress=prog, log=print)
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
        except U.NeedLogin as e:
            failed += 1
            print(f"✘ {tg}：{e}", flush=True)
        except Exception as e:
            failed += 1
            print(f"✘ {tg} 上傳失敗：{str(e)[:300]}", flush=True)
    sys.exit(1 if failed == len(spec["targets"]) else 0)


if __name__ == "__main__":
    main()
