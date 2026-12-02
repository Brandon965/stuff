"""
VS Upscale WebUI - local web front-end for VapourSynth + vs-mlrt upscaling.

Run: python app.py (then open http://127.0.0.1:8787)

Binds to 127.0.0.1 only: the UI can read your disk and run processes, so don't expose it.
"""
from __future__ import annotations

import collections
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import uuid
import zipfile
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

import vsgen

BASE = Path(__file__).parent.resolve()
DATA = BASE / "data"
JOBS_DIR = DATA / "jobs"
SETTINGS_FILE = DATA / "settings.json"
PRESETS_FILE = DATA / "presets.json"

for d in (DATA, JOBS_DIR, BASE / "models"):
    d.mkdir(parents=True, exist_ok=True)

IS_WIN = os.name == "nt"
NOWIN = {"creationflags": 0x08000000} if IS_WIN else {}  # CREATE_NO_WINDOW

app = Flask(__name__, static_folder=str(BASE / "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 ** 3  # model uploads

# --------------------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------------------
DEFAULT_SETTINGS = {
    "vspipe": "vspipe",
    "ffmpeg": "ffmpeg",
    "models_dirs": [str(BASE / "models")],
    "output_dir": "",  # empty = next to the source file
    "output_suffix": " [upscaled]",
    "extra_path": "",  # one directory per line, prepended to PATH (e.g. HIP/MIGraphX bin)
    "extra_env": "",  # KEY=VALUE per line (e.g. ROCM_PATH=..., HSA_OVERRIDE_GFX_VERSION=...)
}

_lock = threading.RLock()


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def get_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    s.update(load_json(SETTINGS_FILE, {}))
    return s


def make_env(settings: dict | None = None) -> dict:
    s = settings or get_settings()
    env = os.environ.copy()
    extra = [p.strip() for p in s.get("extra_path", "").splitlines() if p.strip()]
    if extra:
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    for line in s.get("extra_env", "").splitlines():
        line = line.strip()
        if line and "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    env["PYTHONUNBUFFERED"] = "1"
    return env


def which(exe: str, env: dict) -> str | None:
    if os.path.isabs(exe) or os.sep in exe:
        return exe if Path(exe).exists() else None
    return shutil.which(exe, path=env.get("PATH"))


# --------------------------------------------------------------------------------------
# Dependency Management
# --------------------------------------------------------------------------------------
def check_dependency_status() -> dict:
    """Check the status of all dependencies."""
    s = get_settings()
    env = make_env(s)

    status = {
        "python": {
            "installed": True,
            "version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "path": sys.executable,
            "ok": sys.version_info >= (3, 10)
        },
        "vapoursynth": {"installed": False, "version": None, "path": None, "ok": False, "error": None, "auto_fixed": False},
        "vspipe": {"installed": False, "path": None, "ok": False},
        "ffmpeg": {"installed": False, "version": None, "path": None, "ok": False},
        "vsmlrt": {"installed": False, "path": None, "backends": [], "ok": False},
    }

    # Check VapourSynth
    vs_error = None
    try:
        import vapoursynth as vs
        core = vs.core
        status["vapoursynth"]["installed"] = True
        status["vapoursynth"]["version"] = str(core).splitlines()[0]
        status["vapoursynth"]["ok"] = True

        vspipe = which(s["vspipe"], env)
        if vspipe:
            status["vspipe"]["installed"] = True
            status["vspipe"]["path"] = vspipe
            status["vspipe"]["ok"] = True
    except ImportError:
        status["vapoursynth"]["error"] = "VapourSynth module not found"
    except Exception as e:
        vs_error = str(e)
        status["vapoursynth"]["error"] = vs_error

        # Check for common configuration errors and try to auto-fix
        error_msg = vs_error.lower()
        if "vsscript" in error_msg or ("config" in error_msg and "python" in error_msg):
            print("[auto-fix] Detected VapourSynth configuration error, attempting to fix...")
            fix_result = _try_fix_vapoursynth_config()
            if fix_result["success"]:
                status["vapoursynth"]["auto_fixed"] = True
                status["vapoursynth"]["error"] = None
                # Try importing again after fix
                try:
                    import vapoursynth as vs
                    core = vs.core
                    status["vapoursynth"]["installed"] = True
                    status["vapoursynth"]["version"] = str(core).splitlines()[0]
                    status["vapoursynth"]["ok"] = True

                    vspipe = which(s["vspipe"], env)
                    if vspipe:
                        status["vspipe"]["installed"] = True
                        status["vspipe"]["path"] = vspipe
                        status["vspipe"]["ok"] = True

                    print("[auto-fix] ✓ VapourSynth configuration fixed successfully!")
                except Exception as retry_error:
                    status["vapoursynth"]["error"] = f"Auto-fix attempted but still failing: {str(retry_error)}"
                    print(f"[auto-fix] ✗ Auto-fix failed: {str(retry_error)}")
            else:
                status["vapoursynth"]["error"] = (
                    f"VapourSynth configuration error. Auto-fix failed: {fix_result['error']}. "
                    f"Please run 'vapoursynth config' manually in your terminal."
                )

    # Check FFmpeg
    ffmpeg = which(s["ffmpeg"], env)
    if ffmpeg:
        try:
            result = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=5, **NOWIN)
            version_line = result.stdout.split("\n")[0]
            status["ffmpeg"]["installed"] = True
            status["ffmpeg"]["version"] = version_line
            status["ffmpeg"]["path"] = ffmpeg
            status["ffmpeg"]["ok"] = True
        except Exception:
            pass

    # Check vs-mlrt
    try:
        import vsmlrt
        status["vsmlrt"]["installed"] = True
        status["vsmlrt"]["path"] = getattr(vsmlrt, "__file__", None)

        backends = []
        for backend in ["MIGX", "ORT_DML", "NCNN_VK", "ORT_CUDA", "TRT"]:
            if hasattr(vsmlrt.Backend, backend):
                backends.append(backend)
        status["vsmlrt"]["backends"] = backends
        status["vsmlrt"]["ok"] = len(backends) > 0
    except ImportError:
        pass

    return status


def install_ffmpeg_windows() -> dict:
    """Download and install FFmpeg for Windows."""
    if not IS_WIN:
        return {"success": False, "error": "This function is for Windows only"}

    try:
        print("[install] Downloading FFmpeg...")

        # Using gyan.dev builds (popular choice for Windows)
        ffmpeg_url = "https://github.com/GyanD/codexffmpeg/releases/download/7.1/ffmpeg-7.1-full_build.zip"

        temp_dir = Path(tempfile.gettempdir()) / "vs_upscale_install"
        temp_dir.mkdir(exist_ok=True)

        zip_path = temp_dir / "ffmpeg.zip"
        extract_dir = temp_dir / "ffmpeg"

        print(f"[install] Downloading from: {ffmpeg_url}")
        urllib.request.urlretrieve(ffmpeg_url, zip_path)
        print("[install] Download complete")

        print("[install] Extracting FFmpeg...")
        with zipfile.ZipFile(zip_path, 'r') as zip_ref:
            zip_ref.extractall(extract_dir)

        # Find the bin directory
        bin_dir = None
        for item in extract_dir.iterdir():
            if item.is_dir() and (item / "bin").exists():
                bin_dir = item / "bin"
                break

        if bin_dir:
            ffmpeg_exe = bin_dir / "ffmpeg.exe"
            ffprobe_exe = bin_dir / "ffprobe.exe"

            if ffmpeg_exe.exists():
                # Copy to project directory for convenience
                local_bin = BASE / "bin"
                local_bin.mkdir(exist_ok=True)
                shutil.copy2(ffmpeg_exe, local_bin / "ffmpeg.exe")
                if ffprobe_exe.exists():
                    shutil.copy2(ffprobe_exe, local_bin / "ffprobe.exe")

                # Update settings
                s = get_settings()
                s["ffmpeg"] = str(local_bin / "ffmpeg.exe")
                save_json(SETTINGS_FILE, s)

                # Cleanup
                if zip_path.exists():
                    zip_path.unlink()

                return {
                    "success": True,
                    "message": f"FFmpeg installed to {local_bin}",
                    "path": str(local_bin / "ffmpeg.exe")
                }

        return {"success": False, "error": "Could not find FFmpeg executable in archive"}

    except Exception as e:
        return {"success": False, "error": str(e)}


def _try_fix_vapoursynth_config() -> dict:
    """Attempt to automatically fix VapourSynth configuration."""
    try:
        # Method 1: Try running vapoursynth config module
        print("[auto-fix] Attempting: python -m vapoursynth config")
        result = subprocess.run(
            [sys.executable, "-m", "vapoursynth", "config"],
            capture_output=True,
            text=True,
            timeout=30,
            **NOWIN
        )

        if result.returncode == 0:
            return {"success": True, "method": "vapoursynth config"}

        # Method 2: Try reinstalling with force
        print("[auto-fix] Config failed, attempting: pip install --force-reinstall vapoursynth")
        result = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--force-reinstall", "--no-cache-dir", "vapoursynth"],
            capture_output=True,
            text=True,
            timeout=300,
            **NOWIN
        )

        if result.returncode == 0:
            return {"success": True, "method": "force reinstall"}

        return {"success": False, "error": result.stderr.strip()[-500:]}

    except Exception as e:
        return {"success": False, "error": str(e)}


