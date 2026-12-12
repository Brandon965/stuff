"""
VS Upscale WebUI - local web front-end for VapourSynth + vs-mlrt upscaling.

Run:  python app.py        (then open http://127.0.0.1:8787)

Binds to 127.0.0.1 only: the UI can read your disk and run processes, so don't expose it.
"""
from __future__ import annotations

import collections
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import hashlib

from flask import Flask, Response, abort, jsonify, request, send_from_directory

import consolelog
import installer
import pkgsearch
import qutil
import sysmon
import vindex

import vsgen
import warm

BASE = Path(__file__).parent.resolve()
DATA = BASE / "data"
JOBS_DIR = DATA / "jobs"
SETTINGS_FILE = DATA / "settings.json"
PRESETS_FILE = DATA / "presets.json"
MODEL_META_FILE = DATA / "model_meta.json"     # tags / notes / favourite / last used per model file
for d in (DATA, JOBS_DIR, BASE / "models", DATA / "index"):
    d.mkdir(parents=True, exist_ok=True)

IS_WIN = os.name == "nt"
NOWIN = {"creationflags": 0x08000000} if IS_WIN else {"start_new_session": True}  # Windows: no console window; POSIX: own process group so cancel can kill children too

app = Flask(__name__, static_folder=str(BASE / "static"), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 4 * 1024 ** 3  # model uploads

# --------------------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------------------
DEFAULT_SETTINGS = {
    "vspipe": "vspipe",
    "ffmpeg": "ffmpeg",
    "models_dirs": [str(BASE / "models")],
    "output_dir": "",              # empty = next to the source file
    "output_suffix": "",
    "extra_path": "",              # one directory per line, prepended to PATH (e.g. HIP/MIGraphX bin)
    "extra_env": "",               # KEY=VALUE per line (e.g. ROCM_PATH=..., HSA_OVERRIDE_GFX_VERSION=...)
    "compare_mode": "slider",      # preview comparison: "slider" (drag a divider) or "click" (click to switch A/B)
    "accent_color": "#0d66d0",     # signature accent colour (#rrggbb) used by the UI theme
    "warm_minutes": 10,            # keep the source + model loaded this long after a preview (0 = off: every preview starts fresh)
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
    if s.get("output_suffix") == " [upscaled]":     # the old default: names are now <name>_<model>
        s["output_suffix"] = ""
    saved = load_json(SETTINGS_FILE, {})
    if "warm_minutes" not in saved:
        s["warm_minutes"] = DEFAULT_SETTINGS["warm_minutes"]    # warm previews are on unless the user turned them off
    elif not isinstance(s.get("warm_minutes"), (int, float)) or s["warm_minutes"] < 0:
        s["warm_minutes"] = DEFAULT_SETTINGS["warm_minutes"]
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(s.get("accent_color") or "")):
        s["accent_color"] = DEFAULT_SETTINGS["accent_color"]
    return s


def make_env(settings: dict | None = None) -> dict:
    s = settings or get_settings()
    installer.ensure_vsmlrt_compat()               # keeps an installed vsmlrt.py compatible with the installed plugins
    env = os.environ.copy()
    extra = [p.strip() for p in s.get("extra_path", "").splitlines() if p.strip()]
    extra += installer.managed_path_entries()      # tools/ installed by the Setup panel (after the user's own entries)
    if extra:
        env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
    py = installer.managed_pythonpath()
    if py:
        env["VSU_PYPATH"] = os.pathsep.join(py)    # read by the generated scripts (embedded Python ignores PYTHONPATH)
    pd = installer.managed_plugin_dir()
    if pd:
        env["VSU_PLUGDIR"] = pd                    # scripts load the DLLs in here explicitly (autoload fallback)
    for line in s.get("extra_env", "").splitlines():
        line = line.strip()
        if line and "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    env["PYTHONUNBUFFERED"] = "1"
    env["VSU_INDEX_DIR"] = str(DATA / "index")      # source indexes live here: found again by every preview and render
    return env


def which(exe: str, env: dict) -> str | None:
    if os.path.isabs(exe) or os.sep in exe:
        return exe if Path(exe).exists() else None
    return shutil.which(exe, path=env.get("PATH"))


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
        res["errors"].append(f"vspipe not found ('{s['vspipe']}'). Use Settings > Components to download it, or set its full path.")
    if not ffmpeg:
        res["errors"].append(f"ffmpeg not found ('{s['ffmpeg']}'). Use Settings > Components to download it, or set its full path.")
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
                if not res.get("migraphx_driver"):
                    drv = installer.find_migraphx_driver()
                    if drv:
                        res["migraphx_driver"] = str(drv)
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
_OPS_CACHE: dict[tuple, list] = {}


def _ncnn_unsupported(p: Path) -> list[str]:
    st = p.stat()
    key = (str(p), st.st_size, st.st_mtime_ns)
    if key not in _OPS_CACHE:
        _OPS_CACHE[key] = sorted(vsgen.onnx_op_types(str(p)) & set(vsgen.NCNN_UNSUPPORTED_OPS))
    return _OPS_CACHE[key]


def scan_models() -> list[dict]:
    out, seen = [], set()
    meta = load_json(MODEL_META_FILE, {})
    for d in get_settings()["models_dirs"]:
        root = Path(d)
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.onnx")):
            rp = str(p.resolve())
            if rp in seen:
                continue
            seen.add(rp)
            m = re.search(r"(?:^|[^0-9])([1-8])x|x([1-8])(?:[^0-9]|$)", p.stem, re.I)
            scale = int(m.group(1) or m.group(2)) if m else None
            out.append({"path": rp, "name": p.stem, "rel": str(p.relative_to(root)),
                        "size_mb": round(p.stat().st_size / 1048576, 1), "scale_hint": scale,
                        "ncnn_unsupported": _ncnn_unsupported(p), "info": vsgen.onnx_info(rp),
                        "meta": meta.get(rp, {})})
    return out


# --------------------------------------------------------------------------------------
# Jobs
# --------------------------------------------------------------------------------------
class Job:
    def __init__(self, kind: str, cfg: dict, input_path: str, **extra):
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind                       # encode | bench | preview
        self.cfg = cfg
        self.input = input_path
        self.extra = extra
        self.status = "queued"                 # queued running done failed cancelled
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
        self.paused = False

    def logline(self, s: str) -> None:
        self.log.append(s.rstrip())
        consolelog.add("upscale", f"[{self.name}] {s}" if getattr(self, "name", None) else s)

    def summary(self) -> dict:
        eta = None
        p = self.progress
        if self.status == "running" and p["fps"] > 0 and p["total"] > p["frame"]:
            eta = (p["total"] - p["frame"]) / p["fps"]
        m = vsgen.first_model(self.cfg) or {}
        return {
            "id": self.id, "kind": self.kind, "status": self.status, "input": self.input,
            "name": Path(self.input).name, "output": self.output, "progress": p, "eta": eta,
            "error": self.error, "result": self.result, "created": self.created,
            "started": self.started, "finished": self.finished,
            "model": vsgen.model_label(self.cfg) or "", "backend": m.get("backend"),
            "paused": self.paused, "qpos": (QUEUE.index(self.id) if self.id in QUEUE else None),
            "live": self.status == "running" and (JOBS_DIR / self.id / "live.jpg").is_file(),
        }


JOBS: dict[str, Job] = {}
QUEUE: collections.deque[str] = collections.deque()
QCOND = threading.Condition()
QSTATE = {"paused": False}      # True: queued encode jobs wait (previews and benchmarks still run)

PROGRESS_RE = re.compile(r"Frame:\s*(\d+)/(\d+)(?:\s*\(([\d.]+)\s*fps\))?")
DONE_RE = re.compile(r"Output\s+(\d+)\s+frames\s+in\s+([\d.]+)\s+seconds\s+\(([\d.]+)\s+fps\)")


def pump_stderr(job: Job, proc: subprocess.Popen, tag: str) -> threading.Thread:
    """Read stderr, splitting on both \\r and \\n (vspipe progress uses \\r)."""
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
                    try:
                        os.killpg(p.pid, signal.SIGKILL)   # whole process group (vspipe + anything it spawned)
                    except Exception:
                        p.kill()
            except Exception:
                pass


def set_paused(job: Job, paused: bool) -> bool:
    """Suspend / resume the job's processes (vspipe + ffmpeg). Windows: NtSuspendProcess, elsewhere SIGSTOP/SIGCONT."""
    ok = False
    for p in job.procs:
        if p.poll() is not None:
            continue
        try:
            if IS_WIN:
                import ctypes
                fn = ctypes.windll.ntdll.NtSuspendProcess if paused else ctypes.windll.ntdll.NtResumeProcess
                fn(ctypes.c_void_p(int(p._handle)))
            else:
                os.killpg(p.pid, signal.SIGSTOP if paused else signal.SIGCONT)
            ok = True
        except Exception as e:  # noqa: BLE001
            job.logline(f"[pause] {e}")
    job.paused = paused and ok
    job.logline("[pause] paused - processes suspended" if job.paused else "[pause] resumed")
    return ok


def wait_for_report(job: Job, vs_proc: subprocess.Popen, report: Path) -> dict | None:
    """The script writes `report` as soon as it has been evaluated (after any MIGX compile)."""
    while True:
        if job.cancel.is_set():
            kill_job_procs(job)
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


def _safe_name(x: str) -> str:
    """Strip characters that are illegal in Windows/Linux file names."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", x).strip().rstrip(".")


def out_path_for(job: Job, container: str) -> Path:
    """<source name><suffix>_<model name>.<container>. The model name is always appended as _ModelName; put {model}
    in the suffix to place it yourself. A run without a model (filters only) gets _filtered instead."""
    s = get_settings()
    src = Path(job.input)
    folder = Path(s["output_dir"]) if s["output_dir"].strip() else src.parent
    folder.mkdir(parents=True, exist_ok=True)

    model = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", vsgen.model_label(job.cfg) or "").strip(" .")[:80]
    suffix = s["output_suffix"]
    if "{model}" in suffix:
        suffix = suffix.replace("{model}", model or "filtered")
    else:
        suffix = f"{suffix}_{model or 'filtered'}"
    out = folder / f"{src.stem}{suffix}.{container}"
    if out.resolve() == src.resolve():                # never overwrite the source
        out = folder / f"{src.stem}_{model or 'filtered'}.{container}"
    return out


def exit_hint(rc: int | None) -> str:
    """Readable vspipe/ffmpeg exit status. A crash inside a GPU runtime prints nothing, so say what the code means."""
    if rc is None or rc == 0:
        return ""
    u = rc & 0xFFFFFFFF
    known = {
        0xC0000005: "access violation (the process crashed inside a plugin or GPU driver)",
        0xC0000409: "fast-fail / stack buffer overrun (a crash inside a plugin or runtime)",
        0xC000001D: "illegal instruction (a plugin needs a CPU feature, e.g. AVX2/AVX-512, this CPU lacks)",
        0xC0000017: "out of memory",
        0xC00000FD: "stack overflow",
        0xC0000135: "a required DLL was not found",
        0xC0000142: "a DLL failed to initialise",
        0x887A0005: "DirectX: GPU device removed (driver reset)",
        0x887A0006: "DirectX: GPU hung and was reset (TDR) - the model/tile is too heavy for one dispatch",
        0x887A0007: "DirectX: GPU device reset",
        0x8007000E: "out of memory (E_OUTOFMEMORY)",
    }
    return f"exit code 0x{u:08X}" + (f" = {known[u]}" if u in known else "")


def _run_png_writer(job, spawn_vspipe, wait_for_report, mode: str, tag: str, png: Path):
    """Run the script for a still image: vspipe renders its one frame and vsfpng (core.fpng.Write, called by the script)
    writes it to `png` as an RGB PNG. No y4m pipe and no ffmpeg are involved. Returns the script's clip report."""
    png.unlink(missing_ok=True)
    p, report, t = spawn_vspipe(mode, tag, ["-a", f"png_out={png}"], ".")
    info = wait_for_report(job, p, report)
    p.wait()
    t.join(2)
    if job.cancel.is_set():
        return None
    if not info or p.returncode != 0 or not png.exists() or png.stat().st_size == 0:
        h = exit_hint(p.returncode)
        if h:
            job.logline("[vspipe] " + h)
        raise RuntimeError(f"vspipe failed while writing the {tag} image" + (f" ({h})" if h else "") + " - see log")
    return info


def run_image_preview(job, spawn_vspipe, wait_for_report, started) -> None:
    """Preview of a still image: the source side and the result side, both as lossless PNGs written by vsfpng."""
    for tag, mode in (("src", "preview_src"), ("out", "preview_out")):
        png = JOBS_DIR / job.id / f"{tag}.png"
        info = _run_png_writer(job, spawn_vspipe, wait_for_report, mode, tag, png)
        if info is None:
            return
        job.result[f"{tag}_size"] = f"{info['width']}x{info['height']}"
        job.result[f"{tag}_img"] = f"/api/jobs/{job.id}/file/{tag}.png"
        job.result["init_seconds"] = round(time.time() - started, 1)


def run_image_encode(job, spawn_vspipe, wait_for_report, started) -> None:
    """Upscale a still image and write <name>_<model>.png next to it (or in the output folder)."""
    out = out_path_for(job, "png")
    partial = out.with_name(out.stem + ".partial.png")
    job.output = str(out)
    info = _run_png_writer(job, spawn_vspipe, wait_for_report, "encode", "encode", partial)
    if info is None:
        partial.unlink(missing_ok=True)
        return
    job.result["out_size"] = f"{info['width']}x{info['height']}"
    job.progress["total"] = job.progress["frame"] = 1
    partial.replace(out)
    job.result["seconds"] = round(time.time() - started, 1)


def run_range_preview(job, spawn_vspipe, wait_for_report, env, ffmpeg, jobdir, started, frame, count):
    """Preview of `count` consecutive frames: the source side and the result side each become a short MP4 (played and
    compared in the browser) plus a PNG of the first frame (so the still-image compare modes keep working)."""
    for tag, mode in (("src", "preview_src"), ("out", "preview_out")):
        mp4, png = jobdir / f"{tag}.mp4", jobdir / f"{tag}.png"
        mp4.unlink(missing_ok=True)
        png.unlink(missing_ok=True)
        live = jobdir / "live.jpg"
        live.unlink(missing_ok=True)
        job.result["live_tag"] = tag
        p, report, t = spawn_vspipe(mode, tag, ["-c", "y4m"], "-", frame=frame, count=count)
        info = wait_for_report(job, p, report)
        if not info:
            p.wait()
            t.join(2)
            if job.cancel.is_set():
                return
            h = exit_hint(p.returncode)
            if h:
                job.logline("[vspipe] " + h)
            raise RuntimeError(f"vspipe failed while rendering the {tag} range" + (f" ({h})" if h else "") + " - see log")
        job.progress["total"] = int(info["frames"]) * 2
        if tag == "out":
            job.progress["frame"] = int(info["frames"])
        fcmd = vsgen.build_preview_video_ffmpeg(ffmpeg, str(mp4), info["matrix"],
                                                vsgen.preview_size(info["width"], info["height"]),
                                                live=str(live) if job.extra.get("live", True) else None)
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
        if not mp4.exists() or mp4.stat().st_size == 0:
            h = exit_hint(p.returncode) or exit_hint(f.returncode)
            raise RuntimeError(f"preview {tag} range failed" + (f" ({h})" if h else "") + " - see log")
        live.unlink(missing_ok=True)
        subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(mp4), "-frames:v", "1", str(png)],
                       env=env, timeout=120, **NOWIN)
        job.result[f"{tag}_size"] = f"{info['width']}x{info['height']}"
        job.result[f"{tag}_img"] = f"/api/jobs/{job.id}/file/{tag}.png"
        job.result[f"{tag}_video"] = f"/api/jobs/{job.id}/file/{tag}.mp4"
        job.result["frames"] = int(info["frames"])
        job.result["fps"] = info["fps_num"] / max(info["fps_den"], 1)
        job.result["init_seconds"] = round(time.time() - started, 1)


