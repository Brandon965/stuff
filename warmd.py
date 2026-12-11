"""warmd.py - the "warm" preview worker. It runs INSIDE vspipe (see vsgen.WARM_VPY) and stays alive between previews.

Why: every preview used to start a new vspipe, which re-opened the source (index) and re-loaded the model (ONNX / engine)
before it could render one frame. Here the part of a preview script that does not depend on the frame number (the "head":
source, filters, model, convert) is run once and kept; a later preview of the same chain only runs the "tail" (pick the
frame range, write the report) on the already built clip, so the model stays loaded.

Protocol (one JSON object per line):
  (carried over a local TCP socket the app opens; vspipe's own stdin / stdout are not used)
  app -> worker:  {"cmd":"run","id":..,"script":path,"report":path,"kind":"frame"|"range","ffmpeg":exe,"out":path,"live":path|null}
                          {"cmd":"cancel"} | {"cmd":"quit"}
  worker -> app: {"event":"hello","token"} {"event":"ready"} {"event":"hb","id","seconds","stage"} {"event":"log","id","line"} {"event":"started","id","info","cmd","reused"}
                          {"event":"progress","id","frame","total","fps"} {"event":"ffmpeg","id","line"}
                          {"event":"done","id","frames","seconds","fps"} {"event":"cancelled","id"} {"event":"error","id","msg"}
                          {"event":"idle"} (the worker is leaving because nothing was asked of it for a while)
stderr carries the scripts' own _log() lines. The y4m frames never leave this process: they go straight into an ffmpeg
that this worker starts.
"""
from __future__ import annotations

import gc
import hashlib
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import traceback

TAIL = "# @@TAIL@@\n"          # vsgen puts this line between the part that depends on the frame number and the part that does not
MAX_HEADS = 4                 # built chains kept (source preview + a few result chains); the oldest is dropped first
NOWIN = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}

_out_lock = threading.Lock()
CANCEL = threading.Event()
STATE: dict = {"proc": None, "sock": None, "trace": None}


def trace(msg: str) -> None:
    """One line per step in a file next to the worker script: it still tells what happened when the app hears nothing."""
    path = STATE.get("trace")
    if not path:
        return
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    except OSError:
        pass


def emit(**kw) -> None:
    data = (json.dumps(kw) + "\n").encode("utf-8")
    with _out_lock:
        STATE["sock"].sendall(data)


def _kill(proc) -> None:
    try:
        if proc and proc.poll() is None:
            proc.kill()
    except Exception:       # noqa: BLE001
        pass


def _stdin_reader(q: "queue.Queue") -> None:
    buf = b""
    while True:
        try:
            chunk = STATE["sock"].recv(65536)
        except OSError:
            chunk = b""
        if not chunk:
            q.put(None)                       # the app is gone: leave
            return
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            try:
                msg = json.loads(line.decode("utf-8"))
            except ValueError:
                continue
            if msg.get("cmd") == "cancel":    # handled right here: the main thread is busy rendering
                CANCEL.set()
                _kill(STATE.get("proc"))
            else:
                q.put(msg)


def _pump_ffmpeg(rid, proc) -> None:
    for raw in iter(proc.stderr.readline, b""):
        line = raw.decode("utf-8", "replace").strip()
        if line:
            emit(event="ffmpeg", id=rid, line=line)


def _build_ffmpeg_cmd(vsgen, req: dict, info: dict) -> list:
    size = vsgen.preview_size(info["width"], info["height"])
    if req.get("kind") == "frame":
        return vsgen.build_preview_ffmpeg(req["ffmpeg"], req["out"], info["matrix"], size)
    return vsgen.build_preview_video_ffmpeg(req["ffmpeg"], req["out"], info["matrix"], size, live=req.get("live") or None)