def install_vapoursynth() -> dict:
    """Install VapourSynth via pip."""
    try:
        packages = ["vapoursynth", "bestsource", "lsmas", "ffms2"]
        results = []

        # First try to configure existing installation
        try:
            print("[install] Attempting to configure VapourSynth...")
            result = subprocess.run(
                [sys.executable, "-m", "vapoursynth", "config"],
                capture_output=True,
                text=True,
                timeout=30,
                **NOWIN
            )
            if result.returncode == 0:
                results.append({"package": "vapoursynth-config", "success": True, "note": "Configuration successful"})
            else:
                results.append({"package": "vapoursynth-config", "success": False, "error": result.stderr})
        except Exception as e:
            results.append({"package": "vapoursynth-config", "success": False, "error": str(e)})

        # Then install/reinstall packages
        for pkg in packages:
            try:
                print(f"[install] Installing {pkg}...")
                # Use --force-reinstall to ensure proper configuration
                result = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "--force-reinstall", "--no-cache-dir", pkg],
                    capture_output=True,
                    text=True,
                    timeout=300,
                    **NOWIN
                )
                if result.returncode == 0:
                    results.append({"package": pkg, "success": True})
                else:
                    results.append({"package": pkg, "success": False, "error": result.stderr})
            except Exception as e:
                results.append({"package": pkg, "success": False, "error": str(e)})

        all_success = all(r["success"] for r in results if r["package"] != "vapoursynth-config")
        return {
            "success": all_success,
            "message": "VapourSynth installation completed",
            "results": results,
            "note": "If you still see configuration errors, restart the application"
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


def install_vsmlrt() -> dict:
    """Install vs-mlrt and dependencies."""
    try:
        packages = ["vs-mlrt", "onnxruntime", "numpy"]
        results = []

        for pkg in packages:
            try:
                print(f"[install] Installing {pkg}...")
                result = subprocess.run(
                    [sys.executable, "-m", "pip", "install", pkg],
                    capture_output=True,
                    text=True,
                    timeout=300
                )
                if result.returncode == 0:
                    results.append({"package": pkg, "success": True})
                else:
                    results.append({"package": pkg, "success": False, "error": result.stderr})
            except Exception as e:
                results.append({"package": pkg, "success": False, "error": str(e)})

        all_success = all(r["success"] for r in results)
        return {
            "success": all_success,
            "message": "vs-mlrt installation completed",
            "results": results,
            "note": "You may want to install additional backend packages like onnxruntime-directml or onnxruntime-gpu"
        }

    except Exception as e:
        return {"success": False, "error": str(e)}


def get_migraphx_info() -> dict:
    """Get information about MIGraphX installation."""
    info = {
        "windows_support": False,
        "recommendation": "Use DirectML backend instead of MIGraphX on Windows",
        "alternatives": ["DirectML (works with any DX12 GPU)", "NCNN-Vulkan (works with Vulkan-capable GPUs)"],
    }

    if not IS_WIN:
        info["linux_instructions"] = {
            "rocm": "https://rocm.docs.amd.com/",
            "migraphx": "https://github.com/ROCmSoftwarePlatform/AMDMIGraphX",
            "env_vars": {
                "ROCM_PATH": "/opt/rocm",
                "HSA_OVERRIDE_GFX_VERSION": "10.3.0 (adjust for your GPU)"
            }
        }

    return info


# --------------------------------------------------------------------------------------
# Environment probe
# --------------------------------------------------------------------------------------
_env_cache: dict = {}


def probe_env() -> dict:
    s = get_settings()
    env = make_env(s)
    res: dict = {"vspipe": None, "ffmpeg": None, "ok": False, "errors": []}
    vspipe = which(s["vspipe"], env)
    ffmpeg = which(s["ffmpeg"], env)
    res["vspipe"], res["ffmpeg"] = vspipe, ffmpeg
    if not vspipe:
        res["errors"].append(f"vspipe not found ('{s['vspipe']}'). Set its full path in Settings.")
    if not ffmpeg:
        res["errors"].append(f"ffmpeg not found ('{s['ffmpeg']}'). Set its full path in Settings.")
    if vspipe:
        pdir = DATA / "probe"
        pdir.mkdir(exist_ok=True)
        script, out = pdir / "probe.vpy", pdir / "probe.json"
        script.write_text(vsgen.PROBE_SCRIPT, encoding="utf-8")
        out.unlink(missing_ok=True)
        try:
            p = subprocess.run([vspipe, "-i", "-a", f"out={out}", str(script), "-"], env=env,
                               capture_output=True, text=True, timeout=120, **NOWIN)
            if out.exists():
                res.update(load_json(out, {}))
                res["ok"] = True
            else:
                res["errors"].append("VapourSynth probe failed: " + (p.stderr or p.stdout).strip()[-800:])
        except Exception as e:
            res["errors"].append(f"VapourSynth probe error: {e}")
    _env_cache.clear()
    _env_cache.update(res)
    return res


# --------------------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------------------
def scan_models() -> list[dict]:
    out, seen = [], set()
    for d in get_settings()["models_dirs"]:
        root = Path(d)
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.onnx")):
            rp = str(p.resolve())
            if rp in seen:
                continue
            seen.add(rp)
            m = re.search(r"(?:^|[^\d])([1-8])x|x([1-8])(?:[^\d]|$)", p.stem, re.I)
            scale = int(m.group(1) or m.group(2)) if m else None
            out.append({"path": rp, "name": p.stem, "rel": str(p.relative_to(root)),
                        "size_mb": round(p.stat().st_size / 1048576, 1), "scale_hint": scale})
    return out


# --------------------------------------------------------------------------------------
# Jobs
# --------------------------------------------------------------------------------------
class Job:
    def __init__(self, kind: str, cfg: dict, input_path: str, **extra):
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind  # encode | bench | preview
        self.cfg = cfg
        self.input = input_path
        self.extra = extra
        self.status = "queued"  # queued running done failed cancelled
        self.created = time.time()
        self.started = None
        self.finished = None
        self.progress = {"frame": 0, "total": 0, "fps": 0.0}
        self.log = collections.deque(maxlen=1500)
        self.output = None
        self.result: dict = {}
        self.error = None
        self.cancel = threading.Event()
        self.procs: list[subprocess.Popen] = []

    def logline(self, s: str) -> None:
        self.log.append(s.rstrip())

    def summary(self) -> dict:
        eta = None
        p = self.progress
        if self.status == "running" and p["fps"] > 0 and p["total"] > p["frame"]:
            eta = (p["total"] - p["frame"]) / p["fps"]
        m = self.cfg.get("model", {})
        return {
            "id": self.id, "kind": self.kind, "status": self.status, "input": self.input,
            "name": Path(self.input).name, "output": self.output, "progress": p, "eta": eta,
            "error": self.error, "result": self.result, "created": self.created,
            "started": self.started, "finished": self.finished,
            "model": Path(m.get("path", "")).stem, "backend": m.get("backend"),
        }


JOBS: dict[str, Job] = {}
QUEUE: collections.deque[str] = collections.deque()
QCOND = threading.Condition()

PROGRESS_RE = re.compile(r"Frame:\s*(\d+)/(\d+)(?:\s+([\d.]+)\s*fps)?")
DONE_RE = re.compile(r"Output\s+(\d+)\s+frames\s+in\s+([\d.]+)\s+seconds\s+(([\d.]+)\s*fps)")


def pump_stderr(job: Job, proc: subprocess.Popen, tag: str) -> threading.Thread:
    """Read stderr, splitting on both \r and \n (vspipe progress uses \r)."""
    def run():
        buf = b""
        while True:
            chunk = proc.stderr.read(256)
            if not chunk:
                break
            buf += chunk
            parts = re.split(rb"[\r\n]", buf)
            buf = parts.pop()
            for raw in parts:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                m = PROGRESS_RE.search(line)
                if m:
                    job.progress["frame"] = int(m.group(1))
                    job.progress["total"] = int(m.group(2))
                    if m.group(3):
                        job.progress["fps"] = float(m.group(3))
                    continue
                d = DONE_RE.search(line)
                if d:
                    job.result["frames"] = int(d.group(1))
                    job.result["seconds"] = float(d.group(2))
                    job.result["fps"] = float(d.group(3))
                job.logline(f"[{tag}] {line}")
        if buf.strip():
            job.logline(f"[{tag}] {buf.decode('utf-8', 'replace').strip()}")

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def kill_job_procs(job: Job) -> None:
    for p in job.procs:
        if p.poll() is None:
            try:
                if IS_WIN:
                    subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, **NOWIN)
                else:
                    p.kill()
            except Exception:
                pass