def run_stage_bench(job, spawn_vspipe, wait_for_report, env, ffmpeg, jobdir, started) -> None:
    """Speed check: time decode, pre filters, each model, convert + post filters and the encoder one after another.
    Every stage includes the ones before it, so a stage's own cost is the difference to its neighbour."""
    n = max(10, int(job.extra.get("frames", 120)))
    stages = vsgen.bench_stages(job.cfg)
    results: list[dict] = []
    job.result["stages"] = results
    job.result["total_stages"] = len(stages) + 1
    for sid, label in stages:
        if job.cancel.is_set():
            return
        job.result["stage_now"] = label
        job.result.pop("fps", None)
        job.progress.update(frame=0, total=n, fps=0.0)
        p, report, t = spawn_vspipe("encode", "bench_" + sid, ["-e", str(n - 1)], ".", stage=sid)
        info = wait_for_report(job, p, report)
        p.wait()
        t.join(2)
        if job.cancel.is_set():
            return
        if p.returncode != 0 or not info:
            h = exit_hint(p.returncode)
            raise RuntimeError(f"stage '{label}' failed" + (f" ({h})" if h else "") + " - see log")
        results.append({"id": sid, "label": label, "fps": job.result.get("fps"), "out": f"{info['width']}x{info['height']}"})
        job.result["out_size"] = f"{info['width']}x{info['height']}"
        job.result["src_size"] = f"{info['src_width']}x{info['src_height']}"
    # encoder: the whole pipeline into the real ffmpeg command (audio / subtitles left out), result thrown away
    job.result["stage_now"] = "Encode"
    job.result.pop("fps", None)
    cfg = json.loads(json.dumps(job.cfg))
    cfg.setdefault("encode", {}).update({"audio": "none", "subs": "none", "extra": cfg.get("encode", {}).get("extra", "")})
    p, report, t = spawn_vspipe("encode", "bench_encode", ["-c", "y4m", "-e", str(n - 1)], "-")
    info = wait_for_report(job, p, report)
    if not info:
        p.wait()
        t.join(2)
        if job.cancel.is_set():
            return
        raise RuntimeError("encode stage failed before producing video - see log")
    tmp = jobdir / ("bench_encode." + vsgen.effective_container(cfg))
    fcmd = vsgen.build_ffmpeg(cfg, ffmpeg, job.input, str(tmp), info["matrix"])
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
    tmp.unlink(missing_ok=True)
    if job.cancel.is_set():
        return
    if p.returncode != 0 or f.returncode != 0:
        raise RuntimeError("encode stage failed - see log")
    results.append({"id": "encode", "label": "Encode (incl. everything before it)", "fps": job.result.get("fps"), "out": f"{info['width']}x{info['height']}"})
    job.result["stage_now"] = ""
    job.result["fps"] = results[-1]["fps"]
    job.result["init_seconds"] = round(time.time() - started, 1)


