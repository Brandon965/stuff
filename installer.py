"""
installer.py - one-click setup of the external tools this UI needs (Windows only).

Everything is installed into <app>/tools, nothing touches the system:

    tools/vapoursynth-portable/        VapourSynth portable: VSPipe.exe, embedded Python,
        vs-plugins/                      <- plugin DLLs (autoloaded by the portable build)
        vs-scripts/                      <- vsmlrt.py (put on sys.path by the generated scripts)
    tools/ffmpeg/                      ffmpeg build (bin/ffmpeg.exe)
    tools/manifest.json                what was installed from which release

Components (see COMPONENTS): VapourSynth, ffmpeg, vsmlrt.py, BestSource, the vs-mlrt backends as pip
wheels (vapoursynth-mlrt-ort / -ncnn / -migx), and the denoise / temporal filters: BM3D on the GPU via Vulkan
(vapoursynth-bm3dvk2 wheel) and on the CPU (vapoursynth-bm3d wheel, plus the FFTW3 DLL it needs) and vs_temporalfix (pip package vs-temporalfix). The vs-mlrt plugin DLL archives (vsmigx, vsort, vsncnn, HIP
runtime) are NOT downloaded by this installer any more.

Release assets are looked up through the GitHub API at install time (no hard-coded versions); each
component lists regexes for the asset names it needs, so a renamed asset gives a clear error that
lists what the release actually contains.

What this deliberately does NOT do: install the AMD graphics driver (Adrenalin). That is a system component
and has to come from amd.com.
"""
from __future__ import annotations

import consolelog
import collections
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).parent.resolve()
TOOLS = BASE / "tools"
IS_WIN = os.name == "nt"
NOWIN = {"creationflags": 0x08000000} if os.name == "nt" else {}  # CREATE_NO_WINDOW

GITHUB_API = "https://api.github.com"
FFMPEG_URL = "https://github.com/BtbN/FFmpeg-Builds/releases/latest/download/ffmpeg-master-latest-win64-gpl.zip"
VS_REPO = "vapoursynth/vapoursynth"
# VapourSynth release the portable install is pinned to (BestSource needs plugin API 4.3, i.e. R80 or newer).
# Override with the VS_VERSION environment variable (e.g. VS_VERSION=R81), or "latest" for the newest release.
VS_PIN = os.environ.get("VS_VERSION", "R82")
# vs-mlrt release to install vsmlrt.py from. v15.16 is the newest v15.x release (the v16 builds are experimental).
# Pre-releases are allowed here because /releases/latest never returns them. If this release does not ship the
# file, the installer logs that and falls back to the latest stable release.
# Override with MLRT_VERSION (e.g. MLRT_VERSION=v16.4.test1), or "latest" to always use the stable release.
MLRT_PIN = os.environ.get("MLRT_VERSION", "v15.16")
MLRT_REPO = "AmusementClub/vs-mlrt"
BS_REPO = "vapoursynth/bestsource"
TCANNY_REPO = "HomeOfVapourSynthEvolution/VapourSynth-TCanny"
# FFTW3 single-precision DLL that vapoursynth-bm3d loads (official 64-bit Windows build). Override with FFTW_URL.
FFTW_URL = os.environ.get("FFTW_URL", "https://www.fftw.org/pub/fftw/fftw-3.3.5-dll64.zip")
UA = "vs-upscale-webui"


class InstallError(Exception):
    pass


class Cancelled(Exception):
    pass