def wait_for_report(job: Job, vs_proc: subprocess.Popen, report: Path) -> dict | None:
    """The script writes `report` as soon as it has been evaluated (after any MIGX compile)."""
    while True:
        if job.cancel.is_set():
            return None
        if report.exists() and report.stat().st_size > 0:
            time.sleep(0.05)
            try:
                return json.loads(report.read_text(encoding="utf-8"))
            except Exception:
                continue
        if vs_proc.poll() is not None:
            return None
        time.sleep(0.2)


def out_path_for(job: Job, container: str) -> Path:
    s = get_settings()
    src = Path(job.input)
    folder = Path(s["output_dir"]) if s["output_dir"].strip() else src.parent
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"{src.stem}{s['output_suffix']}.{container}"
    if out.resolve() == src.resolve():
        out = folder / f"{src.stem} [upscaled].{container}"
    return out


def run_job(job: Job) -> None:
    s = get_settings()
    env = make_env(s)
    vspipe, ffmpeg = which(s["vspipe"], env), which(s["ffmpeg"], env)
    if not vspipe or not ffmpeg:
        raise RuntimeError("vspipe/ffmpeg not found - check Settings.")

    jobdir = JOBS_DIR / job.id
    jobdir.mkdir(parents=True, exist_ok=True)
    started = time.time()

    def spawn_vspipe(mode: str, tag: str, extra_args: list[str], outfile: str, frame: int = 0):
        script = jobdir / f"{tag}.vpy"
        report = jobdir / f"{tag}.json"
        report.unlink(missing_ok=True)
        script.write_text(vsgen.build_script(job.cfg, job.input, mode=mode, frame=frame), encoding="utf-8")
        cmd = [vspipe, "-p", "-a", f"report={report}", *extra_args, str(script), outfile]
        job.logline("$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE if outfile == "-" else subprocess.DEVNULL,
                             stderr=subprocess.PIPE, env=env, cwd=str(jobdir), **NOWIN)
        job.procs.append(p)
        return p, report, pump_stderr(job, p, "vspipe")

    # ---------------- benchmark ----------------
    if job.kind == "bench":
        n = int(job.extra.get("frames", 120))
        p, report, t = spawn_vspipe("encode", "bench", ["-e", str(max(n - 1, 0))], ".")
        info = wait_for_report(job, p, report)
        if info:
            job.result["init_seconds"] = round(time.time() - started, 1)
            job.result["out_size"] = f"{info['width']}x{info['height']}"
            job.progress["total"] = min(n, info["frames"])
        p.wait()
        t.join(2)
        if job.cancel.is_set():
            return
        if p.returncode != 0:
            raise RuntimeError("vspipe failed (see log)")
        return

    # ---------------- preview ----------------
    if job.kind == "preview":
        frame = int(job.extra.get("frame", 0))
        for tag, mode in (("src", "preview_src"), ("out", "preview_out")):
            png = jobdir / f"{tag}.png"
            png.unlink(missing_ok=True)
            p, report, t = spawn_vspipe(mode, tag, ["-s", "0", "-e", "0", "-c", "y4m"], "-")
            info = wait_for_report(job, p, report)
            if not info:
                p.wait()
                t.join(2)
                if job.cancel.is_set():
                    return
                raise RuntimeError(f"vspipe failed while rendering the {tag} preview (see log)")
            fcmd = vsgen.build_preview_ffmpeg(ffmpeg, str(png), info["matrix"])
            f = subprocess.Popen(fcmd, stdin=p.stdout, stderr=subprocess.PIPE, env=env, **NOWIN)
            job.procs.append(f)
            p.stdout.close()
            ft = pump_stderr(job, f, "ffmpeg")
            f.wait()
            p.wait()
            t.join(2)
            ft.join(2)
            if job.cancel.is_set():
                return
            if not png.exists():
                raise RuntimeError(f"preview {tag} failed (see log)")
            job.result[f"{tag}_size"] = f"{info['width']}x{info['height']}"
            job.result[f"{tag}_img"] = f"/api/jobs/{job.id}/file/{tag}.png"
        job.result["init_seconds"] = round(time.time() - started, 1)
        return

    # ---------------- encode ----------------
    enc = vsgen._merge_cfg(job.cfg)["encode"]
    out = out_path_for(job, enc.get("container", "mkv"))
    partial = out.with_name(out.stem + ".partial" + out.suffix)
    job.output = str(out)

    p, report, t = spawn_vspipe("encode", "encode", ["-c", "y4m"], "-")
    info = wait_for_report(job, p, report)
    if not info:
        p.wait()
        t.join(2)
        if job.cancel.is_set():
            return
        raise RuntimeError("vspipe failed before producing video (see log)")

    job.result["init_seconds"] = round(time.time() - started, 1)
    job.result["out_size"] = f"{info['width']}x{info['height']}"
    job.progress["total"] = info["frames"]

    fcmd = vsgen.build_ffmpeg(job.cfg, ffmpeg, job.input, str(partial), info["matrix"])
    job.logline("$ " + " ".join(f'"{c}"' if " " in c else c for c in fcmd))
    f = subprocess.Popen(fcmd, stdin=p.stdout, stderr=subprocess.PIPE, env=env, **NOWIN)
    job.procs.append(f)
    p.stdout.close()
    ft = pump_stderr(job, f, "ffmpeg")
    f.wait()
    if f.returncode != 0 and p.poll() is None:
        kill_job_procs(job)
        p.wait()
        t.join(2)
        ft.join(2)
        if job.cancel.is_set():
            partial.unlink(missing_ok=True)
            return
    if p.returncode != 0 or f.returncode != 0 or not partial.exists():
        partial.unlink(missing_ok=True)
        raise RuntimeError(f"encode failed (vspipe exit {p.returncode}, ffmpeg exit {f.returncode}) - see log")

    partial.replace(out)
    job.result["seconds"] = round(time.time() - started, 1)
    job.progress["frame"] = job.progress["total"]