WARM = warm.Warm(BASE, DATA / "warm", log=lambda s: consolelog.add("upscale", s))


def run_warm_preview(job, s, env, vspipe, ffmpeg, jobdir, started, frame, count, src_only) -> bool:
    """Preview through the warm worker: the source and model stay loaded between previews (see warmd.py). Does the same
    jobs as the normal path (source side, result side; one frame -> PNG, a range -> MP4 + first-frame PNG)."""
    is_range = count > 1 and not src_only
    passes = [("src", "preview_src")] if src_only else [("src", "preview_src"), ("out", "preview_out")]
    idle = max(0.0, float(s.get("warm_minutes") or 0)) * 60
    for tag, mode in passes:
        script, report = jobdir / f"{tag}.vpy", jobdir / f"{tag}.json"
        out = jobdir / (f"{tag}.mp4" if is_range else f"{tag}.png")
        png = jobdir / f"{tag}.png"
        live = jobdir / "live.jpg"
        for f in (report, out, png, live):
            f.unlink(missing_ok=True)
        script.write_text(vsgen.build_script(job.cfg, job.input, mode=mode, frame=frame, count=count if is_range else 1), encoding="utf-8")
        job.result["live_tag"] = tag
        base = count if (is_range and tag == "out") else 0

        def prog(done, total, fps, base=base):
            job.progress.update(frame=base + done, total=count * 2 if is_range else total, fps=fps)

        res = WARM.request(job, {"script": str(script), "report": str(report), "kind": "range" if is_range else "frame",
                                 "ffmpeg": ffmpeg, "out": str(out),
                                 "live": str(live) if is_range and job.extra.get("live", True) else None},
                           vspipe, env, idle, prog)
        live.unlink(missing_ok=True)
        if res.get("cancelled") or job.cancel.is_set():
            return True
        info = res["info"]
        if not out.exists() or out.stat().st_size == 0:
            raise RuntimeError(f"preview {tag} failed - see log")
        if is_range:
            subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(out), "-frames:v", "1", str(png)],
                           env=env, timeout=120, **NOWIN)
            job.result[f"{tag}_video"] = f"/api/jobs/{job.id}/file/{tag}.mp4"
            job.result["frames"] = int(info["frames"])
            job.result["fps"] = info["fps_num"] / max(info["fps_den"], 1)
        job.result[f"{tag}_size"] = f"{info['width']}x{info['height']}"
        job.result[f"{tag}_img"] = f"/api/jobs/{job.id}/file/{tag}.png"
        ps = vsgen.preview_size(info["width"], info["height"])
        if ps and not is_range:
            job.result[f"{tag}_preview_size"] = f"{ps[0]}x{ps[1]}"
        job.result["init_seconds"] = round(time.time() - started, 1)
    return True


def run_job(job: Job) -> None:
    s = get_settings()
    env = make_env(s)
    vspipe, ffmpeg = which(s["vspipe"], env), which(s["ffmpeg"], env)
    if not vspipe or not ffmpeg:
        raise RuntimeError("vspipe/ffmpeg not found - check Settings.")
    jobdir = JOBS_DIR / job.id
    jobdir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    if job.kind != "preview":
        WARM.stop("a render or benchmark is starting: it needs the GPU memory")

    def spawn_vspipe(mode: str, tag: str, extra_args: list[str], outfile: str, frame: int = 0, stage: str | None = None,
                     count: int = 1):
        script = jobdir / f"{tag}.vpy"
        report = jobdir / f"{tag}.json"
        report.unlink(missing_ok=True)
        script.write_text(vsgen.build_script(job.cfg, job.input, mode=mode, frame=frame, stage=stage, count=count), encoding="utf-8")
        cmd = [vspipe, "-p", "-a", f"report={report}", *extra_args, str(script), outfile]
        job.logline("$ " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE if outfile == "-" else subprocess.DEVNULL,
                             stderr=subprocess.PIPE, env=env, cwd=str(jobdir), **NOWIN)
        job.procs.append(p)
        return p, report, pump_stderr(job, p, "vspipe")

    # ---------------- benchmark ----------------
    if job.kind == "bench" and job.extra.get("stages"):
        return run_stage_bench(job, spawn_vspipe, wait_for_report, env, ffmpeg, jobdir, started)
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
            h = exit_hint(p.returncode)
            if h:
                job.logline("[vspipe] " + h)
            raise RuntimeError("vspipe failed" + (f" ({h})" if h else "") + " - see log")
        return

    # ---------------- preview ----------------
    if job.kind == "preview":
        frame = int(job.extra.get("frame", 0))
        count = int(job.extra.get("count", 1) or 1)
        src_only = bool(job.extra.get("src_only"))          # timeline click: just the source frame, no model / filters
        modes = [("src", "preview_src")] if src_only else [("src", "preview_src"), ("out", "preview_out")]
        if vsgen.is_image(job.input) and not src_only:
            return run_image_preview(job, spawn_vspipe, wait_for_report, started)
        if not vsgen.is_image(job.input) and float(s.get("warm_minutes") or 0) > 0:
            try:
                if run_warm_preview(job, s, env, vspipe, ffmpeg, jobdir, started, frame, count, src_only):
                    return
            except warm.WarmUnavailable as e:
                job.logline(f"[warm] not used: {e} - starting vspipe the normal way")
        if count > 1 and not src_only:
            return run_range_preview(job, spawn_vspipe, wait_for_report, env, ffmpeg, jobdir, started, frame, count)
        for tag, mode in modes:
            png = jobdir / f"{tag}.png"
            png.unlink(missing_ok=True)
            p, report, t = spawn_vspipe(mode, tag, ["-s", "0", "-e", "0", "-c", "y4m"], "-", frame=frame)
            info = wait_for_report(job, p, report)
            if not info:
                p.wait()
                t.join(2)
                if job.cancel.is_set():
                    return
                h = exit_hint(p.returncode)
                if h:
                    job.logline("[vspipe] " + h)
                raise RuntimeError(f"vspipe failed while rendering the {tag} preview" + (f" ({h})" if h else "") + " - see log")
            fcmd = vsgen.build_preview_ffmpeg(ffmpeg, str(png), info["matrix"],
                                             vsgen.preview_size(info["width"], info["height"]))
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
                h = exit_hint(p.returncode) or exit_hint(f.returncode)
                if h:
                    job.logline("[preview] " + h)
                raise RuntimeError(f"preview {tag} failed" + (f" ({h})" if h else "") + " - see log")
            job.result[f"{tag}_size"] = f"{info['width']}x{info['height']}"
            job.result[f"{tag}_img"] = f"/api/jobs/{job.id}/file/{tag}.png"
            ps = vsgen.preview_size(info["width"], info["height"])
            if ps:                                   # capped for the browser: say so, so the UI can explain it
                job.result[f"{tag}_preview_size"] = f"{ps[0]}x{ps[1]}"
            job.result["init_seconds"] = round(time.time() - started, 1)
        return

    # ---------------- encode ----------------
    if vsgen.is_image(job.input):
        return run_image_encode(job, spawn_vspipe, wait_for_report, started)
    out = out_path_for(job, vsgen.effective_container(job.cfg))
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
    live = jobdir / "live.jpg"
    live.unlink(missing_ok=True)
    # a render does not write live.jpg: Live frames are for previews (a still or a range), which are quick to look at again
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
    live.unlink(missing_ok=True)
    if job.cancel.is_set():
        partial.unlink(missing_ok=True)
        return
    if p.returncode != 0 or f.returncode != 0 or not partial.exists():
        partial.unlink(missing_ok=True)
        h = exit_hint(p.returncode)
        if h:
            job.logline("[vspipe] " + h)
        raise RuntimeError(f"encode failed (vspipe exit {p.returncode}, ffmpeg exit {f.returncode}" + (f"; {h}" if h else "") + ") - see log")
    partial.replace(out)
    job.result["seconds"] = round(time.time() - started, 1)
    job.progress["frame"] = job.progress["total"]


def touch_models(cfg: dict) -> None:
    """Remember which models were used last (the model library sorts by it)."""
    try:
        _, steps, _, _ = vsgen.split_chain(vsgen._merge_cfg(cfg))
        meta = load_json(MODEL_META_FILE, {})
        for kind, it in steps:
            if kind == "model" and it.get("path"):
                rp = str(Path(it["path"]).resolve())
                m = meta.setdefault(rp, {})
                m["last_used"], m["uses"] = time.time(), int(m.get("uses", 0)) + 1
        save_json(MODEL_META_FILE, meta)
    except Exception:       # noqa: BLE001
        pass


