"""Rough time / disk-space estimates, plus a tiny store of measured speeds (data/speed.json).
Estimates are deliberately approximate; the UI labels them with a tilde."""
from __future__ import annotations

import hashlib
import json
import shutil
import time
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


def signature(cfg: dict, src_w: int | None, src_h: int | None) -> str:
    """Identifies "this pipeline on this input size": models, filters, output resize and encoder, not file names."""
    items = []
    for n in cfg.get("chain") or []:
        if n.get("enabled", True) is False:
            continue
        if n.get("type") == "model":
            items.append(["m", n.get("path"), n.get("backend"), n.get("backend_params"), n.get("tile"), n.get("overlap"), n.get("io_format")])
        else:
            items.append(["f", n.get("id"), n.get("params")])
    o, e = cfg.get("output", {}), cfg.get("encode", {})
    blob = json.dumps([items, o, e.get("codec"), e.get("preset"), cfg.get("threads"), f"{src_w}x{src_h}"], sort_keys=True, default=str)
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


class SpeedStore:
    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> dict:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def get(self, sig: str) -> dict | None:
        return self._load().get(sig)

    def record(self, sig: str, fps: float, source: str) -> None:
        if not fps or fps <= 0:
            return
        d = self._load()
        old = d.get(sig)
        if old and source != "encode" and old.get("source") == "encode":
            return                      # a real encode beats a benchmark
        if old and old.get("source") == source:
            fps = 0.5 * old["fps"] + 0.5 * fps
        d[sig] = {"fps": round(fps, 3), "source": source, "updated": time.time()}
        if len(d) > 400:
            for k in sorted(d, key=lambda k: d[k].get("updated", 0))[:100]:
                d.pop(k, None)
        self.path.write_text(json.dumps(d), encoding="utf-8")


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
