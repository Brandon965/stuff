"""vindex.py - find out how far BestSource's video index has got, from what it prints (pure functions, unit-tested).

BestSource logs its indexing pass to stderr as VapourSynth information messages, about once a second:

    index progress 3%          (percent of the file decoded, when its size is known)
    index progress 512MB       (megabytes decoded, when asked to cancel by parity - rare)
    indexing complete

(the format strings are in bestsource's ProgressFunction, see the "index progress" log line). The index is cached by
BestSource in its cache path, so the second open of the same file has no indexing pass at all.
"""
from __future__ import annotations

import re

PROGRESS_RE = re.compile(r"index progress\s+(\d+)\s*(%|MB)?", re.I)
COMPLETE_RE = re.compile(r"indexing complete", re.I)
# VapourSynth's own level prefix, e.g. "Core 0: VideoSource: index progress 42%" (Core N, then one or two short
# names, then the message itself - never more, or a message that happens to contain colons would lose its start)
_PREFIX_RE = re.compile(r"^\s*(?:Core \d+:\s*)?(?:[\w.]+:\s*){1,2}")
_SGR_RE = re.compile(r"\x1b\[[0-9;]*m")


def nkey(path: str) -> str:
    """A path as a dictionary key: slashes unified, case folded on Windows (the UI may send C:/x and Path.resolve gives
    C:\\x; both are the same file)."""
    p = str(path or "").strip().strip('"').replace("\\", "/")
    return p.lower() if len(p) > 1 and p[1] == ":" else p


def find(files: dict, path: str, case: bool = False) -> dict | None:
    """The recorded state for `path`, however it was spelled. case=True matches exactly (the caller resolved it)."""
    if case:
        return files.get(path)
    k = nkey(path)
    for key, s in files.items():
        if nkey(key) == k or key == path:
            return s
    return None


def parse_progress(line: str) -> dict | None:
    """{'kind': 'progress', 'percent': 42} | {'kind': 'mb', 'mb': 512} | {'kind': 'complete'} | None."""
    line = _SGR_RE.sub("", line or "")
    if COMPLETE_RE.search(line):
        return {"kind": "complete"}
    m = PROGRESS_RE.search(line)
    if not m:
        return None
    try:
        n = int(m.group(1))
    except ValueError:
        return None
    return {"kind": "mb", "mb": n} if (m.group(2) or "").upper() == "MB" else {"kind": "progress", "percent": n}


def body(line: str) -> str:
    """The message with the log level prefix removed, for the user-facing status line."""
    return _PREFIX_RE.sub("", _SGR_RE.sub("", line or "")).strip()


def heading(source: str) -> str:
    """What the status line says while the file is being read through for the first time (or again, if it changed)."""
    return f"Indexing {source}"
