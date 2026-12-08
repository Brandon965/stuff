"""pkgsearch.py - find installable packages on PyPI (or another PEP 503 / PEP 691 index) for the Plugins tab.

PyPI has no keyword-search API. What it does offer, and what this module uses:
  * the "simple" index (https://pypi.org/simple/): the name of every project, about 10 MB on the wire. It is
    downloaded once, cached in tools/_cache and refreshed in the background after a day. Searching is a name match.
  * the JSON API (https://pypi.org/pypi/<name>/json): summary, latest version, Python requirement and file names,
    fetched only for the handful of names that match a search.
Any other index that follows the same "simple" layout can be added with its URL; it is searched the same way.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PYPI = "https://pypi.org"
UA = "vs-upscale-webui/1.0 (+package search)"
CACHE_DIR = Path(".")            # set by the app (tools/_cache)
NAMES_TTL = 24 * 3600
DETAIL_TTL = 3600
SIMPLE_ACCEPT = "application/vnd.pypi.simple.v1+json, text/html;q=0.5"

# names that are plausibly VapourSynth plugins / helpers when searching the whole of PyPI's name list
_VS_NAME = re.compile(r"vapoursynth|vsfunc|^vs|[-_.]vs([-_.]|$)")

_lock = threading.Lock()
_status: dict[str, dict] = {}                         # index key -> {"building": bool, "error": str|None}
_details: dict[tuple, tuple[float, dict | None]] = {}


class SearchError(Exception):
    pass


def _http(url: str, accept: str, timeout: float = 60) -> tuple[bytes, str]:
    req = urllib.request.Request(url, headers={"Accept": accept, "Accept-Encoding": "gzip", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            return raw, r.headers.get("Content-Type", "")
    except urllib.error.HTTPError as e:
        raise SearchError(f"{url}: HTTP {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        raise SearchError(f"{url}: {getattr(e, 'reason', e)}") from e


def _key(index: str | None) -> str:
    return "pypi" if not index else hashlib.sha1(index.rstrip("/").encode()).hexdigest()[:10]


def _names_file(index: str | None) -> Path:
    return CACHE_DIR / f"names_{_key(index)}.txt"


def _simple_url(index: str | None) -> str:
    return (index.rstrip("/") if index else PYPI + "/simple") + "/"


def _parse_names(raw: bytes, ctype: str) -> list[str]:
    text = raw.decode("utf-8", "replace")
    if "json" in ctype:
        names = re.findall(r'"name"\s*:\s*"([^"]+)"', text)
    else:
        names = [re.sub(r"\s+", " ", n).strip() for n in re.findall(r"<a[^>]*>([^<]+)</a>", text)]
    return sorted(set(n for n in names if n))


def _build_names(index: str | None) -> None:
    k = _key(index)
    try:
        raw, ctype = _http(_simple_url(index), SIMPLE_ACCEPT, timeout=120)
        names = _parse_names(raw, ctype)
        if not names:
            raise SearchError("the index returned no project names")
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _names_file(index).with_suffix(".tmp")
        tmp.write_text("\n".join(names), encoding="utf-8")
        tmp.replace(_names_file(index))
        _status[k] = {"building": False, "error": None}
    except SearchError as e:
        _status[k] = {"building": False, "error": str(e)}
    except Exception as e:  # noqa: BLE001
        _status[k] = {"building": False, "error": f"{type(e).__name__}: {e}"}


def ensure_names(index: str | None, retry: bool = False) -> tuple[str, Path | None, str | None]:
    """('ready', file, None) | ('building', None, None) | ('error', None, message). Starts a background download when
    the cache is missing, and refreshes a stale one without making the caller wait. After a failed download nothing is
    retried until the caller passes retry=True (so a polling page does not hammer the index)."""
    f = _names_file(index)
    k = _key(index)
    with _lock:
        st = _status.get(k) or {"building": False, "error": None}
        fresh = f.exists() and (time.time() - f.stat().st_mtime) < NAMES_TTL
        failed = bool(st["error"]) and not retry
        if not st["building"] and not fresh and not (failed and not f.exists()):
            _status[k] = {"building": True, "error": None}
            threading.Thread(target=_build_names, args=(index,), daemon=True).start()
    if f.exists():
        return "ready", f, None
    st = _status.get(k) or {}
    if st.get("error") and not st.get("building"):
        return "error", None, st["error"]
    return "building", None, None


def _match(names_file: Path, query: str, scope_vs: bool) -> list[str]:
    toks = [t for t in re.split(r"[\s\-_.]+", query.lower()) if t]
    out = []
    for line in names_file.read_text(encoding="utf-8").split("\n"):
        n = line.strip()
        if not n:
            continue
        low = n.lower()
        if scope_vs and not _VS_NAME.search(low):
            continue
        flat = re.sub(r"[-_.]+", "-", low)
        if all(t in flat for t in toks):
            out.append(n)
    q = "-".join(toks)

    def rank(n: str):
        flat = re.sub(r"[-_.]+", "-", n.lower())
        return (0 if flat == q else 1 if flat.startswith(q) else 2 if ("vapoursynth-" + q) == flat else 3,
                0 if "vapoursynth" in flat else 1, len(flat), flat)
    out.sort(key=rank)
    return out


def _version_key(v: str):
    return tuple(int(x) if x.isdigit() else 0 for x in re.split(r"[.\-+_]", v))


def _wheel_version(fn: str) -> str | None:
    m = re.match(r"^[^-]+-([^-]+)-", fn)
    return m.group(1) if m else None


def _compat(files: list[str]) -> dict:
    wheels = [f for f in files if f.endswith(".whl")]
    plats = [w[:-4].split("-")[-1] for w in wheels]
    return {
        "windows": any("win_amd64" in p for p in plats) or any(p == "any" for p in plats),
        "pure": bool(wheels) and all(p == "any" for p in plats),
        "sdist_only": bool(files) and not wheels,
        "wheels": len(wheels),
    }


def _detail_pypi(name: str) -> dict | None:
    raw, _ = _http(f"{PYPI}/pypi/{name}/json", "application/json", timeout=15)
    j = json.loads(raw)
    info = j.get("info") or {}
    files = [u["filename"] for u in j.get("urls") or []]
    blob = " ".join([info.get("summary") or "", info.get("keywords") or "", " ".join(info.get("classifiers") or []),
                     " ".join(info.get("requires_dist") or []), (info.get("description") or "")[:4000]]).lower()
    return {"name": info.get("name") or name, "version": info.get("version"), "summary": info.get("summary") or "",
            "requires_python": info.get("requires_python") or "",
            "url": info.get("package_url") or f"{PYPI}/project/{name}/", "vs": "vapoursynth" in blob or "vapoursynth" in name.lower(),
            **_compat(files)}


def _detail_index(index: str, name: str) -> dict | None:
    raw, ctype = _http(index.rstrip("/") + "/" + name + "/", SIMPLE_ACCEPT, timeout=20)
    if "json" in ctype:
        files = [f.get("filename", "") for f in json.loads(raw).get("files", [])]
    else:
        files = re.findall(r'href="[^"]*?([^"/#?]+\.(?:whl|tar\.gz|zip))(?:[#?"])', raw.decode("utf-8", "replace"))
    files = [f for f in files if f]
    vers = {}
    for f in files:
        v = _wheel_version(f) if f.endswith(".whl") else None
        if v:
            vers.setdefault(v, []).append(f)
    if vers:
        best = max(vers, key=_version_key)
        files, version = vers[best], best
    else:
        version = ""
    return {"name": name, "version": version, "summary": "", "requires_python": "", "url": index, "vs": True, **_compat(files)}


def _detail(index: str | None, name: str) -> dict | None:
    k = (index or "", name)
    hit = _details.get(k)
    if hit and time.time() - hit[0] < DETAIL_TTL:
        return hit[1]
    try:
        d = _detail_index(index, name) if index else _detail_pypi(name)
    except (SearchError, ValueError, KeyError):
        d = None
    _details[k] = (time.time(), d)
    return d


def search(query: str, whole_pypi: bool = False, index: str | None = None, offset: int = 0, limit: int = 20,
           retry: bool = False) -> dict:
    """Search project names. With an empty query it lists the VapourSynth-related names (browse mode). The result has
    a 'state' of 'ready', 'building' (name list is being downloaded: ask again shortly) or 'error'."""
    sources = [None] + ([index] if index else [])
    items: list[dict] = []
    pending = False
    errors = []
    total = 0
    for idx in sources:
        state, f, err = ensure_names(idx, retry)
        if state == "building":
            pending = True
            continue
        if state == "error":
            errors.append(err)
            continue
        scope_vs = (idx is None) and not whole_pypi
        q = query.strip()
        if not q and idx is None:
            matches = sorted(n for n in f.read_text(encoding="utf-8").split("\n") if "vapoursynth" in n.lower())
        else:
            matches = _match(f, q, scope_vs)
        total += len(matches)
        for n in matches:
            items.append({"_idx": idx, "_name": n})
    if pending and not items:
        return {"state": "building", "results": [], "total": 0}
    if errors and not items:
        return {"state": "error", "error": "; ".join(errors), "results": [], "total": 0}
    page = items[offset: offset + limit + (15 if not whole_pypi and not index else 0)]   # spare names: some get filtered out
    with ThreadPoolExecutor(max_workers=10) as ex:
        details = list(ex.map(lambda it: _detail(it["_idx"], it["_name"]), page))
    results = []
    for it, d in zip(page, details):
        if d is None:
            continue
        if it["_idx"] is None and not whole_pypi and not d["vs"]:
            continue                                      # a "vs…" name that is not about VapourSynth
        results.append({**d, "source": "index" if it["_idx"] else "PyPI"})
        if len(results) >= limit:
            break
    return {"state": "ready", "results": results, "total": total, "pending": pending,
            "next": offset + len(page) if offset + len(page) < len(items) else None,
            "errors": errors}
