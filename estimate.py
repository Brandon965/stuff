"""Rough output-size and free-space helpers for the estimate under the pipeline. Estimates are deliberately approximate;
the UI labels them with a tilde. Run time is not estimated here - the Benchmark tab measures it."""
from __future__ import annotations

import shutil
from pathlib import Path

# bits per pixel per frame at the codec's default quality for typical anime / cartoon content, and how many quality
# steps double the size
BPP = {
    "libx265": (0.045, 6), "libx264": (0.07, 6), "libsvtav1": (0.04, 8),
    "hevc_amf": (0.09, 6), "h264_amf": (0.12, 6), "av1_amf": (0.06, 24),
}
FFV1_BPP = {"archival": 5.5, "fast": 7.5}


def est_bytes(codec: dict, q: int | None, preset: str | None, width: int, height: int, fps: float, seconds: float) -> int:
    frames = fps * seconds
    cid = codec["id"]
    if cid == "ffv1":
        bpp = FFV1_BPP.get(preset or "archival", 6.0)
    else:
        base, step = BPP.get(cid, (0.06, 6))
        q = codec["q_default"] if q is None else q
        bpp = base * 2 ** ((codec["q_default"] - q) / step)
    return int(width * height * frames * bpp / 8)


def free_bytes(folder: Path) -> int | None:
    p = folder
    for _ in range(8):
        if p.exists():
            try:
                return shutil.disk_usage(p).free
            except OSError:
                return None
        p = p.parent
    return None


def fmt_bytes(n: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u in ("B", "KB") else f"{n:.1f} {u}"
        n /= 1024
    return str(n)