# --------------------------------------------------------------------------------------
# Component registry. `assets` = candidate sets of release-asset regexes; the first set where
# every regex matches an asset wins (so a fully bundled archive can be a fallback for the
# small per-plugin ones). All matching is case-insensitive.
# --------------------------------------------------------------------------------------
COMPONENTS = [
    {"id": "vapoursynth", "name": "VapourSynth (portable) + vspipe", "needs_vs": False,
     "desc": "VSPipe.exe with embedded Python, set up by VapourSynth's own portable install script "
             "(downloads embedded Python + VapourSynth)."},
    {"id": "ffmpeg", "name": "ffmpeg", "needs_vs": False,
     "desc": "BtbN win64-gpl build (x264/x265/SVT-AV1/AMF/FFV1). About 150-200 MB."},
    {"id": "vsmlrt", "name": "vsmlrt.py", "needs_vs": True, "repo": MLRT_REPO,
     "assets": [[r"^scripts\..*\.7z$"]],
     "desc": "The vs-mlrt Python wrapper the generated scripts import."},
    {"id": "bestsource", "name": "BestSource (source filter)", "needs_vs": True, "repo": BS_REPO,
     "desc": "Frame-accurate video source plugin (core.bs). It also opens still images (PNG, JPEG, WebP ...), "
             "which is how the app reads a picture."},
    {"id": "vsfpng_wheel", "name": "vsfpng PNG writer (pip wheel)", "needs_vs": True,
     "desc": "vsfpng from PyPI (core.fpng, Python 3.12+): fast PNG writer. When the input is a still image the upscaled "
             "result and the previews are written as PNG files with it (8-bit RGB)."},
    {"id": "edgemasks_wheel", "tab": "plugins", "name": "EdgeMasks (edge masks for texture transfer, pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-edgemasks from PyPI (core.edgemasks, Python 3.12+): the edge-mask plugin that replaced "
             "TCanny. Used by the Texture / detail transfer filter to protect edges."},
    {"id": "ort_wheel", "name": "DirectML / ONNX Runtime (pip wheel, experimental)", "needs_vs": True,
     "desc": "vapoursynth-mlrt-ort from PyPI, installed with pip into the portable Python. Replaces the "
             "vs-plugins vsort.dll (which is moved aside) so the plugin is not registered twice."},
    {"id": "ncnn_wheel", "name": "NCNN Vulkan (pip wheel, experimental)", "needs_vs": True,
     "desc": "vapoursynth-mlrt-ncnn from PyPI, installed with pip. Replaces the vs-plugins vsncnn.dll "
             "(moved aside)."},
    {"id": "migx_wheel", "name": "MIGraphX (pip wheel, Linux only)", "needs_vs": True,
     "os": ["linux"], "os_reason": "PyPI only publishes a Linux build of vapoursynth-mlrt-migx (no Windows or macOS wheel)",
     "desc": "vapoursynth-mlrt-migx from PyPI. Linux only: there is no Windows wheel, so this cannot be installed "
             "on Windows. Replaces the vs-plugins vsmigx.dll (moved aside) when it succeeds."},
    {"id": "bifrost_wheel", "tab": "plugins", "name": "Bifrost derainbow (pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-bifrost from PyPI (core.bifrost, Python 3.12+): temporal rainbow removal for 8-16 bit YUV."},
    {"id": "bm3dvk2_wheel", "tab": "plugins", "name": "BM3D denoise - GPU / Vulkan (pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-bm3dvk2 from PyPI (core.bm3dvk2, Python 3.12+). Runs on any GPU with a recent Vulkan "
             "driver (AMD, NVIDIA, Intel); no FFTW needed."},
    {"id": "bm3d_wheel", "tab": "plugins", "name": "BM3D denoise (pip wheel, CPU)", "needs_vs": True,
     "desc": "vapoursynth-bm3d from PyPI (core.bm3d, plugin API 4, Python 3.12+), plus libfftw3f-3.dll from fftw.org "
             "which the plugin needs. CPU only, not GPU accelerated."},
    {"id": "temporalfix", "tab": "plugins", "name": "vs_temporalfix (temporal stability, pip)", "needs_vs": True,
     "desc": "vs-temporalfix from PyPI, installed into the portable Python (Temporal fix filters). The DirectML "
             "backend works on any DX12 GPU; its cuda/cpu backends additionally need PyTorch and tensorrt needs the "
             "[tensorrt] extra, neither of which is installed here."},
    {"id": "vsjetpack_wheel", "tab": "plugins", "name": "vs-jetpack (vsmasktools, vstools, vsdenoise, ...)", "needs_vs": True,
     "desc": "vsjetpack from PyPI (Python 3.12+): the Python helper libraries (vsmasktools, vstools, vsdenoise, vsscale ...). "
             "Needed by the Restore original detail filter, and available to Custom VapourSynth code."},
    {"id": "mvtools_wheel", "tab": "plugins", "name": "MVTools motion estimation (pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-mvtools from PyPI (core.mv, Python 3.12+): Super / Analyse / Degrain / Compensate and the "
             "other motion-compensation filters. Installs the plugin only; use it from Custom VapourSynth code."},
    {"id": "dotkill_wheel", "tab": "plugins", "name": "DotKill dot crawl / rainbow removal (pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-dotkill from PyPI (core.dotkill, Python 3.12+): DotKillS, DotKillT and DotKillZ for dot "
             "crawl and rainbows in old analog sources. Installs the plugin only; use it from Custom VapourSynth code."},
    {"id": "knlm_wheel", "tab": "plugins", "name": "KNLMeansCL denoise (pip wheel, OpenCL)", "needs_vs": True,
     "desc": "vapoursynth-knlmeanscl from PyPI (core.knlm, Python 3.12+): GPU non-local means over OpenCL. "
             "Used by the Denoise (KNLMeansCL) filter."},
    {"id": "selur_scripts", "tab": "plugins", "name": "Selur's Hybrid scripts (degrain, dehalo, dering, deblock)", "needs_vs": True,
     "deps": ["mvtools_wheel", "zsmooth_wheel", "deblock_wheel", "vszip_wheel", "feel_wheel", "fmtconv_wheel"],
     "desc": "The Python scripts from github.com/Selur/VapoursynthScriptsInHybrid, downloaded into vs-scripts/selur_hybrid: "
             "Temporal degrain (TemporalDegrain2), Dehalo (FineDehalo, DeHalo_alpha), Dering (HQDeringmod, mdering) and "
             "Deblock (Deblock_QED, AutoDeblock). Installing this also installs the plugins they use (MVTools, zsmooth, "
             "deblock, vszip, vsfeel, fmtconv). The repository states no licence; the files are fetched from GitHub onto your "
             "computer and are not redistributed with this program."},
    {"id": "zsmooth_wheel", "tab": "plugins", "name": "zsmooth (RemoveGrain, Repair, Median, DCTFilter, ...) (pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-zsmooth from PyPI (core.zsmooth, Python 3.12+): fast RemoveGrain/Repair/Median/DCTFilter and "
             "temporal smoothers. Used by the Selur scripts (dehalo, deblock)."},
    {"id": "fmtconv_wheel", "tab": "plugins", "name": "fmtconv (format / bit-depth conversion, resampling) (pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-fmtconv from PyPI (core.fmtc): bit-depth conversion with dithering, resampling and matrix "
             "conversion. Needed by Deband (GradFun3) from the Selur scripts."},
    {"id": "deblock_wheel", "tab": "plugins", "name": "Deblock (H.264 deblocking filter) (pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-deblock from PyPI (core.deblock, Python 3.12+). Used by Deblock_QED / AutoDeblock."},
    {"id": "vszip_wheel", "tab": "plugins", "name": "vszip (BoxBlur, Limiter, metrics, ...) (pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-vszip from PyPI (core.vszip, Python 3.12+): faster BoxBlur/Limiter and more. Used by the "
             "Selur scripts when present."},
    {"id": "feel_wheel", "tab": "plugins", "name": "vsfeel Vulkan filters (DFTTest on the GPU) (pip wheel)", "needs_vs": True,
     "desc": "vapoursynth-feel from PyPI (core.vsfeel, Python 3.12+): Vulkan filters including DFTTest, which runs on "
             "any GPU with a recent Vulkan 1.4 driver (AMD, NVIDIA, Intel). Used by HQDeringmod and the FFT post filter "
             "of TemporalDegrain2."},
    {"id": "convert_wheel", "tab": "plugins", "name": "Model conversion for .pth / .pt / .safetensors (spandrel + PyTorch) (pip wheel)", "needs_vs": True,
     "desc": "Lets the Upscale model section convert PyTorch checkpoints to ONNX (\"Convert .pth...\"). Installs spandrel "
             "(detects the architecture) and PyTorch with pip; on Windows the PyPI PyTorch wheel is the CPU build, which is "
             "all conversion needs (several hundred MB). Not used when upscaling."},
]
COMP = {c["id"]: c for c in COMPONENTS}


def _current_os() -> str:
    return "windows" if os.name == "nt" else ("linux" if sys.platform.startswith("linux") else "darwin")


def unavailable_reason(cid: str) -> str | None:
    """Why this component cannot be installed on this OS (None = it can). A component lists the OSes it
    supports in "os"; without that key it is offered everywhere."""
    c = COMP[cid]
    allowed = c.get("os")
    if allowed and _current_os() not in allowed:
        return c.get("os_reason") or ("only available on " + ", ".join(allowed))
    return None
ORDER = [c["id"] for c in COMPONENTS]


# --------------------------------------------------------------------------------------
# Shared state (one installation at a time)
# --------------------------------------------------------------------------------------
class _State:
    def __init__(self):
        self.lock = threading.RLock()
        self.running = False
        self.cancel = threading.Event()
        self.current: str | None = None
        self.queue: list[str] = []
        self.results: dict[str, str] = {}
        self.log = collections.deque(maxlen=800)
        self.progress = {"label": "", "done": 0, "total": 0}
        self.error: str | None = None
        self.started: float | None = None
        self.finished: float | None = None
        self.proc: subprocess.Popen | None = None


STATE = _State()


def log(msg) -> None:
    for line in str(msg).splitlines():
        STATE.log.append(line.rstrip())
    try:
        consolelog.add("install", msg)
    except Exception:
        pass


def progress(label: str, done: int = 0, total: int = 0) -> None:
    STATE.progress = {"label": label, "done": done, "total": total}


def check_cancel() -> None:
    if STATE.cancel.is_set():
        raise Cancelled()


# --------------------------------------------------------------------------------------
# Network
# --------------------------------------------------------------------------------------
def http_json(url: str):
    headers = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if tok and url.startswith(GITHUB_API):     # API calls only: never forward the token to download redirects
        headers["Authorization"] = "Bearer " + tok
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def latest_release(repo: str, tag: str | None = None) -> tuple[str, list[dict]]:
    """Latest *stable* release (GitHub's 'Latest' badge; pre-releases are never returned), or the release
    with the given tag when `tag` is set."""
    try:
        j = http_json(f"{GITHUB_API}/repos/{repo}/releases/" + (f"tags/{tag}" if tag else "latest"))
    except urllib.error.HTTPError as e:
        if e.code in (403, 429):
            raise InstallError("GitHub API rate limit reached. Wait a while, or set a GITHUB_TOKEN environment "
                               "variable (any token, no scopes needed) and restart the UI.")
        raise InstallError(f"GitHub API returned HTTP {e.code} for {repo}.")
    except (urllib.error.URLError, OSError) as e:
        raise InstallError(f"Could not reach GitHub ({getattr(e, 'reason', e)}). Check your internet connection / proxy.")
    assets = []
    for a in j.get("assets", []):
        digest = (a.get("digest") or "")
        assets.append({"name": a["name"], "url": a["browser_download_url"], "size": a.get("size", 0),
                       "sha256": digest[7:] if digest.startswith("sha256:") else None})
    return j.get("tag_name", "?"), assets


