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
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

import installer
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
    "output_dir": "",              # empty = next to the source file
    "output_suffix": " [upscaled]",
    "extra_path": "",              # one directory per line, prepended to PATH (e.g. HIP/MIGraphX bin)
    "extra_env": "",               # KEY=VALUE per line (e.g. ROCM_PATH=..., HSA_OVERRIDE_GFX_VERSION=...)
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
                        "ncnn_unsupported": _ncnn_unsupported(p)})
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
            p, report, t = spawn_vspipe(mode, tag, ["-s", "0", "-e", "0", "-c", "y4m"], "-", frame=frame)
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
    env = probe_env()
    return jsonify({"settings": s, "env": env, "models": scan_models()})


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
    if kind == "encode" and not cfg.get("model", {}).get("path"):
        return jsonify({"error": "Pick an upscale model first."}), 400
    missing = [i for i in inputs if not Path(i).is_file()]
    if missing:
        return jsonify({"error": f"File not found: {missing[0]}"}), 400
    created = []
    targets = inputs if kind == "encode" else inputs[:1]
    for inp in targets:
        j = Job(kind, cfg, inp, frames=int(d.get("frames", 120)), frame=int(d.get("frame", 0)))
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


@app.post("/api/jobs/<jid>/cancel")
def api_cancel(jid):
    j = JOBS.get(jid) or abort(404)
    j.cancel.set()
    with QCOND:
        if jid in QUEUE:
            QUEUE.remove(jid)
            j.status, j.finished = "cancelled", time.time()
    kill_job_procs(j)
    return jsonify({"ok": True})


@app.post("/api/jobs/clear")
def api_clear():
    for jid in [k for k, j in JOBS.items() if j.status in ("done", "failed", "cancelled")]:
        JOBS.pop(jid, None)
    return jsonify({"ok": True})


@app.get("/api/jobs/<jid>/file/<name>")
def api_job_file(jid, name):
    if jid not in JOBS or not re.fullmatch(r"[\w.-]+", name):
        abort(404)
    return send_from_directory(JOBS_DIR / jid, name, max_age=0)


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


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8787"))
    print(f"VS Upscale WebUI -> http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, threaded=True, debug=False)