def worker() -> None:
    while True:
        with QCOND:
            while True:
                jid = qutil.pick_next(list(QUEUE), {k: j.kind for k, j in JOBS.items()}, QSTATE["paused"])
                if jid:
                    QUEUE.remove(jid)
                    break
                QCOND.wait(timeout=2)
        job = JOBS.get(jid)
        if not job or job.cancel.is_set():
            if job:
                job.status = "cancelled"
            continue
        job.status, job.started = "running", time.time()
        if job.kind in ("encode", "preview"):
            touch_models(job.cfg)
        if job.kind != "index":
            VINDEX.wait(job.input)     # the source filter is already reading the file through: running two would fight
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
            if job.status == "done":
                VINDEX.remember(job.input)      # its index is in the source filter's cache now: no second read-through


threading.Thread(target=worker, daemon=True).start()


def enqueue(job: Job, front: bool = False) -> None:
    JOBS[job.id] = job
    with QCOND:
        (QUEUE.appendleft if front else QUEUE.append)(job.id)
        QCOND.notify()


# --------------------------------------------------------------------------------------
# Video indexing: BestSource builds its index by decoding the file once, which on a 4K source can take minutes. It is
# done here, in the background, the moment a file is typed / picked (and the UI polls it), so the first preview or
# encode does not sit silently on it. Every job for the same file waits for the pass to finish.
# --------------------------------------------------------------------------------------
class Indexer:
    def __init__(self):
        self.lock = threading.Condition()
        self.files: dict[str, dict] = {}     # resolved path -> state
        self.queue: collections.deque[str] = collections.deque()
        self.running: dict | None = None     # the state dict being indexed (so new requests can join it)
        self.proc: subprocess.Popen | None = None
        self.memo: dict[tuple, float] = {}    # (path, size, mtime) -> when its last pass finished
        self.memo_lock = threading.Lock()
        threading.Thread(target=self._worker, daemon=True).start()

    @staticmethod
    def _key(raw: str) -> str:
        try:
            return str(Path(raw).resolve())
        except OSError:
            return str(raw)

    def remember(self, path: str) -> None:
        """This file was indexed by a job that just ran (so its open is now instant)."""
        try:
            st = Path(path).stat()
        except OSError:
            return
        with self.memo_lock:
            self.memo[(self._key(path), st.st_size, st.st_mtime_ns)] = time.time()
            while len(self.memo) > 500:
                self.memo.pop(next(iter(self.memo)))

    def state(self, raw: str, refresh: bool = False) -> dict:
        """Alias for prime(): the UI asks for one pass per selected file."""
        return self.prime(raw, refresh)

    def _memo(self, path: str, refresh: bool) -> tuple[tuple, int, float] | None:
        """(key, size, when) for a file whose pass finished recently - nothing is read through again inside 10 min."""
        try:
            st = Path(path).stat()
            key, size = (path, st.st_size, st.st_mtime_ns), st.st_size
        except OSError:
            key, size = (path, 0, 0), 0
        with self.memo_lock:
            when = self.memo.get(key, 0)
        return (key, size, when) if (not refresh and when and time.time() - when < 600) else None

    def prime(self, raw: str, refresh: bool = False) -> dict:
        """Queue an indexing pass for `raw` and return its snapshot. One pass per file: a file that was indexed before
        is never read through again (only an explicit Retry / refresh does that, or the file changing)."""
        path = self._key(raw)
        with self.lock:
            s = vindex.find(self.files, path)
            if s and s["status"] in ("queued", "running", "done"):
                if refresh and s["status"] == "queued":
                    s["refresh"] = True       # index again once its current pass is over
                return self._snap(s)
            memo = self._memo(path, refresh)
            if memo:                                      # it was read through earlier: the index is in the cache
                self.files[path] = s = {"path": path, "name": Path(path).name, "status": "done", "percent": 100, "mb": None,
                                        "message": "index already built", "cached": True, "seconds": 0.0, "size": memo[1],
                                        "image": vsgen.is_image(path)}
                return self._snap(s)
            try:
                size = Path(path).stat().st_size
            except OSError:
                size = 0
            if self.running and self.running["path"] == path and self.running["status"] == "running":
                return self._snap(self.running)          # one pass, two callers
            self.files[path] = s = {"path": path, "name": Path(path).name, "status": "queued", "percent": None, "mb": None,
                                    "message": "waiting to index", "cached": False, "seconds": 0.0, "size": size,
                                    "image": vsgen.is_image(path), "refresh": bool(refresh), "started": None}
            self.queue.append(path)
            self.lock.notify_all()
            return self._snap(s)

    def _snap(self, s: dict) -> dict:
        out = {k: s.get(k) for k in ("path", "name", "status", "percent", "mb", "message", "cached",
                                     "seconds", "image", "size")}
        if s.get("started") and s.get("status") in ("queued", "running"):
            out["started"] = s["started"]           # so the UI can show how long the pass has been going
        if s.get("status") == "queued":
            line = [p for p in self.queue if p in self.files and self.files[p]["status"] == "queued"]
            if s["path"] in line:
                out["position"] = line.index(s["path"]) + 1
        return out

    def all(self) -> list[dict]:
        with self.lock:
            items = list(self.files.values())
        return [self._snap(s) for s in items]

    def wait(self, raw: str, timeout: float = 900.0) -> None:
        """Block a job until the pass for `raw` (if any) is over. BestSource would just block on the index itself,
        but waiting here keeps the job log honest and lets a cancelled job give up."""
        path = self._key(raw)
        deadline = time.time() + timeout
        with self.lock:
            while True:
                s = vindex.find(self.files, path, case=True)
                if not s or s.get("image") or s["status"] not in ("queued", "running"):
                    return
                left = deadline - time.time()
                if left <= 0:
                    return
                self.lock.wait(min(left, 2.0))

    def cancel(self, raw: str) -> bool:
        path = self._key(raw)
        with self.lock:
            s = vindex.find(self.files, path, case=True)
            if not s or s["status"] not in ("queued", "running"):
                return False
            s["status"], s["message"] = "cancelled", "stopped"
            try:
                self.queue.remove(path)
            except ValueError:
                pass
            proc = self.proc if (self.running and self.running["path"] == path) else None
            self.lock.notify_all()
        if proc is not None:
            self._kill(proc)
        return True

    def cancelall(self) -> None:
        with self.lock:
            paths = [s["path"] for s in self.files.values() if s["status"] in ("queued", "running")]
        for p in paths:
            self.cancel(p)

    @staticmethod
    def _kill(p: subprocess.Popen) -> None:
        try:
            if p.poll() is not None:
                return
            if IS_WIN:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, **NOWIN)
            else:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except Exception:
                    p.kill()
        except Exception:
            pass

    def _worker(self) -> None:
        while True:
            with self.lock:
                while not self.queue:
                    self.lock.wait()
                path = self.queue.popleft()
                s = self.files.get(path)
                if not s or s["status"] != "queued":
                    continue                # already cancelled / indexed elsewhere: its queue entry is gone with the popleft
                s.update(status="running", started=time.time(), message="reading the file",
                         percent=None, mb=None)
                self.running = s
            try:
                self._run(path, s)
            except Exception as e:      # noqa: BLE001  (the indexer must never die)
                with self.lock:
                    s.update(status="failed", message=str(e), seconds=round(time.time() - s["started"], 1))
                    self.running = None
                    self.lock.notify_all()

    def _run(self, path: str, s: dict) -> None:
        """Open the source once in vspipe. BestSource prints its indexing progress to stderr; nothing is written to
        stdout (vspipe gets no output file, so it renders nothing)."""
        settings = get_settings()
        env = make_env(settings)
        vspipe = which(settings["vspipe"], env)
        if not vspipe:
            raise RuntimeError("vspipe not found - check Settings")
        if s.get("image") or not Path(path).is_file():
            with self.lock:
                s.update(status="failed", message="not a video file" if not Path(path).is_file() else "a still image needs no index",
                         seconds=round(time.time() - s["started"], 1))
                self.running = None
                self.lock.notify_all()
            return
        script = DATA / "index" / f"{uuid.uuid4().hex[:8]}.vpy"
        script.parent.mkdir(parents=True, exist_ok=True)
        with self.lock:
            refresh = bool(s.get("refresh"))
        script.write_text(vsgen.build_index_script(path, "bestsource"), encoding="utf-8")
        cmd = [vspipe, "-p", str(script), "-"]
        consolelog.add("index", f"indexing {s['name']}")
        p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env, cwd=str(script.parent), **NOWIN)
        self.proc = p
        tail: list[str] = []
        try:
            buf = b""
            while True:
                chunk = p.stderr.read(256)
                if not chunk:
                    break
                buf += chunk
                lines = re.split(rb"[\r\n]", buf)
                buf = lines.pop()
                for raw in lines:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    ev = vindex.parse_progress(line)
                    if ev and ev["kind"] == "complete":
                        with self.lock:
                            s["message"], s["percent"] = "indexing complete", 100
                        continue
                    if ev:
                        with self.lock:
                            if ev["kind"] == "progress":
                                s["percent"] = ev["percent"]
                                s["message"] = f"indexing… {ev['percent']}%"
                            else:
                                s["mb"] = ev["mb"]
                                s["message"] = f"indexing… {ev['mb']} MB"
                            s.setdefault("started", time.time())
                        continue
                    tail.append(line)
                    del tail[:-40]
                    consolelog.add("index", f"[{s['name']}] {line}")
            rc = p.wait()
        finally:
            self.proc = None
            tail_txt = re.sub(r"\x1b\[[0-9;]*m", "", "\n".join(tail)).strip()
            script.unlink(missing_ok=True)
        secs = round(time.time() - s["started"], 1)
        with self.lock:
            stopped = s["status"] != "running"
            if stopped:
                s.update(seconds=secs, message="stopped", percent=None)
            elif rc == 0 and s.get("percent") in (None, 100):
                s.update(status="done", percent=100, seconds=secs, message="index ready")
            elif rc == 0:
                s.update(status="done", seconds=secs, message=f"index ready ({s['percent']}% of the file was read)")
            else:
                h = exit_hint(rc)
                s.update(status="failed", seconds=secs, message=f"indexing failed" + (f" - {h}" if h else "") + 
                         (f": {tail_txt.splitlines()[-1]}" if tail_txt else ""))
                consolelog.add("index", f"[{s['name']}] indexing failed" + (f" ({h})" if h else "") + (f" - {tail_txt}" if tail_txt else ""))
            self.running = None
            self.lock.notify_all()
        if s["status"] == "done":              # every finished pass counts: the index now lives in the source filter's
            self.remember(path)            # cache, so this file is never read through again (until it changes)
        elif s["status"] == "cancelled" and refresh:      # a refresh pass was cancelled: it can be asked for again
            with self.lock:
                s["refresh"] = False


