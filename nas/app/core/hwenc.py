"""H.264 硬體編碼（NAS：Intel QSV）。

HW_ENC 環境變數指定硬體編碼器（NAS 預設 h264_qsv；沒有設定或設成空白就只用 CPU）。
啟動後第一次使用時會實際編一小段測試畫面，確認真的能用；不能用就自動改用 libx264，
所以就算機器沒有 /dev/dri 或驅動有問題，工具照樣能跑。
"""
import os
import subprocess

_OK = None
_HW = None


def _probe(name):
    try:
        r = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                            "testsrc=s=320x240:d=0.2", "-pix_fmt", "nv12", "-c:v", name,
                            "-f", "null", "-"], capture_output=True, timeout=60)
        return r.returncode == 0
    except Exception:
        return False


def encoder():
    """回傳實際可用的硬體編碼器名稱，不能用則回傳 None。"""
    global _OK, _HW
    if _OK is None:
        _HW = (os.environ.get("HW_ENC") or "").strip() or None
        _OK = bool(_HW) and _probe(_HW)
        if _HW and not _OK:
            print(f"（硬體編碼 {_HW} 無法使用，改用 CPU 編碼）", flush=True)
    return _HW if _OK else None


def disable():
    """這次執行改用 CPU 編碼（硬體編碼器打不開輸出時用）"""
    global _OK
    _OK = False


def h264_args(crf=20, preset="veryfast"):
    """回傳 H.264 編碼參數。硬體可用時用 QSV（以 global_quality 對應 CRF），否則 libx264。"""
    hw = encoder()
    if hw:
        qsv_presets = {"veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"}
        return ["-c:v", hw, "-global_quality", str(crf), "-preset",
                preset if preset in qsv_presets else "medium", "-pix_fmt", "nv12"]
    return ["-c:v", "libx264", "-crf", str(crf), "-preset", preset, "-pix_fmt", "yuv420p"]
