#!/usr/bin/env python3
"""裁掉 whisper 在音频结尾之后继续生成的时间戳与幻觉段，并重写输出。"""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, "/home/mr/.local/share/wsl-tools/asr")
import transcribe  # noqa: E402


def real_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    return float(out)


def main(media: Path):
    stem = media.stem
    outdir = media.parent.parent / "out" / stem
    js = outdir / f"{stem}.json"
    data = json.loads(js.read_text(encoding="utf-8"))
    dur = real_duration(media)
    segs = data["segments"]
    kept, dropped = [], []
    for s in segs:
        if s["start"] >= dur - 0.5:
            dropped.append(s)
            continue
        if s["end"] > dur:
            s["end"] = dur
        kept.append(s)
    data["segments"] = kept
    data["info"]["real_duration_s"] = round(dur, 1)
    data["info"]["dropped_tail_segments"] = len(dropped)
    js.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    transcribe.write_outputs(outdir, stem, kept, data["info"])
    print(json.dumps({
        "stem": stem, "real_duration_s": round(dur, 1),
        "kept": len(kept), "dropped": len(dropped),
        "dropped_text": "".join(x["text"] for x in dropped)[:80],
    }, ensure_ascii=False))


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        main(Path(arg))