def handle(req: dict, vsgen, heads: dict) -> None:
    rid = req["id"]
    CANCEL.clear()
    with open(req["script"], "r", encoding="utf-8") as f:
        text = f.read()
    if TAIL not in text:
        emit(event="error", id=rid, msg="the script has no tail marker (not made for the warm worker)", unusable=True)
        return
    head, tail = text.split(TAIL, 1)
    key = hashlib.sha1(head.encode("utf-8")).hexdigest()
    ns = heads.pop(key, None)
    reused = ns is not None
    if ns is None:
        t0 = time.time()
        ns = {"__name__": "__vsu_script__"}
        stop_hb = threading.Event()

        def beat():
            while not stop_hb.wait(2.0):
                emit(event="hb", id=rid, seconds=round(time.time() - t0, 1), stage="loading the source / model")

        threading.Thread(target=beat, daemon=True).start()
        trace("run %s: building the script (source, filters, model)" % rid)
        try:
            exec(compile(head, req["script"] + " (setup part)", "exec"), ns)
        finally:
            stop_hb.set()
        trace("run %s: built in %.1f s" % (rid, time.time() - t0))
        emit(event="log", id=rid, line="[warm] source and model loaded in %.1f s (kept for the next preview)" % (time.time() - t0))
    else:
        emit(event="log", id=rid, line="[warm] reusing the loaded source and model")
    heads[key] = ns                          # most recently used goes last
    while len(heads) > MAX_HEADS:
        heads.pop(next(iter(heads)))
        gc.collect()
    if CANCEL.is_set():
        emit(event="cancelled", id=rid)
        return
    tns = dict(ns)                           # the tail rebinds `clip`: never touch the kept namespace
    tns["report"] = req["report"]
    tns["_OUT"] = [None]
    exec(compile(tail.replace("clip.set_output()", "_OUT[0] = clip"), req["script"] + " (frame part)", "exec"), tns)
    clip = tns["_OUT"][0]
    if clip is None:
        raise RuntimeError("the script produced no output clip")
    with open(req["report"], "r", encoding="utf-8") as f:
        info = json.load(f)
    cmd = _build_ffmpeg_cmd(vsgen, req, info)
    trace("run %s: rendering %s frame(s) into ffmpeg" % (rid, info.get("frames")))
    emit(event="started", id=rid, info=info, cmd=cmd, reused=reused)
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, **NOWIN)
    STATE["proc"] = proc
    th = threading.Thread(target=_pump_ffmpeg, args=(rid, proc), daemon=True)
    th.start()
    if CANCEL.is_set():
        _kill(proc)
    t0 = time.time()
    last = [0.0]

    def progress(done, total):
        now = time.time()
        if now - last[0] >= 0.15 or done == total:
            last[0] = now
            emit(event="progress", id=rid, frame=int(done), total=int(total), fps=round(done / max(now - t0, 1e-6), 3))

    err = None
    try:
        clip.output(proc.stdin, y4m=True, progress_update=progress)
    except Exception as e:        # noqa: BLE001  (a closed pipe when cancelled / when ffmpeg refused the video)
        err = e
    finally:
        try:
            proc.stdin.close()
        except Exception:         # noqa: BLE001
            pass
    try:
        rc = proc.wait(timeout=120)
    except subprocess.TimeoutExpired:
        _kill(proc)
        rc = proc.wait()
    th.join(2)
    STATE["proc"] = None
    if CANCEL.is_set():
        emit(event="cancelled", id=rid)
        return
    if err is not None:
        raise RuntimeError("rendering failed: %s" % (str(err).strip() or type(err).__name__))
    if rc != 0:
        raise RuntimeError("ffmpeg exited with code %s" % rc)
    secs = time.time() - t0
    emit(event="done", id=rid, frames=int(info["frames"]), seconds=round(secs, 2), fps=round(info["frames"] / max(secs, 1e-6), 2))


def main(app_dir: str, idle_seconds: float = 600.0, port: int = 0, token: str = "", trace_path: str = "") -> None:
    STATE["trace"] = trace_path or None
    trace("worker started (pid %s, python %s)" % (os.getpid(), sys.version.split()[0]))
    if app_dir and app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    import vsgen                              # stdlib only: builds the same ffmpeg command lines the app uses
    trace("vsgen imported; connecting to the app on port %s" % port)
    sk = socket.create_connection(("127.0.0.1", int(port)), timeout=15)
    sk.settimeout(None)
    STATE["sock"] = sk
    emit(event="hello", token=token)
    trace("connected")
    q: "queue.Queue" = queue.Queue()
    threading.Thread(target=_stdin_reader, args=(q,), daemon=True).start()
    heads: dict = {}
    emit(event="ready", pid=os.getpid())
    last_active = time.time()
    while True:
        try:
            req = q.get(timeout=1.0)
        except queue.Empty:
            if idle_seconds > 0 and time.time() - last_active > idle_seconds:
                emit(event="idle")
                break
            continue
        if req is None or req.get("cmd") == "quit":
            break
        if req.get("cmd") != "run":
            continue
        try:
            handle(req, vsgen, heads)
        except Exception as e:        # noqa: BLE001  (a bad script must not end the worker)
            trace("run %s failed: %s" % (req.get("id"), traceback.format_exc().strip().splitlines()[-1]))
            sys.stderr.write(traceback.format_exc() + "\n")
            sys.stderr.flush()
            emit(event="error", id=req.get("id"), msg=(str(e).strip() or type(e).__name__))
        last_active = time.time()
    heads.clear()
    gc.collect()