VINDEX = Indexer()


# --------------------------------------------------------------------------------------
# API
# --------------------------------------------------------------------------------------
@app.get("/")
def index():
    """index.html with ?v=<newest file time> on its css/js links so a browser never runs a stale module after an update."""
    root = Path(app.static_folder)
    v = int(max(f.stat().st_mtime for f in [root / "index.html", *root.glob("css/*.css"), *root.glob("js/*.js")]))
    html = (root / "index.html").read_text(encoding="utf-8").replace("__V__", str(v))
    # <<ACCENT>> is replaced by a small script that applies the saved signature colour at first paint
    accent = get_settings()["accent_color"]
    html = html.replace("<<ACCENT>>", f"<script>try{{document.documentElement.style.setProperty('--accent','{accent}')}}catch(e){{}}</script>")
    return Response(html, mimetype="text/html", headers={"Cache-Control": "no-cache"})


@app.get("/api/state")
def api_state():
    if not _env_cache:
        probe_env()
    return jsonify({
        "settings": get_settings(), "env": _env_cache, "models": scan_models(),
        "filters": vsgen.FILTERS, "backends": vsgen.BACKENDS, "codecs": vsgen.CODECS,
        "sources": vsgen.SOURCES, "matrices": vsgen.MATRICES, "default_config": vsgen.DEFAULT_CONFIG,
        "presets": load_json(PRESETS_FILE, {}), "platform": "windows" if IS_WIN else sys.platform,
        "install": installer.status(_env_cache),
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
    WARM.reset("settings changed")
    env = probe_env()
    return jsonify({"settings": s, "env": env, "models": scan_models()})


@app.get("/api/meter")
@app.get("/api/sys")
def api_meter():
    """Live CPU / GPU / VRAM use for the toolbar meters. A background sampler keeps the numbers fresh; values the OS
    or driver cannot report come back as null so the UI can leave them out."""
    return jsonify(sysmon.METERS.snapshot())


# --------------------------------------------------------------------------------------
# Source timeline: video info + thumbnails for the hover preview (ffmpeg only, nothing is rendered by VapourSynth)
# --------------------------------------------------------------------------------------
THUMB_DIR = DATA / "thumbs"
_thumb_slots = threading.BoundedSemaphore(3)          # hovering fast must not start dozens of ffmpeg processes
_vinfo_cache: dict = {}


def _video_path(raw: str) -> Path | None:
    p = Path((raw or "").strip().strip('"'))
    return p if p.is_file() else None


class VInfoError(Exception):
    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.code = code


def video_info(raw: str) -> dict:
    """Duration / frame rate / size of a source, read from `ffmpeg -i` (works without ffprobe). Raises VInfoError."""
    p = _video_path(raw)
    if not p:
        raise VInfoError("File not found", 404)
    key = (str(p), p.stat().st_mtime, p.stat().st_size)
    if key in _vinfo_cache:
        return _vinfo_cache[key]
    s = get_settings()
    ffmpeg = which(s["ffmpeg"], make_env(s))
    if not ffmpeg:
        raise VInfoError("ffmpeg was not found (Settings)")
    try:
        r = subprocess.run([ffmpeg, "-hide_banner", "-i", str(p)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30, **NOWIN)
    except Exception as e:
        raise VInfoError(f"ffmpeg failed: {e}", 500)
    txt = r.stderr or ""
    if vsgen.is_image(str(p)):                       # a still image: one frame, no duration
        v = re.search(r"Stream #\d+:\d+[^\n]*?: Video:[^\n]*", txt)
        size = re.search(r"[\s,](\d{1,5})x(\d{1,5})[\s,\[]", v[0]) if v else None
        if not v:
            raise VInfoError("ffmpeg could not read this image")
        info = {"duration": 0.04, "fps": 25.0, "frames": 1, "image": True,
                "width": int(size[1]) if size else None, "height": int(size[2]) if size else None}
        _vinfo_cache[key] = info
        return info
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
    dur = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3]) if m else 0.0
    v = re.search(r"Stream #\d+:\d+[^\n]*?: Video:[^\n]*", txt)
    line = v[0] if v else ""
    fps = re.search(r"([\d.]+)\s*fps", line) or re.search(r"([\d.]+)\s*tbr", line)
    size = re.search(r"[\s,](\d{2,5})x(\d{2,5})[\s,\[]", line)
    if not v or dur <= 0:
        raise VInfoError("Could not read the video's duration (is it a video file?)")
    fpsv = float(fps[1]) if fps and float(fps[1]) > 0 else 24.0
    info = {"duration": dur, "fps": fpsv, "frames": max(1, int(round(dur * fpsv))),
            "width": int(size[1]) if size else None, "height": int(size[2]) if size else None}
    _vinfo_cache[key] = info
    return info


@app.get("/api/vinfo")
def api_vinfo():
    try:
        return jsonify(video_info(request.args.get("path", "")))
    except VInfoError as e:
        return jsonify({"error": str(e)}), e.code


# ---- video indexing: status for the input tab, and a way to ask for / stop a pass -----------------------------------
@app.get("/api/vindex")
def api_vindex():
    """Every index pass the UI knows about. The input tab polls this while a file is being read through."""
    return jsonify({"files": VINDEX.all()})


@app.post("/api/vindex")
def api_vindex_start():
    """Start indexing the current input (a file picker change). refresh=true reads the file through again."""
    d = request.get_json(silent=True) or {}
    raw = str(d.get("path") or "").strip().strip('"')
    p = _video_path(raw)
    if not p:
        return jsonify({"error": "File not found"}), 404
    if vsgen.is_image(str(p)):
        return jsonify({"file": {"path": str(p), "name": p.name, "status": "done", "percent": 100,
                                 "message": "a still image needs no index", "image": True, "cached": True,
                                 "seconds": 0.0, "size": p.stat().st_size, "mb": None}})
    return jsonify({"file": VINDEX.prime(str(p), refresh=bool(d.get("refresh")))})


@app.post("/api/vindex/cancel")
def api_vindex_cancel():
    d = request.get_json(silent=True) or {}
    return jsonify({"cancelled": VINDEX.cancel(str(d.get("path") or ""))})


@app.post("/api/vindex/clear")
def api_vindex_clear():
    """Forget finished/failed passes (keeps the list in the UI from growing forever)."""
    with VINDEX.lock:
        for k in [k for k, s in VINDEX.files.items() if s["status"] in ("done", "failed", "cancelled")]:
            VINDEX.files.pop(k, None)
    return jsonify({"ok": True})


@app.get("/api/thumb")
def api_thumb():
    """A small JPEG of one source frame (width capped at 400 px). Cached on disk."""
    p = _video_path(request.args.get("path", ""))
    if not p:
        abort(404)
    try:
        t = max(0.0, float(request.args.get("t", "0")))
        w = max(48, min(400, int(request.args.get("w", "320"))))
    except ValueError:
        abort(400)
    st = p.stat()
    name = hashlib.sha1(f"{p}|{st.st_mtime_ns}|{st.st_size}|{t:.3f}|{w}".encode()).hexdigest() + ".jpg"
    f = THUMB_DIR / name
    if not f.is_file():
        s = get_settings()
        ffmpeg = which(s["ffmpeg"], make_env(s))
        if not ffmpeg:
            abort(503)
        THUMB_DIR.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(f".{uuid.uuid4().hex[:6]}.part")
        seek = [] if vsgen.is_image(str(p)) else ["-ss", f"{t:.3f}"]
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", *seek, "-i", str(p), "-an", "-sn", "-dn",
               "-frames:v", "1", "-vf", f"scale={w}:-2:flags=bilinear", "-q:v", "5", "-f", "mjpeg", "-y", str(tmp)]
        with _thumb_slots:
            try:
                subprocess.run(cmd, capture_output=True, timeout=40, **NOWIN)
            except Exception:
                pass
        if not tmp.is_file() or tmp.stat().st_size == 0:
            tmp.unlink(missing_ok=True)
            abort(404)
        tmp.replace(f)
        files = sorted(THUMB_DIR.glob("*.jpg"), key=lambda x: x.stat().st_mtime)      # keep the cache small
        for old in files[:-1500]:
            old.unlink(missing_ok=True)
    resp = Response(f.read_bytes(), mimetype="image/jpeg")
    resp.headers["Cache-Control"] = "private, max-age=86400"
    return resp