def worker() -> None:
    while True:
        with QCOND:
            while not QUEUE:
                QCOND.wait()
            jid = QUEUE.popleft()
            job = JOBS.get(jid)
            if not job or job.cancel.is_set():
                if job:
                    job.status = "cancelled"
                continue
            job.status, job.started = "running", time.time()
            try:
                run_job(job)
                job.status = "cancelled" if job.cancel.is_set() else "done"
            except Exception as e:  # noqa: BLE001
                job.status = "cancelled" if job.cancel.is_set() else "failed"
                job.error = None if job.cancel.is_set() else str(e)
                job.logline(f"[error] {e}")
            finally:
                kill_job_procs(job)
                job.finished = time.time()


threading.Thread(target=worker, daemon=True).start()


def enqueue(job: Job, front: bool = False) -> None:
    JOBS[job.id] = job
    with QCOND:
        (QUEUE.appendleft if front else QUEUE.append)(job.id)
        QCOND.notify()


# --------------------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------------------
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.get("/api/state")
def api_state():
    if not _env_cache:
        probe_env()
    return jsonify({
        "settings": get_settings(), "env": _env_cache, "models": scan_models(),
        "filters": vsgen.FILTERS, "backends": vsgen.BACKENDS, "codecs": vsgen.CODECS,
        "sources": vsgen.SOURCES, "matrices": vsgen.MATRICES, "default_config": vsgen.DEFAULT_CONFIG,
        "presets": load_json(PRESETS_FILE, {}), "platform": "windows" if IS_WIN else sys.platform,
    })


