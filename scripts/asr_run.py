#!/usr/bin/env python3
"""wrapper around transcribe.py that allows cpu_threads tuning + timing

必须用 ASR 专用解释器运行，系统 python3 没有 faster_whisper：
    /home/mr/.local/share/wsl-tools/asr/bin/python asr_run.py <音频> <输出目录> [线程数] [设备] [精度] [语种]
输出目录是调用者自己给的；clamp.py 默认只认 out/<文件名>/，两边约定要对上。
"""
import sys, time, json
from pathlib import Path

sys.path.insert(0, "/home/mr/.local/share/wsl-tools/asr")
import transcribe  # noqa: E402
from faster_whisper import WhisperModel  # noqa: E402


def main():
    inp = Path(sys.argv[1])
    outdir = Path(sys.argv[2])
    threads = int(sys.argv[3]) if len(sys.argv) > 3 else 6
    device = sys.argv[4] if len(sys.argv) > 4 else "cpu"
    compute = sys.argv[5] if len(sys.argv) > 5 else ("int8" if device == "cpu" else "float16")
    lang = sys.argv[6] if len(sys.argv) > 6 else "zh"

    t0 = time.time()
    model = WhisperModel(
        "/home/mr/.local/share/local-asr/models/large-v3-turbo",
        device=device, compute_type=compute, cpu_threads=threads,
    )
    segs, info = model.transcribe(
        str(inp), language=lang or None, task="transcribe",
        vad_filter=True, word_timestamps=False,
        beam_size=5,
    )
    segments = [{"start": s.start, "end": s.end, "text": s.text} for s in segs]
    elapsed = time.time() - t0
    audio_len = segments[-1]["end"] if segments else 0.0
    transcribe.write_outputs(outdir, inp.stem, segments, {
        "language": info.language,
        "language_probability": info.language_probability,
        "model": "/home/mr/.local/share/local-asr/models/large-v3-turbo",
        "device": device, "compute_type": compute,
        "cpu_threads": threads,
    })
    print(json.dumps({
        "input": str(inp), "out": str(outdir), "segments": len(segments),
        "audio_s": round(audio_len, 1), "wall_s": round(elapsed, 1),
        "rtf": round(audio_len / elapsed, 2) if elapsed else None,
        "lang": info.language, "lang_p": round(info.language_probability, 3),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