def pick_asset(assets: list[dict], pattern: str) -> dict | None:
    rx = re.compile(pattern, re.I)
    return next((a for a in assets if rx.search(a["name"])), None)


def resolve_assets(cid: str, tag: str, assets: list[dict]) -> list[dict]:
    for cand in COMP[cid]["assets"]:
        got = [pick_asset(assets, rx) for rx in cand]
        if all(got):
            return got
    names = ", ".join(a["name"] for a in assets) or "(none)"
    raise InstallError(f"No matching download for '{COMP[cid]['name']}' in {COMP[cid]['repo']} {tag}. "
                       f"Expected one of: {' | '.join(' + '.join(c) for c in COMP[cid]['assets'])}. "
                       f"The release contains: {names}")


def download(url: str, dest: Path, label: str, sha256: str | None = None, size_hint: int = 0) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    last: Exception | None = None
    for attempt in range(1, 4):
        check_cancel()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            h = hashlib.sha256()
            done = 0
            with urllib.request.urlopen(req, timeout=60) as r, open(part, "wb") as f:
                total = int(r.headers.get("Content-Length") or size_hint or 0)
                progress(label, 0, total)
                while True:
                    check_cancel()
                    chunk = r.read(262144)
                    if not chunk:
                        break
                    f.write(chunk)
                    h.update(chunk)
                    done += len(chunk)
                    progress(label, done, total)
            if total and done != total:
                raise OSError(f"incomplete download ({done} of {total} bytes)")
            if sha256 and h.hexdigest().lower() != sha256.lower():
                part.unlink(missing_ok=True)
                raise InstallError(f"Checksum mismatch for {label}; the download was corrupted or altered. Try again.")
            part.replace(dest)
            return dest
        except Cancelled:
            part.unlink(missing_ok=True)
            raise
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                part.unlink(missing_ok=True)
                raise InstallError(f"Download failed: HTTP {e.code} for {url}")
            last = e
        except (urllib.error.URLError, OSError) as e:
            last = e
        log(f"  download problem ({last}); attempt {attempt}/3")
        time.sleep(2 * attempt)
    part.unlink(missing_ok=True)
    raise InstallError(f"Download failed after 3 attempts: {last}")


# --------------------------------------------------------------------------------------
# Files
# --------------------------------------------------------------------------------------
def _find_ci(folder: Path, name: str) -> Path | None:
    """Case-insensitive lookup of a direct child (Windows names are case-insensitive, Python's are not)."""
    try:
        for p in folder.iterdir():
            if p.name.lower() == name.lower():
                return p
    except OSError:
        pass
    return None


def _check_member(dest: Path, name: str) -> None:
    root = dest.resolve()
    target = (dest / name).resolve()
    if target != root and root not in target.parents:
        raise InstallError(f"Archive contains an unsafe path: {name}")


