"""手機版沒有電腦的 Edge／Chrome，瀏覽器備援改由 App 處理。"""


def _no(*a, **k):
    raise RuntimeError("手機版暫時沒有瀏覽器備援：請在選單「登入網站」登入後再試。")


douyin_detail = page_script = _no