@app.post("/api/probe")
def api_probe():
    return jsonify(probe_env())


@app.get("/api/install/status")
def api_install_status():
    d = installer.status(_env_cache)
    d["env"] = _env_cache
    return jsonify(d)


@app.post("/api/install")
def api_install():
    d = request.get_json(force=True)
    if any(j.status == "running" for j in JOBS.values()):
        return jsonify({"error": "A job is running - wait for it (or cancel it) before installing components."}), 409
    try:
        started = installer.start(d.get("components") or [], on_done=probe_env)
    except installer.InstallError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"started": started})


@app.get("/api/pkg/search")
def api_pkg_search():
    pkgsearch.CACHE_DIR = installer.TOOLS / "_cache"
    index = (request.args.get("index") or "").strip() or None
    if index and not installer._INDEX_RE.match(index):
        return jsonify({"error": "The extra index must be an http(s) URL."}), 400
    try:
        offset = max(0, int(request.args.get("offset", "0")))
    except ValueError:
        offset = 0
    return jsonify(pkgsearch.search(request.args.get("q", ""), request.args.get("all") == "1", index, offset,
                                    retry=request.args.get("retry") == "1"))


@app.post("/api/install/pip")
def api_install_pip():
    d = request.get_json(force=True)
    if any(j.status == "running" for j in JOBS.values()):
        return jsonify({"error": "A job is running - wait for it (or cancel it) before installing packages."}), 409
    try:
        started = installer.start_custom(d.get("package") or "", d.get("index") or None, on_done=probe_env)
    except installer.InstallError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({"started": [started]})


@app.post("/api/install/cancel")
def api_install_cancel():
    installer.cancel()
    return jsonify({"ok": True})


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
    name = re.sub(r"[^\w.\- ()\[\]]", "_", Path(f.filename).name)
    f.save(str(dest_dir / name))
    return jsonify({"models": scan_models(), "saved": str(dest_dir / name)})


# --------------------------------------------------------------------------------------
# .pth -> .onnx conversion (convert_pth.py, run with the portable Python that has spandrel + PyTorch)
# --------------------------------------------------------------------------------------
CONVERT_EXTS = (".pth", ".pt", ".ckpt", ".safetensors")
CONVERT = {"state": "idle", "name": "", "log": [], "result": None, "error": None}
_convert_proc: subprocess.Popen | None = None
_convert_lock = threading.Lock()


def _convert_python() -> tuple[Path | None, str | None]:
    """The Python that runs convert_pth.py. VSU_CONVERT_PYTHON overrides it (any Python with spandrel + torch)."""
    env = os.environ.get("VSU_CONVERT_PYTHON")
    if env:
        return Path(env), None
    lay = installer.find_portable()
    py = installer._portable_python(lay) if lay else None
    if not py:
        return None, "The portable VapourSynth Python was not found. Install VapourSynth in Settings first."
    if installer._wheel_version(lay, "spandrel") is None:
        return None, ("Model conversion is not installed. Open Settings > Plugins & filters and install "
                      "\"Model conversion for .pth / .pt / .safetensors (spandrel + PyTorch)\".")
    return py, None


def _convert_log(msg: str) -> None:
    CONVERT["log"].append(msg)
    consolelog.add("convert", msg)
    del CONVERT["log"][:-300]


def _run_convert(py: Path, src: Path, dst: Path, fixed: bool, opset: int, size: int, tmp: Path | None) -> None:
    global _convert_proc
    cmd = [str(py), "-u", str(BASE / "convert_pth.py"), str(src), str(dst), "--opset", str(opset), "--size", str(size)]
    if fixed:
        cmd.append("--fixed")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", env=env, cwd=str(BASE), **NOWIN)
        _convert_proc = proc
        for line in proc.stdout:
            line = line.rstrip()
            if not line:
                continue
            try:
                o = json.loads(line)
            except ValueError:
                _convert_log(line)             # library warnings and the like
                continue
            if isinstance(o, dict):
                if o.get("msg"):
                    _convert_log(o["msg"])
                if o.get("error"):
                    CONVERT["error"] = o["error"]
                if o.get("ok"):
                    CONVERT["result"] = o
        rc = proc.wait()
        if CONVERT["state"] == "cancelling":
            CONVERT["state"], CONVERT["error"] = "failed", "Cancelled."
        elif CONVERT["result"] and rc == 0 and dst.is_file():
            CONVERT["state"] = "done"
        else:
            CONVERT["state"] = "failed"
            CONVERT["error"] = CONVERT["error"] or f"The converter stopped unexpectedly (exit code {rc}). See the log."
    except Exception as e:
        CONVERT["state"], CONVERT["error"] = "failed", f"Could not start the converter: {e}"
    finally:
        _convert_proc = None
        if CONVERT["state"] != "done":
            dst.unlink(missing_ok=True)
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)


@app.post("/api/convert/start")
def api_convert_start():
    f = request.files.get("file")
    if not f or not f.filename.lower().endswith(CONVERT_EXTS):
        return jsonify({"error": "Pick a " + " / ".join(CONVERT_EXTS) + " file"}), 400
    py, why = _convert_python()
    if not py:
        return jsonify({"error": why}), 400
    with _convert_lock:
        if CONVERT["state"] in ("running", "cancelling"):
            return jsonify({"error": "A conversion is already running."}), 409
        stem = re.sub(r"[^\w.\- ()\[\]]", "_", Path(f.filename).stem) or "model"
        dest_dir = Path(get_settings()["models_dirs"][0])
        dest_dir.mkdir(parents=True, exist_ok=True)
        dst, n = dest_dir / (stem + ".onnx"), 1
        while dst.exists():
            dst, n = dest_dir / f"{stem}_{n}.onnx", n + 1
        tmp = DATA / "convert" / uuid.uuid4().hex[:8]
        tmp.mkdir(parents=True, exist_ok=True)
        src = tmp / re.sub(r"[^\w.\- ()\[\]]", "_", Path(f.filename).name)
        f.save(str(src))
        try:
            opset = max(11, min(21, int(request.form.get("opset") or 17)))
            size = max(8, min(1024, int(request.form.get("size") or 64)))
        except ValueError:
            opset, size = 17, 64
        fixed = request.form.get("fixed") in ("1", "true", "on")
        CONVERT.update(state="running", name=Path(f.filename).name, log=[], result=None, error=None)
        threading.Thread(target=_run_convert, args=(py, src, dst, fixed, opset, size, tmp), daemon=True).start()
    return jsonify({"ok": True})


@app.get("/api/convert/status")
def api_convert_status():
    out = dict(CONVERT)
    out["log"] = list(CONVERT["log"])[-60:]
    if CONVERT["state"] == "done":
        out["models"] = scan_models()
    return jsonify(out)


@app.post("/api/convert/cancel")
def api_convert_cancel():
    p = _convert_proc
    if p is not None and p.poll() is None and CONVERT["state"] == "running":
        CONVERT["state"] = "cancelling"
        class _J:  # reuse the tree-kill helper
            procs = [p]
        kill_job_procs(_J)
    return jsonify({"ok": True})


PICK_SCRIPT = r"""
import json, os, sys
try:
    import tkinter as tk
    from tkinter import filedialog
except Exception as e:
    print(json.dumps({"error": "tkinter not available: %s" % e})); sys.exit(0)
init = sys.argv[1] if len(sys.argv) > 1 else ""
try:
    root = tk.Tk()
    root.withdraw()
    try: root.attributes("-topmost", True)
    except Exception: pass
    kw = {"title": "Select the input video", "filetypes": [
        ("Video and image files", "*.mkv *.mp4 *.avi *.mov *.webm *.m2ts *.ts *.wmv *.flv *.mpg *.mpeg *.m4v *.ogm *.vob *.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff *.jp2 *.jxl *.gif"),
        ("Video files", "*.mkv *.mp4 *.avi *.mov *.webm *.m2ts *.ts *.wmv *.flv *.mpg *.mpeg *.m4v *.ogm *.vob"),
        ("Images", "*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff *.jp2 *.jxl *.gif"),
        ("All files", "*.*")]}
    if init and os.path.isdir(init): kw["initialdir"] = init
    f = filedialog.askopenfilename(**kw)
    root.destroy()
    print(json.dumps({"paths": [os.path.normpath(f)] if f else []}))
except Exception as e:
    print(json.dumps({"error": str(e)}))
"""


@app.get("/api/console")
def api_console():
    return jsonify(consolelog.since(int(request.args.get("since") or 0)))


@app.post("/api/console/clear")
def api_console_clear():
    consolelog.clear()
    return jsonify({"ok": True})


PICK_HOOK = None        # desktop.py sets this to a function(initial_dir) -> {"paths": [...]} using the window's own dialog