@app.post("/api/settings")
def api_settings():
    data = request.get_json(force=True)
    s = get_settings()
    for k in DEFAULT_SETTINGS:
        if k in data:
            s[k] = data[k]
    s["models_dirs"] = [d.strip() for d in (s["models_dirs"] if isinstance(s["models_dirs"], list)
                                            else str(s["models_dirs"]).splitlines()) if d.strip()]
    save_json(SETTINGS_FILE, s)
    env = probe_env()
    return jsonify({"settings": s, "env": env, "models": scan_models()})


@app.post("/api/probe")
def api_probe():
    return jsonify(probe_env())


@app.get("/api/models")
def api_models():
    return jsonify(scan_models())


@app.post("/api/models/upload")
def api_model_upload():
    f = request.files.get("file")
    if not f or not f.filename.lower().endswith(".onnx"):
        return jsonify({"error": "Pick an .onnx file"}), 400
    dest_dir = Path(get_settings()["models_dirs"][0])
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = re.sub(r"[^\w.\- ()[\]]", "_", Path(f.filename).name)
    f.save(str(dest_dir / name))
    return jsonify({"models": scan_models(), "saved": str(dest_dir / name)})


@app.get("/api/fs")
def api_fs():
    """Tiny server-side file browser so you can pick files by path."""
    p = request.args.get("path", "").strip()
    if not p:
        if IS_WIN:
            drives = [f"{c}:\\" for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" if Path(f"{c}:\\").exists()]
            return jsonify({"path": "", "parent": None, "entries": [{"name": d, "path": d, "dir": True} for d in drives]})
        p = str(Path.home())
    path = Path(p)
    if path.is_file():
        path = path.parent
    if not path.is_dir():
        return jsonify({"error": "not a directory"}), 400
    exts = {".mkv", ".mp4", ".avi", ".mov", ".webm", ".m2ts", ".ts", ".wmv", ".flv", ".mpg", ".mpeg", ".m4v", ".ogm", ".vob"}
    entries = []
    try:
        for e in sorted(path.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower())):
            try:
                if e.name.startswith("."):
                    continue
                if e.is_dir():
                    entries.append({"name": e.name, "path": str(e), "dir": True})
                elif e.suffix.lower() in exts:
                    entries.append({"name": e.name, "path": str(e), "dir": False,
                                    "size_mb": round(e.stat().st_size / 1048576, 1)})
            except PermissionError:
                pass
    except PermissionError:
        return jsonify({"error": "permission denied"}), 403
    return jsonify({"path": str(path), "parent": str(path.parent) if path.parent != path else None, "entries": entries})