def _find_7z() -> str | None:
    for n in ("7z", "7za", "7zr"):
        p = shutil.which(n)
        if p:
            return p
    for p in (r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe"):
        if Path(p).is_file():
            return p
    return None


def extract_archive(archive: Path, dest: Path) -> None:
    progress(f"Extracting {archive.name}", 0, 0)
    dest.mkdir(parents=True, exist_ok=True)
    n = archive.name.lower()
    try:
        if n.endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                for m in z.namelist():
                    _check_member(dest, m)
                z.extractall(dest)
        elif n.endswith(".7z"):
            try:
                import py7zr
            except ImportError:
                py7zr = None
            if py7zr is not None:
                with py7zr.SevenZipFile(archive) as z:
                    for m in z.getnames():
                        _check_member(dest, m)
                    z.extractall(path=dest)
            else:
                exe = _find_7z()
                if not exe:
                    raise InstallError("Extracting .7z archives needs the 'py7zr' Python package "
                                       "(pip install py7zr, or re-run run.bat) or 7-Zip installed.")
                rc, out = run_stream([exe, "x", "-y", f"-o{dest}", str(archive)], timeout=900)
                if rc != 0:
                    raise InstallError(f"7-Zip failed to extract {archive.name} (exit {rc}).")
        else:
            raise InstallError(f"Unsupported archive type: {archive.name}")
    except (zipfile.BadZipFile, OSError) as e:
        raise InstallError(f"Could not extract {archive.name}: {e}")
    except InstallError:
        raise
    except Exception as e:  # py7zr raises its own exception types
        raise InstallError(f"Could not extract {archive.name}: {e}")


def _copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        shutil.copy2(src, dst)
    except PermissionError:
        raise InstallError(f"Cannot overwrite {dst.name}: it is in use. Stop running encodes/previews and try again.")


def _merge(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        if item.is_dir():
            _merge(item, dst / item.name)
        else:
            _copy(item, dst / item.name)


def _workdir(name: str) -> Path:
    w = TOOLS / "_work" / name
    shutil.rmtree(w, ignore_errors=True)
    w.mkdir(parents=True, exist_ok=True)
    return w


def _replace_dir(src: Path, dst: Path) -> None:
    old = None
    if dst.exists():
        old = dst.with_name(dst.name + f".old-{int(time.time())}")
        try:
            dst.rename(old)
        except OSError:
            raise InstallError(f"Cannot replace {dst}: files are in use. Stop running jobs and try again.")
    shutil.move(str(src), str(dst))
    if old is not None:
        shutil.rmtree(old, ignore_errors=True)


def run_stream(cmd: list[str], cwd: Path | None = None, timeout: int = 1800, env: dict | None = None) -> tuple[int, str]:
    """Run a process, stream its output into the log, honour cancel. stdin is closed so a script that
    wants to prompt fails instead of hanging the UI."""
    log("$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
    p = subprocess.Popen(cmd, cwd=str(cwd) if cwd else None, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, **NOWIN)
    STATE.proc = p
    out: list[str] = []

    def reader():
        for raw in iter(p.stdout.readline, b""):
            line = raw.decode("utf-8", "replace").strip()
            if line:
                out.append(line)
                log("  " + line)

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    t0 = time.time()
    try:
        while p.poll() is None:
            if STATE.cancel.is_set() or time.time() - t0 > timeout:
                _kill(p)
                if STATE.cancel.is_set():
                    raise Cancelled()
                raise InstallError(f"{Path(cmd[0]).name} timed out after {timeout // 60} minutes.")
            time.sleep(0.25)
    finally:
        STATE.proc = None
    th.join(3)
    return p.returncode, "\n".join(out)


def _kill(p: subprocess.Popen) -> None:
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, **NOWIN)
        else:
            p.kill()
    except Exception:
        pass


# --------------------------------------------------------------------------------------
# Layout / detection
# --------------------------------------------------------------------------------------
def _find_vspipe(root: Path) -> Path | None:
    """vspipe.exe sits in the root of older portable builds; R82+ is a Python wheel and keeps it in
    Lib/site-packages/vapoursynth/ (the root then only has a vspipe.bat wrapper that calls it)."""
    exe = _find_ci(root, "vspipe.exe")
    if exe:
        return exe
    lib = _find_ci(root, "lib")
    sp = _find_ci(lib, "site-packages") if lib else None
    vsd = _find_ci(sp, "vapoursynth") if sp else None
    return _find_ci(vsd, "vspipe.exe") if vsd else None


class Layout:
    def __init__(self, root: Path):
        self.root = root
        self.plugins = root / "vs-plugins"     # our plugin DLLs (autoloaded if the build supports it, and
        self.scripts = root / "vs-scripts"     # explicitly loaded by the generated scripts either way)

    @property
    def vspipe(self) -> Path | None:
        return _find_vspipe(self.root)


def find_portable() -> Layout | None:
    if not TOOLS.is_dir():
        return None
    cands = [TOOLS / "vapoursynth-portable", TOOLS]
    try:
        cands += sorted(p for p in TOOLS.iterdir() if p.is_dir() and not p.name.startswith("_"))
    except OSError:
        pass
    for d in cands:
        if d.is_dir() and _find_vspipe(d):
            return Layout(d)
    return None


def find_ffmpeg() -> Path | None:
    d = TOOLS / "ffmpeg"
    for sub in (d / "bin", d):
        exe = _find_ci(sub, "ffmpeg.exe")
        if exe:
            return exe
    return None


def find_migraphx_driver() -> Path | None:
    lay = find_portable()
    return _find_ci(lay.plugins / "vsmlrt-hip", "migraphx-driver.exe") if lay else None


def managed_path_entries() -> list[str]:
    out: list[str] = []
    ff = find_ffmpeg()
    if ff:
        out.append(str(ff.parent))
    lay = find_portable()
    if lay:
        exe = lay.vspipe
        if exe and exe.parent != lay.root:
            out.append(str(exe.parent))        # real vspipe.exe (+ vapoursynth.dll) before the root's .bat wrapper
        out.append(str(lay.root))
        hip = lay.plugins / "vsmlrt-hip"
        if hip.is_dir():
            out.append(str(hip))
    return out


def managed_plugin_dir() -> str | None:
    lay = find_portable()
    return str(lay.plugins) if lay and lay.plugins.is_dir() else None


def managed_pythonpath() -> list[str]:
    lay = find_portable()
    return [str(lay.scripts)] if lay and lay.scripts.is_dir() else []


def _detect(cid: str, lay: Layout | None) -> bool:
    if cid == "ffmpeg":
        return find_ffmpeg() is not None
    if cid == "vapoursynth":
        return lay is not None
    if lay is None:
        return False
    P = lay.plugins
    if cid == "vsmlrt":
        return _find_ci(lay.scripts, "vsmlrt.py") is not None
    if cid == "bestsource":
        try:
            return any(re.match(r"bestsource.*\.dll$", p.name, re.I) for p in P.iterdir())
        except OSError:
            return False
    if cid in WHEELS:
        return _wheel_version(lay, WHEELS[cid][0]) is not None
    if cid == "selur_scripts":
        return (lay.scripts / SELUR_DIR / "degrain.py").is_file()
    return False


def _system_has(cid: str, env: dict) -> bool:
    """Is the component available from somewhere other than tools/ (judged from the last probe)?"""
    ns = set(env.get("plugins") or []) if env.get("ok") else set()
    if cid == "vapoursynth":
        return bool(env.get("vspipe"))
    if cid == "ffmpeg":
        return bool(env.get("ffmpeg"))
    if cid == "vsmlrt":
        return bool((env.get("pymods") or {}).get("vsmlrt"))
    if cid == "temporalfix":
        return bool((env.get("pymods") or {}).get("vs_temporalfix"))
    if cid == "vsjetpack_wheel":
        return bool((env.get("pymods") or {}).get("vstools"))
    if cid == "selur_scripts":
        return bool((env.get("pymods") or {}).get("degrain"))
    return {"bestsource": "bs", "ort_wheel": "ort", "ncnn_wheel": "ncnn", "migx_wheel": "migx",
            "bm3d_wheel": "bm3d", "bm3dvk2_wheel": "bm3dvk2", "bifrost_wheel": "bifrost",
            "knlm_wheel": "knlm", "vsfpng_wheel": "fpng", "mvtools_wheel": "mv", "dotkill_wheel": "dotkill", "zsmooth_wheel": "zsmooth",
            "deblock_wheel": "deblock", "vszip_wheel": "vszip", "feel_wheel": "vsfeel",
            "fmtconv_wheel": "fmtc", "edgemasks_wheel": "edgemasks"}.get(cid) in ns


def _manifest() -> dict:
    try:
        return json.loads((TOOLS / "manifest.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _record(cid: str, version: str) -> None:
    m = _manifest()
    m[cid] = {"version": version, "time": time.strftime("%Y-%m-%d %H:%M")}
    TOOLS.mkdir(parents=True, exist_ok=True)
    (TOOLS / "manifest.json").write_text(json.dumps(m, indent=2), encoding="utf-8")


def status(env: dict | None = None) -> dict:
    env = env or {}
    lay = find_portable()
    man = _manifest()
    comps = []
    for c in COMPONENTS:
        managed = _detect(c["id"], lay)
        system = (not managed) and _system_has(c["id"], env)
        comps.append({"id": c["id"], "name": c["name"], "desc": c["desc"], "needs_vs": c["needs_vs"],
                      "tab": c.get("tab", "setup"),
                      "installed": managed, "present": managed or system,
                      "available": unavailable_reason(c["id"]) is None, "unavailable": unavailable_reason(c["id"]),
                      "source": "managed" if managed else ("system" if system else None),
                      "version": (man.get(c["id"]) or {}).get("version")})
    s = STATE
    return {"supported": IS_WIN, "tools_dir": str(TOOLS), "running": s.running, "current": s.current,
            "queue": list(s.queue), "results": dict(s.results), "error": s.error,
            "progress": dict(s.progress), "log": list(s.log)[-250:], "components": comps,
            "custom": [{"package": k[4:], "version": v.get("version"), "time": v.get("time")}
                       for k, v in man.items() if k.startswith("pip:")]}


# --------------------------------------------------------------------------------------
# Installers
# --------------------------------------------------------------------------------------
def _need_layout() -> Layout:
    lay = find_portable()
    if not lay:
        raise InstallError("VapourSynth (portable) is not installed yet - install that first.")
    lay.plugins.mkdir(parents=True, exist_ok=True)
    lay.scripts.mkdir(parents=True, exist_ok=True)
    return lay


def _install_vapoursynth() -> None:
    tag, assets = latest_release(VS_REPO, None if VS_PIN.lower() == "latest" else VS_PIN)
    # R82 ships the script zipped (Install-Portable-VapourSynth-R82.zip); older releases shipped a bare .ps1.
    a = pick_asset(assets, r"^Install-Portable-VapourSynth-R\d+.*\.(ps1|zip)$")
    if not a:
        raise InstallError(f"VapourSynth {tag} has no 'Install-Portable-VapourSynth' script among its assets "
                           f"({', '.join(x['name'] for x in assets) or 'none'}). Install VapourSynth manually "
                           f"and set the vspipe path in Settings.")
    TOOLS.mkdir(parents=True, exist_ok=True)
    dl = TOOLS / "_downloads" / a["name"]
    download(a["url"], dl, a["name"], a.get("sha256"), a.get("size", 0))
    script = TOOLS / "Install-Portable-VapourSynth.ps1"
    if dl.suffix.lower() == ".zip":
        work = _workdir("vs-installer")
        extract_archive(dl, work)
        found = next((p for p in work.rglob("*.ps1") if p.name.lower().startswith("install-portable-vapoursynth")), None)
        if not found:
            raise InstallError(f"{a['name']} did not contain an Install-Portable-VapourSynth .ps1 script.")
        # sits next to where it runs (tools/), so a script-relative or cwd-relative target both land in tools/
        shutil.copy2(found, script)
        shutil.rmtree(work, ignore_errors=True)
    else:
        shutil.copy2(dl, script)
    dl.unlink(missing_ok=True)
    progress("Running the VapourSynth portable installer", 0, 0)
    log(f"Running the official portable installer for VapourSynth {tag} (it downloads embedded Python + "
        f"VapourSynth; this takes a minute or two)...")
    ps = shutil.which("powershell") or "powershell.exe"
    base = [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    # If this UI was started from PowerShell 7, PSModulePath points Windows PowerShell 5.1 at PS7's modules
    # (its Expand-Archive then fails with 'Cannot find an overload for ExtractToDirectory'). Unset it so
    # PowerShell uses its own default module path.
    env = os.environ.copy()
    for k in [k for k in env if k.lower() == "psmodulepath"]:
        del env[k]
    # a previous failed attempt leaves a folder without VSPipe.exe behind; start clean
    stale = TOOLS / "vapoursynth-portable"
    if stale.exists() and not _find_vspipe(stale):
        shutil.rmtree(stale, ignore_errors=True)
    rc, out = run_stream(base + ["-Unattended"], cwd=TOOLS, env=env)
    if rc != 0 and re.search(r"Unattended", out, re.I) and re.search(r"parameter|argument", out, re.I):
        log("The script does not know -Unattended; retrying without it.")
        rc, out = run_stream(base, cwd=TOOLS, env=env)
    lay = find_portable()
    if not lay:
        # The script reports success even when its steps failed, so judge by the result, not the exit code.
        hint = ""
        if re.search(r"ExtractToDirectory", out):
            hint = " Archive extraction failed inside PowerShell (a PowerShell module version problem)."
        elif re.search(r"could not be resolved|remote name|SSL|TLS|timed out|Unable to connect", out, re.I):
            hint = " A download seems to have failed; check your connection, proxy or firewall."
        raise InstallError(f"The VapourSynth portable installer did not produce VSPipe.exe (exit code {rc}).{hint} "
                           f"See the log above. You can install VapourSynth yourself and point Settings at vspipe.")
    if rc != 0:
        log(f"Warning: installer exited with code {rc} but VSPipe.exe is present; continuing.")
    lay.plugins.mkdir(exist_ok=True)
    lay.scripts.mkdir(exist_ok=True)
    script.unlink(missing_ok=True)
    _record("vapoursynth", tag)


def _install_ffmpeg() -> None:
    zp = TOOLS / "_downloads" / "ffmpeg.zip"
    download(FFMPEG_URL, zp, "ffmpeg (BtbN win64-gpl)")
    work = _workdir("ffmpeg")
    extract_archive(zp, work)
    exe = next((p for p in work.rglob("*") if p.is_file() and p.name.lower() == "ffmpeg.exe"), None)
    if not exe:
        raise InstallError("The ffmpeg archive did not contain ffmpeg.exe.")
    root = exe.parent.parent if exe.parent.name.lower() == "bin" else exe.parent
    _replace_dir(root, TOOLS / "ffmpeg")
    shutil.rmtree(work, ignore_errors=True)
    zp.unlink(missing_ok=True)
    _record("ffmpeg", "BtbN master-latest " + time.strftime("%Y-%m-%d"))


def _unwrap(stage: Path) -> Path:
    """Descend through a lone wrapper folder (e.g. 'vsmlrt-windows-x64-migraphx.v15.16/')."""
    known = {"vs-plugins", "vs-scripts", "scripts", "models", "vsmlrt-hip"}
    cur = stage
    for _ in range(2):
        items = list(cur.iterdir())
        if len(items) == 1 and items[0].is_dir() and items[0].name.lower() not in known:
            cur = items[0]
        else:
            break
    return cur


def _merge_mlrt(stage: Path, lay: Layout) -> None:
    """Place the contents of a vs-mlrt archive: vs-plugins/ and loose DLLs/dirs (vsmlrt-hip/, models/)
    go to the plugin folder, *.py and vs-scripts/ go to the scripts folder."""
    root = _unwrap(stage)
    for item in sorted(root.iterdir()):
        n = item.name.lower()
        if item.is_dir() and n == "vs-plugins":
            _merge(item, lay.plugins)
        elif item.is_dir() and n in ("vs-scripts", "scripts"):
            _merge(item, lay.scripts)
        elif item.is_file() and n.endswith(".py"):
            _copy(item, lay.scripts / item.name)
        elif item.is_dir():
            _merge(item, lay.plugins / item.name)
        else:
            _copy(item, lay.plugins / item.name)


# vsmlrt.py was written for VapourSynth builds that return plugin text (paths, device names, versions) as
# bytes. Newer VapourSynth returns str, which makes it fail with "'str' object has no attribute 'decode'".
_VSMLRT_MARK = "# vsmlrt str/bytes compat (added by the installer)"
HELPERS = f'''
{_VSMLRT_MARK}
def _vsb(x):
    return x.encode() if isinstance(x, str) else x


def _vss(x):
    return x.decode() if isinstance(x, (bytes, bytearray)) else x

'''
# vsmlrt.py and the backend plugins are released separately (the pip wheels are newer than the vsmlrt.py from the
# vs-mlrt v15.16 release). A plugin whose Model() no longer takes an argument vsmlrt.py passes fails with
# "Model: Function does not take argument(s) named builtin". This wrapper reads the plugin function's own
# signature and drops the keyword arguments it does not declare.
_VSMLRT_MARK2 = "# vsmlrt plugin-signature compat (added by the installer)"
HELPERS2 = "\n" + _VSMLRT_MARK2 + '''
def _vscompat(f):
    sig = getattr(f, "signature", None)
    if not isinstance(sig, str) or not sig:
        return f
    known = {p.split(":", 1)[0].strip() for p in sig.split(";") if p.strip()}

    def wrapper(*args, **kwargs):
        drop = [k for k in kwargs if k not in known]
        if drop:
            import sys as _sys
            print("[vsmlrt compat] the installed plugin does not take: " + ", ".join(drop) + " - ignoring",
                  file=_sys.stderr)
            for k in drop:
                del kwargs[k]
        return f(*args, **kwargs)
    return wrapper

'''


def _patch_vsmlrt_source(src: str) -> str:
    anchor = "from vapoursynth import core\n"
    if anchor not in src:
        raise ValueError("anchor not found")
    if _VSMLRT_MARK not in src:
        src = src.replace(anchor, anchor + HELPERS, 1)
        # plugin paths: keep them bytes so the b"" comparisons and .decode() keep working
        src = re.sub(r'(core\.\w+\.Version\(\)\["path"\])', r'_vsb(\1)', src)
        # text fields that were assumed to be bytes
        src = re.sub(r'(core\.\w+\.DeviceProperties\(device_id\)\["name"\])\.decode\(\)', r'_vss(\1)', src)
        src = re.sub(r'(core\.migx\.Version\(\)\["migraphx_version_build"\])\.decode\(\)', r'_vss(\1)', src)
        src = re.sub(r'(core\.ort\.Version\(\)\.get\("onnxruntime_version", b"0\.0\.0"\))\.split', r'_vsb(\1).split', src)
        src = re.sub(r'(core\.ov\.Version\(\)\.get\("openvino_version", b"0\.0\.0"\))\.split', r'_vsb(\1).split', src)
        src = src.replace('core.akarin.Version()["expr_features"]', '_vsb(core.akarin.Version()["expr_features"])')
    if _VSMLRT_MARK2 not in src:
        src = src.replace(anchor, anchor + HELPERS2, 1)
        src = re.sub(r'\bcore\.(ort|ncnn|migx|ov|trt|trt_rtx)\.Model\(', r'_vscompat(core.\1.Model)(', src)
    return src


def _patch_vsmlrt_file(lay: Layout) -> None:
    f = _find_ci(lay.scripts, "vsmlrt.py")
    if not f:
        return
    try:
        src = f.read_text(encoding="utf-8")
        new = _patch_vsmlrt_source(src)
    except (OSError, ValueError, UnicodeDecodeError) as e:
        log(f"Warning: could not apply the str/bytes compatibility patch to vsmlrt.py ({e}).")
        return
    if new != src:
        f.write_text(new, encoding="utf-8")
        log("Patched vsmlrt.py for plugins that return text as str instead of bytes.")


def ensure_vsmlrt_compat() -> None:
    """Idempotent: bring an already-installed vsmlrt.py up to the current patch level (cheap: one file read)."""
    try:
        lay = find_portable()
        if lay:
            _patch_vsmlrt_file(lay)
    except Exception:  # never block a job over this
        pass


def _install_mlrt(cid: str) -> None:
    lay = _need_layout()
    repo = COMP[cid]["repo"]
    if repo == MLRT_REPO and MLRT_PIN.lower() != "latest":
        try:
            tag, assets = latest_release(repo, MLRT_PIN)
            picks = resolve_assets(cid, tag, assets)
        except InstallError as e:
            log(f"Warning: {MLRT_PIN} cannot supply '{COMP[cid]['name']}' ({e}). "
                f"Falling back to the latest stable vs-mlrt release for this component.")
            tag, assets = latest_release(repo)
            picks = resolve_assets(cid, tag, assets)
    else:
        tag, assets = latest_release(repo)
        picks = resolve_assets(cid, tag, assets)
    log(f"Installing {COMP[cid]['name']} from vs-mlrt {tag}: {', '.join(a['name'] for a in picks)}")
    for a in picks:
        zp = TOOLS / "_downloads" / a["name"]
        download(a["url"], zp, a["name"], a.get("sha256"), a.get("size", 0))
        work = _workdir(f"{cid}-{Path(a['name']).stem}")
        extract_archive(zp, work)
        _merge_mlrt(work, lay)
        shutil.rmtree(work, ignore_errors=True)
        zp.unlink(missing_ok=True)
    if cid == "vsmlrt":
        _patch_vsmlrt_file(lay)
    if not _detect(cid, lay):
        raise InstallError(f"Installed {', '.join(a['name'] for a in picks)} but the expected files were not found "
                           f"afterwards - the archive layout may have changed. Check {lay.plugins}.")
    _record(cid, tag)


def _install_bestsource() -> None:
    lay = _need_layout()
    tag, assets = latest_release(BS_REPO)
    a = pick_asset(assets, r"^BestSource.*\.(7z|zip)$")
    if not a:
        raise InstallError(f"No BestSource Windows archive in {BS_REPO} {tag} "
                           f"(assets: {', '.join(x['name'] for x in assets) or 'none'}).")
    zp = TOOLS / "_downloads" / a["name"]
    download(a["url"], zp, a["name"], a.get("sha256"), a.get("size", 0))
    work = _workdir("bestsource")
    extract_archive(zp, work)
    dlls = [p for p in work.rglob("*") if p.is_file() and re.match(r"bestsource.*\.dll$", p.name, re.I)]
    if not dlls:
        raise InstallError("The BestSource archive did not contain BestSource.dll.")
    # prefer the 64-bit build if the archive carries several
    dlls.sort(key=lambda p: (0 if re.search(r"x64|win64|64", str(p.relative_to(work)), re.I) else 1, len(str(p))))
    _copy(dlls[0], lay.plugins / dlls[0].name)
    shutil.rmtree(work, ignore_errors=True)
    zp.unlink(missing_ok=True)
    _record("bestsource", tag)


def _portable_python(lay: Layout) -> Path | None:
    return _find_ci(lay.root, "python.exe")


# component id -> (pip package, DLL in vs-plugins that the wheel's plugin replaces)
WHEELS = {
    "ort_wheel": ("vapoursynth-mlrt-ort", "vsort.dll"),
    "ncnn_wheel": ("vapoursynth-mlrt-ncnn", "vsncnn.dll"),
    "migx_wheel": ("vapoursynth-mlrt-migx", "vsmigx.dll"),
    "bm3d_wheel": ("vapoursynth-bm3d", "bm3d.dll"),
    "bm3dvk2_wheel": ("vapoursynth-bm3dvk2", "bm3dvk2.dll"),
    "bifrost_wheel": ("vapoursynth-bifrost", "bifrost.dll"),
    "mvtools_wheel": ("vapoursynth-mvtools", "mvtools.dll"),
    "dotkill_wheel": ("vapoursynth-dotkill", "dotkill.dll"),
    "vsfpng_wheel": ("vsfpng", None),
    "knlm_wheel": ("vapoursynth-knlmeanscl", None),
    "temporalfix": ("vs-temporalfix", None),      # pure Python: no plugin DLL to move aside
    "vsjetpack_wheel": ("vsjetpack", None),
    "zsmooth_wheel": ("vapoursynth-zsmooth", None),
    "deblock_wheel": ("vapoursynth-deblock", None),
    "vszip_wheel": ("vapoursynth-vszip", None),
    "feel_wheel": ("vapoursynth-feel", None),
    "fmtconv_wheel": ("vapoursynth-fmtconv", None),
    "edgemasks_wheel": ("vapoursynth-edgemasks", None),
    "convert_wheel": ("spandrel", None),          # pulls in torch + torchvision
}
# component id -> python module that must import after the pip install (checked and logged, not fatal)
WHEEL_IMPORT = {"temporalfix": "vs_temporalfix", "vsjetpack_wheel": "vsmasktools", "convert_wheel": "spandrel"}


def _wheel_version(lay: Layout, pkg: str) -> str | None:
    """Version of a pip-installed package in the portable Python, or None."""
    stem = re.escape(pkg).replace(r"\-", "[_-]")
    for sp in (lay.root / "Lib" / "site-packages", lay.root / "site-packages"):
        try:
            for d in sp.iterdir():
                m = re.match(stem + r"-(.+)\.dist-info$", d.name, re.I)
                if m:
                    return m.group(1)
        except OSError:
            continue
    return None


def _install_wheel(cid: str) -> None:
    why = unavailable_reason(cid)
    if why:
        raise InstallError(f"{COMP[cid]['name']} cannot be installed on this system: {why}.")
    pkg, dll = WHEELS[cid]
    lay = _need_layout()
    py = _portable_python(lay)
    if not py:
        raise InstallError(f"No python.exe found in {lay.root}; this VapourSynth layout cannot run pip. "
                           f"Install the VapourSynth portable build, or run: pip install {pkg} "
                           f"with the Python your VapourSynth uses.")
    progress(f"Installing {pkg} with pip", 0, 0)
    log(f"Running pip with {py} ...")
    rc, out = run_stream([str(py), "-m", "pip", "install", "--upgrade", "--no-input", "--only-binary=:all:", pkg], cwd=lay.root)
    if rc != 0:
        hint = ""
        if re.search(r"No module named pip", out):
            hint = (" The portable Python has no pip. Run: python -m ensurepip, or download get-pip.py "
                    "and run it with that python.exe, then try again.")
        elif re.search(r"No matching distribution|Could not find a version", out):
            hint = (f" pip found no {pkg} build for this Windows/Python combination (the wheel needs Python 3.12+, "
                    f"and some packages, like the MIGraphX one on PyPI, only have Linux wheels). "
                    f"If you have an index that carries one, set PIP_EXTRA_INDEX_URL and try again.")
        raise InstallError(f"pip failed (exit code {rc}).{hint} See the log above.")
    ver = _wheel_version(lay, pkg)
    if not ver:
        raise InstallError(f"pip reported success but {pkg} is not in the portable Python's "
                           f"site-packages. Check {lay.root}.")
    # The wheel registers its plugin itself; a second copy in vs-plugins would be loaded by the generated
    # scripts as well and clash, so move it aside (not deleted).
    old = lay.plugins / dll if dll else None
    if old is not None and old.exists():
        dst = lay.plugins / (dll + ".disabled")
        dst.unlink(missing_ok=True)
        old.rename(dst)
        log(f"Moved vs-plugins\\{dll} to {dll}.disabled so the pip wheel's plugin is the only one loaded.")
    mod = WHEEL_IMPORT.get(cid)
    if mod:
        _check_import(lay, py, mod)
    _record(cid, ver)
    if cid == "bm3d_wheel":
        _ensure_fftw(lay)     # after recording: the wheel itself is installed even if this download fails


def _check_import(lay: Layout, py: Path, mod: str) -> None:
    """Import `mod` in the portable Python the way the generated scripts would (vs-scripts on sys.path) and log the
    result. Not fatal: a failure here usually means a missing plugin/backend that the log line explains."""
    code = (f"import sys; sys.path.insert(0, r'{lay.scripts}'); import {mod}; "
            f"print('{mod} imported OK', getattr({mod}, '__version__', ''))")
    rc, out = run_stream([str(py), "-c", code], cwd=lay.root, timeout=180)
    if rc == 0:
        return
    tail = " | ".join(out.splitlines()[-3:]) if out else "no output"
    log(f"Warning: the package installed, but 'import {mod}' failed: {tail}")
    log(f"The filter may still fail until that is fixed (often a missing dependency; see the output above).")


def _has_fftw(lay: Layout) -> bool:
    dirs = [lay.root, lay.plugins]
    vp = lay.vspipe
    if vp:
        dirs.append(vp.parent)
    return any(_find_ci(d, "libfftw3f-3.dll") for d in dirs)


def _ensure_fftw(lay: Layout) -> None:
    """vapoursynth-bm3d needs libfftw3f-3.dll on the search path. The portable root is on PATH for every job
    (see managed_path_entries), so the DLL goes there."""
    if _has_fftw(lay):
        log("libfftw3f-3.dll is already present.")
        return
    zp = TOOLS / "_downloads" / "fftw-dll64.zip"
    try:
        download(FFTW_URL, zp, "FFTW3 (libfftw3f-3.dll)")
        work = _workdir("fftw")
        extract_archive(zp, work)
        dll = next((p for p in work.rglob("*") if p.is_file() and p.name.lower() == "libfftw3f-3.dll"), None)
        if not dll:
            raise InstallError("the FFTW archive did not contain libfftw3f-3.dll")
        _copy(dll, lay.root / "libfftw3f-3.dll")
        log(f"Copied libfftw3f-3.dll to {lay.root}")
    except InstallError as e:
        raise InstallError(f"vapoursynth-bm3d is installed, but libfftw3f-3.dll could not be fetched ({e}). Download "
                           f"FFTW3 for Windows (fftw-3.3.5-dll64.zip from fftw.org), take libfftw3f-3.dll out of it "
                           f"and put it in {lay.root}.")
    finally:
        shutil.rmtree(TOOLS / "_work" / "fftw", ignore_errors=True)
        zp.unlink(missing_ok=True)


INSTALLERS = {
    "vapoursynth": _install_vapoursynth,
    "ffmpeg": _install_ffmpeg,
    "bestsource": _install_bestsource,
    "vsmlrt": lambda: _install_mlrt("vsmlrt"),
    "ort_wheel": lambda: _install_wheel("ort_wheel"),
    "ncnn_wheel": lambda: _install_wheel("ncnn_wheel"),
    "migx_wheel": lambda: _install_wheel("migx_wheel"),
    "bm3d_wheel": lambda: _install_wheel("bm3d_wheel"),
    "bm3dvk2_wheel": lambda: _install_wheel("bm3dvk2_wheel"),
    "bifrost_wheel": lambda: _install_wheel("bifrost_wheel"),
    "temporalfix": lambda: _install_wheel("temporalfix"),
    "vsjetpack_wheel": lambda: _install_wheel("vsjetpack_wheel"),
    "knlm_wheel": lambda: _install_wheel("knlm_wheel"),
    "mvtools_wheel": lambda: _install_wheel("mvtools_wheel"),
    "dotkill_wheel": lambda: _install_wheel("dotkill_wheel"),
    "vsfpng_wheel": lambda: _install_wheel("vsfpng_wheel"),
    "zsmooth_wheel": lambda: _install_wheel("zsmooth_wheel"),
    "deblock_wheel": lambda: _install_wheel("deblock_wheel"),
    "vszip_wheel": lambda: _install_wheel("vszip_wheel"),
    "feel_wheel": lambda: _install_wheel("feel_wheel"),
    "fmtconv_wheel": lambda: _install_wheel("fmtconv_wheel"),
    "edgemasks_wheel": lambda: _install_wheel("edgemasks_wheel"),
    "convert_wheel": lambda: _install_wheel("convert_wheel"),
    "selur_scripts": lambda: _install_selur(),
}


# --------------------------------------------------------------------------------------
# Any package from PyPI (or another index), chosen by name in the Plugins & filters tab
# --------------------------------------------------------------------------------------
_PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9,._-]+\])?(==[A-Za-z0-9.+!*_-]+)?$")
_INDEX_RE = re.compile(r"^https?://[^\s]+$", re.I)


SELUR_DIR = "selur_hybrid"
SELUR_ZIP = "https://codeload.github.com/Selur/VapoursynthScriptsInHybrid/zip/refs/heads/master"


def _install_selur() -> None:
    """Download the repository zip and copy its .py files (flat modules that import each other) into
    vs-scripts/selur_hybrid. The folder is appended to sys.path by the generated filter code, not inserted, because the
    modules have generic names (helpers, misc, color, sharpen, ...)."""
    lay = _need_layout()
    work = _workdir("selur")
    zp = download(SELUR_ZIP, work / "selur.zip", "Selur's Hybrid scripts")
    stage = work / "x"
    extract_archive(zp, stage)
    src = _unwrap(stage)
    files = [f for f in src.glob("*.py") if f.is_file()]
    need = {"degrain.py", "dehalo.py", "dering.py", "deblock.py", "helpers.py", "misc.py", "color.py", "sharpen.py",
            "deband.py", "denoise.py", "antiAliasing.py", "artifacts.py", "chromashift.py", "derainbow.py",
            "removeDirt.py", "msmoosh.py", "linedarken.py", "fromDoom9.py"}
    missing = sorted(need - {f.name for f in files})
    if missing:
        raise InstallError("The downloaded repository does not contain " + ", ".join(missing)
                           + ". The repository layout may have changed.")
    new = work / "out"
    new.mkdir()
    for f in files:
        shutil.copy2(f, new / f.name)
    lay.scripts.mkdir(parents=True, exist_ok=True)
    _replace_dir(new, lay.scripts / SELUR_DIR)
    log(f"Copied {len(files)} scripts to {lay.scripts / SELUR_DIR}")
    py = _portable_python(lay)
    if py:       # the import closure of the four scripts, tried the way the generated script does
        code = (f"import sys; sys.path.append(r'{lay.scripts / SELUR_DIR}'); "
                "import degrain, dehalo, dering, deblock; print('selur scripts import OK')")
        rc, out = run_stream([str(py), "-c", code], cwd=lay.root, timeout=180)
        if rc != 0:
            tail = " | ".join(out.splitlines()[-3:]) if out else "no output"
            log(f"Warning: the scripts were copied, but importing them failed: {tail}")
    _record("selur_scripts", time.strftime("%Y-%m-%d"))


def _install_pip_custom(cid: str, pkg: str, index: str | None) -> None:
    lay = _need_layout()
    py = _portable_python(lay)
    if not py:
        raise InstallError(f"No python.exe found in {lay.root}; this VapourSynth layout cannot run pip.")
    progress(f"Installing {pkg} with pip", 0, 0)
    cmd = [str(py), "-m", "pip", "install", "--upgrade", "--no-input", "--only-binary=:all:"]
    if index:
        cmd += ["--extra-index-url", index]
    cmd += ["--", pkg]
    log(f"Running: pip install {pkg}" + (f"  (extra index {index})" if index else ""))
    rc, out = run_stream(cmd, cwd=lay.root)
    if rc != 0:
        hint = ""
        if re.search(r"No module named pip", out):
            hint = " The portable Python has no pip. Run: python -m ensurepip, then try again."
        elif re.search(r"No matching distribution|Could not find a version", out):
            hint = (f" pip found no prebuilt build of {pkg} for this Windows/Python combination (source builds are "
                    f"not attempted). Check the package name and that it publishes a win_amd64 wheel for your Python "
                    f"version, or add the index that carries it.")
        raise InstallError(f"pip failed (exit code {rc}).{hint} See the log above.")
    name = re.split(r"[\[=]", pkg, 1)[0]
    rc, show = run_stream([str(py), "-m", "pip", "show", name], cwd=lay.root)
    m = re.search(r"^Version:\s*(\S+)", show or "", re.M)
    _record(cid, m.group(1) if m else "installed")


def start_custom(pkg: str, index: str | None = None, on_done=None) -> str:
    """Install one named pip package into the portable Python in the background (same runner/log as the
    components). Only plain package names (optionally ==version) and http(s) index URLs are accepted, so nothing
    typed here can be interpreted as a pip option."""
    if not IS_WIN:
        raise InstallError("Automatic setup is only available on Windows.")
    pkg = (pkg or "").strip()
    index = (index or "").strip() or None
    if not _PKG_RE.match(pkg):
        raise InstallError("Enter a package name such as vapoursynth-akarin, optionally with ==version.")
    if index and not _INDEX_RE.match(index):
        raise InstallError("The extra index must be an http(s) URL.")
    cid = "pip:" + pkg
    COMP[cid] = {"id": cid, "name": f"pip: {pkg}", "needs_vs": True, "desc": ""}
    INSTALLERS[cid] = lambda: _install_pip_custom(cid, pkg, index)
    with STATE.lock:
        if STATE.running:
            raise InstallError("An installation is already running.")
        want = ["vapoursynth", cid] if not find_portable() else [cid]
        STATE.cancel.clear()
        STATE.running, STATE.queue, STATE.results, STATE.error = True, list(want), {}, None
        STATE.started, STATE.finished, STATE.current = time.time(), None, None
        STATE.log.clear()
        progress("", 0, 0)
    threading.Thread(target=_run, args=(want, on_done), daemon=True).start()
    return cid


# --------------------------------------------------------------------------------------
# Runner
# --------------------------------------------------------------------------------------
def start(ids: list[str], on_done=None) -> list[str]:
    """Start installing `ids` (in dependency order) in a background thread. Returns the final list."""
    if not IS_WIN:
        raise InstallError("Automatic setup is only available on Windows.")
    unknown = [i for i in ids if i not in COMP]
    if unknown:
        raise InstallError(f"Unknown component: {unknown[0]}")
    for i in ids:
        why = unavailable_reason(i)
        if why:
            raise InstallError(f"{COMP[i]['name']} cannot be installed on this system: {why}.")
    with STATE.lock:
        if STATE.running:
            raise InstallError("An installation is already running.")
        chosen = set(ids)
        for i in list(chosen):                       # a component can pull in the plugins it needs
            chosen.update(COMP[i].get("deps", []))
        want = [i for i in ORDER if i in chosen]
        if not want:
            raise InstallError("Nothing selected.")
        if any(COMP[i]["needs_vs"] for i in want) and not find_portable() and "vapoursynth" not in want:
            want.insert(0, "vapoursynth")
        STATE.cancel.clear()
        STATE.running, STATE.queue, STATE.results, STATE.error = True, list(want), {}, None
        STATE.started, STATE.finished, STATE.current = time.time(), None, None
        STATE.log.clear()
        progress("", 0, 0)
    threading.Thread(target=_run, args=(want, on_done), daemon=True).start()
    return want


def cancel() -> None:
    STATE.cancel.set()
    p = STATE.proc
    if p is not None and p.poll() is None:
        _kill(p)


def _run(ids: list[str], on_done) -> None:
    try:
        for cid in ids:
            if STATE.cancel.is_set():
                break
            if COMP[cid]["needs_vs"] and not find_portable():
                STATE.results[cid] = "skipped: VapourSynth is not installed"
                log(f"[skip] {COMP[cid]['name']}: VapourSynth is not installed")
                continue
            STATE.current = cid
            log(f"=== {COMP[cid]['name']} ===")
            try:
                INSTALLERS[cid]()
                STATE.results[cid] = "ok"
                log(f"[ok] {COMP[cid]['name']}")
            except Cancelled:
                STATE.results[cid] = "cancelled"
                log("[cancelled]")
                break
            except InstallError as e:
                STATE.results[cid] = f"failed: {e}"
                log(f"[error] {e}")
            except Exception as e:  # noqa: BLE001
                STATE.results[cid] = f"failed: {e}"
                log(f"[error] unexpected: {type(e).__name__}: {e}")
        failed = [k for k, v in STATE.results.items() if v.startswith("failed")]
        if failed:
            STATE.error = "; ".join(f"{COMP[k]['name']}: {STATE.results[k][8:]}" for k in failed)
    finally:
        shutil.rmtree(TOOLS / "_work", ignore_errors=True)
        STATE.current = None
        STATE.queue = []
        progress("", 0, 0)
        # Re-detect BEFORE reporting "not running": the UI refreshes its filter lists the moment it sees the
        # install end, and it must get the new plugin list, not the one from before the install.
        if on_done:
            try:
                log("Re-detecting plugins ...")
                on_done()
            except Exception as e:  # noqa: BLE001
                log(f"[warn] post-install check failed: {e}")
        STATE.finished = time.time()
        STATE.running = False