@app.post("/api/pick")
def api_pick():
    """Open the operating system's own file dialog (the server runs on this machine) and return the chosen paths."""
    init = (request.get_json(silent=True) or {}).get("initial", "") or ""
    if PICK_HOOK is not None:
        try:
            return jsonify(PICK_HOOK(init))
        except Exception as e:          # fall through to the tkinter dialog
            consolelog.add("app", f"native file dialog failed ({e}); using the fallback dialog")
    try:
        r = subprocess.run([sys.executable, "-c", PICK_SCRIPT, init], capture_output=True, text=True, **NOWIN)
        return jsonify(json.loads(r.stdout.strip().splitlines()[-1]))
    except Exception as e:
        return jsonify({"error": f"could not open the system file dialog: {e}"})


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
    exts = {".mkv", ".mp4", ".avi", ".mov", ".webm", ".m2ts", ".ts", ".wmv", ".flv", ".mpg", ".mpeg", ".m4v", ".ogm", ".vob",
            *vsgen.IMAGE_EXTS}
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
            except OSError:
                continue
    except PermissionError:
        return jsonify({"error": "permission denied"}), 403
    parent = str(path.parent) if path.parent != path else ("" if IS_WIN else None)
    return jsonify({"path": str(path), "parent": parent, "entries": entries})


@app.post("/api/script")
def api_script():
    d = request.get_json(force=True)
    mode = d.get("mode", "encode")
    return jsonify({"script": vsgen.build_script(d.get("config", {}), d.get("input") or "<input file>",
                                                 mode=mode, frame=int(d.get("frame", 0)))})


@app.post("/api/jobs")
def api_jobs_create():
    d = request.get_json(force=True)
    if installer.STATE.running:
        return jsonify({"error": "Component setup is running - wait for it to finish first."}), 409
    kind = d.get("kind", "encode")
    cfg = d.get("config", {})
    inputs = [i.strip().strip('"') for i in d.get("inputs", []) if i and i.strip()]
    if not inputs:
        return jsonify({"error": "Add at least one input file."}), 400
    # No model is fine: the job then runs the filter chain (pre + post) on its own and re-encodes the result.
    missing = [i for i in inputs if not Path(i).is_file()]
    if missing:
        return jsonify({"error": f"File not found: {missing[0]}"}), 400
    created = []
    targets = inputs if kind == "encode" else inputs[:1]
    for inp in targets:
        j = Job(kind, cfg, inp, frames=int(d.get("frames", 120)), frame=int(d.get("frame", 0)),
              count=1 if vsgen.is_image(inp) or d.get("src_only") else max(1, min(int(d.get("count", 1) or 1), 480)),
              stages=bool(d.get("stages")), src_only=bool(d.get("src_only")), live=bool(d.get("live", True)))
        enqueue(j, front=(kind != "encode"))
        created.append(j.id)
    return jsonify({"ids": created})


@app.get("/api/jobs")
def api_jobs():
    jobs = sorted(JOBS.values(), key=lambda j: j.created)
    return jsonify([j.summary() for j in jobs])


@app.get("/api/jobs/<jid>")
def api_job(jid):
    j = JOBS.get(jid) or abort(404)
    tail = int(request.args.get("tail", 300))
    s = j.summary()
    s["log"] = list(j.log)[-tail:]
    return jsonify(s)


def cancel_job(j: Job) -> None:
    j.cancel.set()
    if j.paused:
        set_paused(j, False)         # a stopped process cannot exit cleanly
    with QCOND:
        if j.id in QUEUE:
            QUEUE.remove(j.id)
            j.status, j.finished = "cancelled", time.time()
    kill_job_procs(j)


@app.post("/api/jobs/<jid>/cancel")
def api_cancel(jid):
    cancel_job(JOBS.get(jid) or abort(404))
    return jsonify({"ok": True})


@app.post("/api/jobs/cancel_all")
def api_cancel_all():
    """Stop every running/queued job, optionally only one kind (encode | bench | preview)."""
    kind = (request.get_json(silent=True) or {}).get("kind")
    n = 0
    for j in list(JOBS.values()):
        if j.status in ("running", "queued") and (not kind or j.kind == kind):
            cancel_job(j)
            n += 1
    return jsonify({"ok": True, "cancelled": n})


@app.post("/api/jobs/clear")
def api_clear():
    for jid in [k for k, j in JOBS.items() if j.status in ("done", "failed", "cancelled")]:
        JOBS.pop(jid, None)
    return jsonify({"ok": True})


@app.get("/api/jobs/<jid>/file/<name>")
def api_job_file(jid, name):
    if jid not in JOBS or not re.fullmatch(r"[\w.-]+", name):
        abort(404)
    dl = re.sub(r"[^\w.\-]+", "_", request.args.get("dl", ""))[:120]      # ?dl=<file name>: save it under that name
    if dl:
        return send_from_directory(JOBS_DIR / jid, name, max_age=0, as_attachment=True, download_name=dl)
    return send_from_directory(JOBS_DIR / jid, name, max_age=0)


@app.get("/api/warm")
def api_warm():
    return jsonify({**WARM.status(), "minutes": get_settings().get("warm_minutes")})


@app.post("/api/warm/stop")
def api_warm_stop():
    WARM.reset("unloaded from Settings")
    return jsonify(WARM.status())


_LIVE_LAST: dict[str, bytes] = {}


@app.get("/api/jobs/<jid>/live")
def api_job_live(jid):
    """The newest frame of a running job (a small JPEG that ffmpeg overwrites in place). ffmpeg may be half-way through
    writing it, so a file that does not end like a JPEG is replaced by the last complete one."""
    if jid not in JOBS:
        abort(404)
    try:
        data = (JOBS_DIR / jid / "live.jpg").read_bytes()
    except OSError:
        data = b""
    if len(data) > 200 and data.startswith(b"\xff\xd8") and data.rstrip(b"\x00").endswith(b"\xff\xd9"):
        _LIVE_LAST[jid] = data
    else:
        data = _LIVE_LAST.get(jid, b"")
    if not data:
        return ("", 204)
    if JOBS[jid].status not in ("running", "queued"):
        _LIVE_LAST.pop(jid, None)
    return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


def _jobs_state(sel: str = "", tail: int = 300) -> dict:
    """Everything the UI used to poll for: job summaries (including the selected job's log) and the queue."""
    out = {"jobs": [j.summary() for j in sorted(JOBS.values(), key=lambda j: j.created)], "paused": QSTATE["paused"],
           "order": list(QUEUE)}
    if sel in JOBS:
        out["log"] = {"id": sel, "lines": list(JOBS[sel].log)[-max(1, tail):]}
    return out


