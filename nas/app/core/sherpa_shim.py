"""NAS 用的語音辨識小程式：用 sherpa-onnx 的 Python 套件，模擬 sherpa-onnx-vad-with-offline-asr 的命令列。
輸出格式和原本的命令列程式一樣（「開始 -- 結束 : 文字」），whisper_engine.py 就能照常讀取。
只支援 SenseVoice。"""
import os
import sys
import wave

import numpy as np
import sherpa_onnx


def parse(argv):
    opts, wav = {}, None
    lines = []
    for a in argv:
        if a.startswith("--config="):
            cfg = a.split("=", 1)[1]
            lines += [ln.strip() for ln in open(cfg, encoding="utf-8") if ln.strip()]
        elif a.startswith("--"):
            lines.append(a)
        else:
            wav = a
    for ln in lines:
        if "=" in ln:
            k, v = ln[2:].split("=", 1)
            opts[k] = v
    return opts, wav


def read_wav(path):
    with wave.open(path, "rb") as w:
        rate, n = w.getframerate(), w.getnframes()
        data = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32) / 32768.0
        if w.getnchannels() > 1:
            data = data.reshape(-1, w.getnchannels()).mean(axis=1)
    return rate, data


def main():
    opts, wav = parse(sys.argv[1:])
    threads = int(opts.get("num-threads", "2"))
    if "sense-voice-model" not in opts and "qwen3-asr-encoder" not in opts:
        sys.exit("NAS 版目前只支援 SenseVoice 和 Qwen3-ASR 模型")
    vad = sherpa_onnx.VadModelConfig()
    vad.silero_vad.model = opts["silero-vad-model"]
    vad.silero_vad.threshold = float(opts.get("silero-vad-threshold", "0.45"))
    vad.silero_vad.min_silence_duration = float(opts.get("silero-vad-min-silence-duration", "0.35"))
    vad.silero_vad.min_speech_duration = float(opts.get("silero-vad-min-speech-duration", "0.2"))
    vad.silero_vad.max_speech_duration = float(opts.get("silero-vad-max-speech-duration", "12"))
    vad.sample_rate = 16000
    detector = sherpa_onnx.VoiceActivityDetector(vad, buffer_size_in_seconds=600)
    if "qwen3-asr-encoder" in opts:
        rec = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
            conv_frontend=opts["qwen3-asr-conv-frontend"], encoder=opts["qwen3-asr-encoder"],
            decoder=opts["qwen3-asr-decoder"], tokenizer=opts["qwen3-asr-tokenizer"], num_threads=threads,
            max_new_tokens=int(opts.get("qwen3-asr-max-new-tokens", "256")),
            hotwords=opts.get("qwen3-asr-hotwords", ""))
    else:
        rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=opts["sense-voice-model"], tokens=opts["tokens"], num_threads=threads,
            language=opts.get("sense-voice-language", "auto"), use_itn=opts.get("sense-voice-use-itn", "true") == "true")
    rate, samples = read_wav(wav)
    if rate != 16000:
        sys.exit(f"音訊取樣率必須是 16000（目前 {rate}）")
    win = 512
    for i in range(0, len(samples), win):
        detector.accept_waveform(samples[i:i + win])
        drain(detector, rec)
    detector.flush()
    drain(detector, rec)
    sys.stdout.flush()


def drain(detector, rec):
    while not detector.empty():
        seg = detector.front
        start = seg.start / 16000
        end = start + len(seg.samples) / 16000
        st = rec.create_stream()
        st.accept_waveform(16000, seg.samples)
        rec.decode_stream(st)
        text = st.result.text.strip()
        if text:
            print(f"{start:.2f} -- {end:.2f} : {text}", flush=True)
        detector.pop()


if __name__ == "__main__":
    main()
