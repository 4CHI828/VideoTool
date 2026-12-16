# 奇奇828 影片工具 NAS 網頁版（群暉 DS920+ 等 x86 NAS）
FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 LANG=C.UTF-8 TZ=Asia/Taipei \
    VT_DATA=/data VT_CONFIG=/config VT_PORT=8828 YTDLP_BUILTIN=/opt/yt-dlp \
    JS_RUNTIMES=deno:/usr/local/bin/deno HW_ENC=h264_qsv

# ffmpeg、Intel 顯示晶片硬體轉檔驅動、Chromium（抖音等網站備援用）、中文字型（燒字幕用）
RUN sed -i 's/^Components: main$/Components: main contrib non-free non-free-firmware/' /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg chromium fonts-noto-cjk ca-certificates curl unzip tzdata \
      intel-media-va-driver-non-free i965-va-driver libmfx1 vainfo \
 && rm -rf /var/lib/apt/lists/*

# Deno（YouTube 驗證要用）和 yt-dlp 下載引擎（之後每天在 /config/bin 自動更新）
RUN curl -fsSL -o /tmp/deno.zip https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip \
 && unzip -q /tmp/deno.zip -d /usr/local/bin && rm /tmp/deno.zip && deno --version \
 && curl -fsSL -o /opt/yt-dlp https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp \
 && python3 /opt/yt-dlp --version

# gallery-dl：yt-dlp 不支援的一般網站圖片、相簿備援（純 Python，pip 安裝）
RUN pip install --no-cache-dir gallery-dl && python3 -m gallery_dl --version

# 語音轉字幕（SenseVoice、Qwen3 用 sherpa-onnx；Whisper、Breeze 用 pywhispercpp，都是 Python 版）
RUN pip install --no-cache-dir sherpa-onnx pywhispercpp numpy \
 && python3 -c "import sherpa_onnx, numpy, pywhispercpp; print('sherpa-onnx', sherpa_onnx.__version__)"

COPY app /app
EXPOSE 8828
VOLUME ["/config"]
CMD ["python3", "/app/launcher.py"]