@app.get("/api/events")
@app.get("/api/state/jobs")
def api_events():
    """Server-Sent Events: the job list + queue pushed whenever something changes (at least once a second while a job
    runs, and the selected job's log lines). /api/state/jobs returns the same body once, as a plain JSON reply, which
    the browser uses as its fallback if the stream cannot be opened. ?sel=<job id>&tail=<n>."""
    if request.path.endswith("/api/state/jobs"):
        try:
            tail = int(request.args.get("tail") or 300)
        except ValueError:
            tail = 300
        return jsonify(_jobs_state(request.args.get("sel") or "", tail))

    # read the request here: inside the generator there is no request context any more
    sel, tail = request.args.get("sel") or "", 300
    try:
        tail = max(1, int(request.args.get("tail") or 300))
    except ValueError:
        pass

    def fmt(d: dict) -> str:
        return "event: state\ndata: " + json.dumps(d, default=str) + "\n\n"

    def stream():
        last, beat = None, 0.0
        while True:
            try:
                cur = _jobs_state(sel, tail)
                payload = json.dumps(cur, default=str, sort_keys=True)
                now = time.time()
                if payload != last or now - beat > 15:
                    last, beat = payload, now
                    yield fmt(cur)
                active = any(j["status"] in ("running", "queued") for j in cur["jobs"])
                time.sleep(0.4 if active else 1.0)
            except GeneratorExit:
                return
            except Exception:                   # noqa: BLE001  (keep the stream alive; the next tick tries again)
                time.sleep(1.0)

    return Response(stream(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ---- queue: pause + reorder ---------------------------------------------------------------------------------------
@app.get("/api/queue")
def api_queue():
    return jsonify({"paused": QSTATE["paused"], "order": list(QUEUE)})


@app.post("/api/queue/pause")
def api_queue_pause():
    QSTATE["paused"] = bool((request.get_json(silent=True) or {}).get("paused", True))
    with QCOND:
        QCOND.notify_all()
    return jsonify({"paused": QSTATE["paused"]})


@app.post("/api/queue/move")
def api_queue_move():
    d = request.get_json(force=True)
    with QCOND:
        new = qutil.reorder(list(QUEUE), {k: j.kind for k, j in JOBS.items()}, d.get("id", ""), d.get("action", ""), d.get("to"))
        QUEUE.clear()
        QUEUE.extend(new)
    return jsonify({"order": list(QUEUE)})


@app.post("/api/jobs/<jid>/pause")
def api_job_pause(jid):
    j = JOBS.get(jid) or abort(404)
    if j.status != "running":
        return jsonify({"error": "Only a running job can be paused."}), 400
    want = bool((request.get_json(silent=True) or {}).get("paused", True))
    ok = set_paused(j, want)
    return jsonify({"paused": j.paused, "ok": ok})


# ---- estimate: output size + free disk space (run time comes from the Benchmark tab, which measures it) --------
@app.post("/api/estimate")
def api_estimate():
    """Rough output size per input plus free space on the drive it will be written to."""
    import estimate
    d = request.get_json(force=True)
    cfg = vsgen._merge_cfg(d.get("config", {}))
    codec = vsgen.CODEC_BY_ID.get(cfg["encode"].get("codec"), vsgen.CODECS[0])
    out_wh = None
    m = re.match(r"^(\d+)x(\d+)$", str(d.get("out_size") or ""))
    if m:
        out_wh = (int(m[1]), int(m[2]))
    s = get_settings()
    rows, tot_b = [], 0
    for raw in [i.strip().strip('"') for i in d.get("inputs", []) if i and i.strip()]:
        try:
            vi = video_info(raw)
        except VInfoError as e:
            rows.append({"input": raw, "error": str(e)})
            continue
        w, h = out_wh or (vi["width"] or 1920, vi["height"] or 1080)
        if out_wh and vi["width"] and vi["height"] and d.get("out_for") and d["out_for"] != f"{vi['width']}x{vi['height']}":
            k = vi["width"] / int(d["out_for"].split("x")[0])         # the preview was of a different-sized input: rescale
            w, h = int(w * k), int(h * k)
        size = estimate.est_bytes(codec, cfg["encode"].get("quality"), cfg["encode"].get("preset"), w, h, vi["fps"], vi["duration"])
        rows.append({"input": raw, "frames": vi["frames"], "duration": vi["duration"], "bytes": size})
        tot_b += size
    first = next((r["input"] for r in rows if "error" not in r), None)
    folder = Path(s["output_dir"]) if s["output_dir"].strip() else (Path(first).parent if first else BASE)
    free = estimate.free_bytes(folder)
    return jsonify({"rows": rows, "bytes": tot_b, "free": free,
                    "low_space": bool(free is not None and tot_b > free * 0.95), "folder": str(folder),
                    "out_guess": out_wh is None})


# ---- model library -----------------------------------------------------------------------------------------------
@app.post("/api/models/meta")
def api_model_meta():
    d = request.get_json(force=True)
    path = str(Path(d.get("path", "")).resolve())
    meta = load_json(MODEL_META_FILE, {})
    m = meta.setdefault(path, {})
    if "tags" in d:
        m["tags"] = sorted({t.strip()[:30] for t in d["tags"] if str(t).strip()})[:12]
    if "notes" in d:
        m["notes"] = str(d["notes"])[:2000]
    if "favorite" in d:
        m["favorite"] = bool(d["favorite"])
    if "scale" in d:
        m["scale"] = int(d["scale"]) if str(d["scale"]).isdigit() else None
    save_json(MODEL_META_FILE, meta)
    return jsonify(m)


# ---- export / import / diagnostics -------------------------------------------------------------------------------
@app.get("/api/export")
def api_export():
    data = {"format": "vs-upscale-webui/1", "settings": get_settings(), "presets": load_json(PRESETS_FILE, {}),
            "model_meta": load_json(MODEL_META_FILE, {})}
    return Response(json.dumps(data, indent=1), mimetype="application/json",
                    headers={"Content-Disposition": "attachment; filename=vs-upscale-webui-settings.json"})


@app.post("/api/import")
def api_import():
    try:
        d = json.loads(request.get_data() or b"{}")
    except Exception:
        return jsonify({"error": "That is not a settings file (invalid JSON)."}), 400
    if not isinstance(d, dict) or not str(d.get("format", "")).startswith("vs-upscale-webui/"):
        return jsonify({"error": "That is not a vs-upscale-webui export."}), 400
    done = []
    if isinstance(d.get("settings"), dict):
        cur = get_settings()
        cur.update({k: v for k, v in d["settings"].items() if k in DEFAULT_SETTINGS})
        save_json(SETTINGS_FILE, cur)
        done.append("settings")
    if isinstance(d.get("presets"), dict):
        pr = load_json(PRESETS_FILE, {})
        pr.update(d["presets"])
        save_json(PRESETS_FILE, pr)
        done.append(f"{len(d['presets'])} presets")
    if isinstance(d.get("model_meta"), dict):
        mm = load_json(MODEL_META_FILE, {})
        mm.update(d["model_meta"])
        save_json(MODEL_META_FILE, mm)
        done.append("model library notes")
    _env_cache.clear()
    return jsonify({"ok": True, "imported": done})


def _run_text(cmd: list[str], timeout: int = 15) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **NOWIN)
        return (r.stdout or "") + (r.stderr or "")
    except Exception as e:  # noqa: BLE001
        return f"(could not run {cmd[0]}: {e})"


@app.get("/api/diagnostics")
def api_diagnostics():
    """A zip with everything needed to debug a problem: versions, GPU, settings, console, recent job logs + scripts."""
    import io
    import platform
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        sysinfo = [f"time: {time.strftime('%Y-%m-%d %H:%M:%S')}", f"python: {sys.version}", f"platform: {platform.platform()}",
                   f"app dir: {BASE}", ""]
        if IS_WIN:
            sysinfo.append(_run_text(["powershell", "-NoProfile", "-Command",
                                      "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,AdapterRAM | Format-List"]))
        elif shutil.which("lspci"):
            sysinfo.append(_run_text(["sh", "-c", "lspci | grep -iE 'vga|3d|display'"]))
        if shutil.which("nvidia-smi"):
            sysinfo.append(_run_text(["nvidia-smi"]))
        z.writestr("system.txt", "\n".join(sysinfo))
        if not _env_cache:
            probe_env()
        z.writestr("environment.json", json.dumps(_env_cache, indent=1, default=str))
        z.writestr("settings.json", json.dumps(get_settings(), indent=1))
        z.writestr("console.log", "\n".join(f"{time.strftime('%H:%M:%S', time.localtime(r['t']))} [{r['src']}] {r['msg']}"
                                           for r in consolelog.since(0, 6000)["lines"]))
        z.writestr("pip-list.txt", _run_text([sys.executable, "-m", "pip", "list"], 25))
        for j in sorted(JOBS.values(), key=lambda j: j.created)[-6:]:
            base = f"jobs/{j.created:.0f}_{j.kind}_{j.id}/"
            z.writestr(base + "summary.json", json.dumps({**j.summary(), "config": j.cfg}, indent=1, default=str))
            z.writestr(base + "log.txt", "\n".join(j.log))
            for f in sorted((JOBS_DIR / j.id).glob("*")):
                if f.suffix in (".vpy", ".json") and f.stat().st_size < 400_000:
                    z.write(f, base + f.name)
    buf.seek(0)
    return Response(buf.getvalue(), mimetype="application/zip",
                    headers={"Content-Disposition": "attachment; filename=vs-upscale-diagnostics.zip"})


@app.get("/api/presets")
def api_presets():
    return jsonify(load_json(PRESETS_FILE, {}))


@app.post("/api/presets/<name>")
def api_preset_save(name):
    with _lock:
        p = load_json(PRESETS_FILE, {})
        p[name] = request.get_json(force=True)
        save_json(PRESETS_FILE, p)
    return jsonify(p)


@app.delete("/api/presets/<name>")
def api_preset_delete(name):
    with _lock:
        p = load_json(PRESETS_FILE, {})
        p.pop(name, None)
        save_json(PRESETS_FILE, p)
    return jsonify(p)


@app.post("/api/custom-filters")
def api_custom_filter_save():
    """Save a Custom-code node as a reusable named filter. A name is required."""
    d = request.get_json(force=True)
    name = " ".join(str(d.get("name") or "").split())
    code = str(d.get("code") or "")
    if not name:
        return jsonify({"error": "Give the filter a name before saving it."}), 400
    if not code.strip():
        return jsonify({"error": "The filter has no code to save."}), 400
    try:
        with _lock:
            saved = vsgen.save_custom_filter(name, code)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    return jsonify({**saved, "filters": vsgen.FILTERS})


def busy_summary() -> list[str]:
    """Human-readable list of work that would be lost if the app quit now (empty = nothing running)."""
    out = []
    running = [j for j in list(JOBS.values()) if j.status == "running" and j.kind == "encode"]
    queued = [j for j in list(JOBS.values()) if j.status == "queued" and j.kind == "encode"]
    if running:
        out.append(f"{len(running)} encode job{'s' if len(running) != 1 else ''} running ({', '.join(Path(j.input).name for j in running)})")
    if queued:
        out.append(f"{len(queued)} queued job{'s' if len(queued) != 1 else ''}")
    if installer.STATE.running:
        out.append("component setup in progress")
    if CONVERT["state"] == "running":
        out.append("a .pth conversion")
    return out


def shutdown_all() -> None:
    """Cancel every job and kill the processes behind them (vspipe, ffmpeg, the installer, the converter)."""
    WARM.stop()
    VINDEX.cancelall()               # an indexing pass is a vspipe too: it must not outlive the window
    for j in list(JOBS.values()):
        if j.status in ("queued", "running"):
            j.cancel.set()
            kill_job_procs(j)
    try:
        installer.cancel()
    except Exception:
        pass
    p = _convert_proc
    if p is not None and p.poll() is None:
        class _J:
            procs = [p]
        kill_job_procs(_J)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8787"))
    print(f"VS Upscale WebUI -> http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, threaded=True, debug=False)
