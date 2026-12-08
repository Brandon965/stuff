"""One shared console: every long-running part of the UI (upscale jobs, .pth converter, component/plugin installer)
writes its lines here, tagged with where they came from. The Console dialog in the UI reads it."""
from __future__ import annotations

import collections
import threading
import time

_LOCK = threading.Lock()
_LINES: collections.deque = collections.deque(maxlen=6000)
_SEQ = 0


def add(src: str, text) -> None:
    global _SEQ
    for line in str(text).splitlines() or [""]:
        with _LOCK:
            _SEQ += 1
            _LINES.append({"n": _SEQ, "t": time.time(), "src": src, "msg": line.rstrip()})


def since(n: int = 0, limit: int = 2000) -> dict:
    with _LOCK:
        rows = [r for r in _LINES if r["n"] > n]
        return {"lines": rows[-limit:], "last": _SEQ}


def clear() -> None:
    with _LOCK:
        _LINES.clear()