@app.get("/api/jobs")
def api_jobs():
    return jsonify([j.summary() for j in JOBS.values()])


@app.get("/api/jobs/<jid>")
def api_job(jid: str):
    job = JOBS.get(jid)
    if not job:
        abort(404)
    return jsonify(job.summary())


@app.get("/api/jobs/<jid>/log")
def api_job_log(jid: str):
    job = JOBS.get(jid)
    if not job:
        abort(404)
    return jsonify(list(job.log))


@app.get("/api/jobs/<jid>/file/<fname>")
def api_job_file(jid: str, fname: str):
    job = JOBS.get(jid)
    if not job:
        abort(404)
    fpath = JOBS_DIR / jid / fname
    if not fpath.exists():
        abort(404)
    return send_from_directory(str(JOBS_DIR / jid), fname)


@app.post("/api/jobs")
def api_jobs_create():
    data = request.get_json(force=True)
    kind = data.get("kind", "encode")
    cfg = data.get("cfg", {})
    input_path = data.get("input")
    if not input_path or not Path(input_path).is_file():
        return jsonify({"error": "invalid input path"}), 400
    job = Job(kind, cfg, input_path, **data.get("extra", {}))
    enqueue(job)
    return jsonify(job.summary()), 201


@app.post("/api/jobs/<jid>/cancel")
def api_job_cancel(jid: str):
    job = JOBS.get(jid)
    if not job:
        abort(404)
    job.cancel.set()
    return jsonify(job.summary())


