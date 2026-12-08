#!/usr/bin/env python3
"""裁掉 whisper 在音频结尾之后继续生成的时间戳与幻觉段，并重写输出。

必须用 ASR 专用解释器运行，系统 python3 没有 ctranslate2：
    /home/mr/.local/share/wsl-tools/asr/bin/python clamp.py <音频> [<音频> ...] [--outdir 目录]

默认约定：录音放 录音转写/src/<stem>.m4a，转写放 录音转写/out/<stem>/。
不在 src/ 下的录音（如 录音转写/work/clip90.m4a）必须用 --outdir 指明转写目录。
注意：本脚本只裁「完全落在音频时长之后」的段，时长之内的散场杂音要另作处理。
"""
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


def main(media: Path, outdir: Path | None = None):
    stem = media.stem
    outdir = outdir or (media.parent.parent / "out" / stem)
    js = outdir / f"{stem}.json"
    if not js.exists():
        raise SystemExit(
            f"找不到转写稿：{js}\n"
            f"clamp.py 默认只认 src/<stem>.m4a 配 out/<stem>/ 的布局；"
            f"这份录音不在 src/ 下，请加 --outdir 指明它实际的转写目录。"
        )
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
    args = sys.argv[1:]
    outdir = None
    if "--outdir" in args:
        i = args.index("--outdir")
        if i + 1 >= len(args):
            raise SystemExit("--outdir 后面要跟一个目录")
        outdir = Path(args[i + 1])
        del args[i:i + 2]
    if not args:
        print(__doc__)
        raise SystemExit(2)
    for arg in args:
        main(Path(arg), outdir)
