"""Queue helpers (pure functions, unit-tested): reordering the queued encode jobs."""
from __future__ import annotations


def reorder(queue: list[str], kinds: dict[str, str], jid: str, action: str, to: int | None = None) -> list[str]:
    """Return `queue` with encode job `jid` moved. Only encode jobs are ordered by the user; previews and benchmarks
    (which jump the queue) keep their slots. action: up | down | top | bottom | to (index among the encode jobs)."""
    enc = [i for i in queue if kinds.get(i) == "encode"]
    if jid not in enc:
        return list(queue)
    i = enc.index(jid)
    if action == "up":
        j = max(0, i - 1)
    elif action == "down":
        j = min(len(enc) - 1, i + 1)
    elif action == "top":
        j = 0
    elif action == "bottom":
        j = len(enc) - 1
    elif action == "to" and to is not None:
        j = max(0, min(len(enc) - 1, int(to)))
    else:
        return list(queue)
    enc.insert(j, enc.pop(i))
    it = iter(enc)
    return [next(it) if kinds.get(x) == "encode" else x for x in queue]


def pick_next(queue: list[str], kinds: dict[str, str], paused: bool) -> str | None:
    """First job that may start now. While the queue is paused only previews / benchmarks are eligible."""
    for jid in queue:
        if not paused or kinds.get(jid) != "encode":
            return jid
    return None