# --------------------------------------------------------------------------------------
# Dependency Management API
# --------------------------------------------------------------------------------------
@app.get("/api/dependencies")
def api_dependencies():
    """Get status of all dependencies."""
    return jsonify(check_dependency_status())


@app.post("/api/install/ffmpeg")
def api_install_ffmpeg():
    """Install FFmpeg (Windows only)."""
    if not IS_WIN:
        return jsonify({"success": False, "error": "Automatic FFmpeg installation is only available on Windows"}), 400

    result = install_ffmpeg_windows()
    if result["success"]:
        # Re-probe environment
        probe_env()
    return jsonify(result)


@app.post("/api/install/vapoursynth")
def api_install_vapoursynth():
    """Install VapourSynth via pip."""
    result = install_vapoursynth()
    if result["success"]:
        # Re-probe environment
        probe_env()
    return jsonify(result)


@app.post("/api/install/vsmlrt")
def api_install_vsmlrt():
    """Install vs-mlrt via pip."""
    result = install_vsmlrt()
    if result["success"]:
        # Re-probe environment
        probe_env()
    return jsonify(result)


@app.get("/api/install/migraphx-info")
def api_migraphx_info():
    """Get MIGraphX installation information."""
    return jsonify(get_migraphx_info())


if __name__ == "__main__":
    print("Starting VS Upscale WebUI...")
    print("Open http://127.0.0.1:8787 in your browser")
    app.run(host="127.0.0.1", port=8787, debug=False)
