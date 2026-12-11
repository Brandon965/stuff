"""warm.py - app side of the warm preview worker (the worker itself is warmd.py, running inside vspipe).

One worker process is started on the first preview, kept between previews (so the opened source and the loaded model
survive) and stopped when it has been idle for `minutes`, when a render / benchmark starts, when the settings change, or
when the user presses Unload. One request at a time. The worker connects back over a local TCP socket (vspipe's own
stdin / stdout are not used). If the worker cannot be used, `WarmUnavailable` is raised and the caller runs the preview
the old way (a fresh vspipe), so this module can only make previews faster, never break them. A worker that failed to
start is not tried again until the user unloads it / saves the settings, so a broken setup costs one short wait, once.
"""
from __future__ import annotations

import collections
import json
import os
import queue
import secrets
import socket
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Callable

import vsgen

NOWIN = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if os.name == "nt" else {}
START_TIMEOUT = 30.0          # seconds the worker gets to connect back (importing vapoursynth is quick; this is generous)


class WarmUnavailable(Exception):
    """The worker could not be started or died: run the preview without it."""


class Warm:
    def __init__(self, app_dir: Path, work_dir: Path, log: Callable[[str], None] = lambda s: None,
                 launcher: Callable[[str, Path, int, str], list] | None = None, start_timeout: float = START_TIMEOUT):
        self.app_dir, self.work_dir, self.log = Path(app_dir), Path(work_dir), log
        self.launcher = launcher or (lambda vspipe, vpy, port, token:
                                     [vspipe, "-a", f"port={port}", "-a", f"token={token}", str(vpy), "."])
        self.start_timeout = start_timeout
        self.lock = threading.Lock()              # one request at a time
        self.proc: subprocess.Popen | None = None
        self.conn: socket.socket | None = None
        self.events: "queue.Queue[dict]" = queue.Queue()
        self.busy = False
        self.started_at = 0.0
        self.current_job = None
        self.sig = None                           # what the running worker was started with (vspipe, env, idle)
        self.failed: str | None = None            # why the last start failed: no more tries until reset()
        self.stderr_tail: collections.deque = collections.deque(maxlen=25)

    @property
    def trace_file(self) -> Path:
        return self.work_dir / "warmd.log"

    # ---- state ----------------------------------------------------------------------------------------------
    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None and self.conn is not None

    def status(self) -> dict:
        return {"alive": self.alive(), "busy": self.busy, "since": self.started_at if self.alive() else None,
                "failed": self.failed}

    # ---- process --------------------------------------------------------------------------------------------
    def reset(self, why: str = "") -> None:
        """Unload, and allow a new start after an earlier failure (the user pressed Unload / changed the settings)."""
        self.failed = None
        self.stop(why)

    def stop(self, why: str = "") -> None:
        p, c = self.proc, self.conn
        self.proc, self.conn = None, None
        if p is None and c is None:
            return
        if why:
            self.log(f"[warm] unloading the preview worker ({why})")
        try:
            if c is not None:
                try:
                    c.sendall(b'{"cmd":"quit"}\n')
                except OSError:
                    pass
            if p is not None and p.poll() is None:
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                if p.poll() is None:
                    p.kill()
        except Exception:               # noqa: BLE001
            pass
        try:
            if c is not None:
                c.close()
        except OSError:
            pass

    def _diagnosis(self) -> str:
        bits = []
        if self.stderr_tail:
            bits.append("vspipe said: " + " | ".join(list(self.stderr_tail)[-6:]))
        try:
            lines = self.trace_file.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-6:]
            if lines:
                bits.append("worker trace: " + " | ".join(lines))
        except OSError:
            pass
        bits.append(f"(full trace: {self.trace_file})")
        return " ".join(bits)

    def _start(self, vspipe: str, env: dict, idle_seconds: float, job) -> None:
        self.stop()
        self.work_dir.mkdir(parents=True, exist_ok=True)
        try:
            self.trace_file.write_text("", encoding="utf-8")
        except OSError:
            pass
        vpy = self.work_dir / "previewd.vpy"
        vpy.write_text(vsgen.build_warm_script(str(self.app_dir), idle_seconds, str(self.trace_file)), encoding="utf-8")
        self.events = queue.Queue()
        self.stderr_tail.clear()
        token = secrets.token_hex(8)
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        srv.settimeout(0.5)
        port = srv.getsockname()[1]
        t0 = time.time()
        job.logline(f"[warm] starting the preview worker (it connects back on port {port}) ...")
        try:
            p = subprocess.Popen(self.launcher(vspipe, vpy, port, token), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE, env=env, cwd=str(self.work_dir), **NOWIN)
        except OSError as e:
            srv.close()
            raise WarmUnavailable(f"could not start vspipe: {e}")
        self.proc = p
        threading.Thread(target=self._read_err, args=(p,), daemon=True).start()
        conn = None
        try:
            while time.time() - t0 < self.start_timeout:
                if p.poll() is not None:
                    break
                try:
                    conn, _ = srv.accept()
                    break
                except socket.timeout:
                    continue
        finally:
            srv.close()
        if conn is None:
            code = p.poll()
            self.stop()
            raise WarmUnavailable(("vspipe exited" + (f" with code {code}" if code is not None else "") if code is not None
                                   else f"the worker did not connect within {self.start_timeout:.0f} s") + ". " + self._diagnosis())
        conn.settimeout(None)
        self.conn = conn
        threading.Thread(target=self._read_conn, args=(conn, self.events), daemon=True).start()
        deadline = time.time() + 15
        hello = False
        while time.time() < deadline:
            try:
                ev = self.events.get(timeout=0.5)
            except queue.Empty:
                continue
            if ev.get("event") == "hello":
                hello = ev.get("token") == token
            elif ev.get("event") == "ready" and hello:
                self.started_at = time.time()
                job.logline(f"[warm] worker ready ({time.time() - t0:.1f} s)")
                return
            elif ev.get("event") == "dead":
                break
        self.stop()
        raise WarmUnavailable("the worker connected but did not answer. " + self._diagnosis())

    def _read_conn(self, conn, q) -> None:
        buf = b""
        while True:
            try:
                chunk = conn.recv(65536)
            except OSError:
                chunk = b""
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    q.put(json.loads(line.decode("utf-8", "replace")))
                except ValueError:
                    continue
        q.put({"event": "dead", "code": self.proc.poll() if self.proc else None})

    def _read_err(self, p) -> None:
        for raw in iter(p.stderr.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if not line:
                continue
            self.stderr_tail.append(line)
            j = self.current_job
            (j.logline(f"[vspipe] {line}") if j is not None else self.log(f"[warm] {line}"))

    def _send(self, obj: dict) -> None:
        try:
            self.conn.sendall((json.dumps(obj) + "\n").encode("utf-8"))
        except Exception:               # noqa: BLE001
            raise WarmUnavailable("the worker is not answering")

    # ---- one request ----------------------------------------------------------------------------------------
    def request(self, job, req: dict, vspipe: str, env: dict, idle_seconds: float,
                on_progress: Callable[[int, int, float], None] | None = None) -> dict:
        """Run one preview pass. Returns {"info":..., "frames":..., "seconds":...} or {"cancelled": True}.
        Raises WarmUnavailable (use the normal path) or RuntimeError (the script itself failed: report it)."""
        with self.lock:
            if self.failed:
                raise WarmUnavailable("it failed to start earlier (" + self.failed.split(". ")[0] +
                                      "); press Unload now in Settings to try again")
            sig = (vspipe, idle_seconds, tuple(sorted((k, v) for k, v in env.items() if k.startswith("VSU_") or k == "PATH")))
            self.busy, self.current_job = True, job
            try:
                if not self.alive() or self.sig != sig:
                    try:
                        self._start(vspipe, env, idle_seconds, job)
                    except WarmUnavailable as e:
                        self.failed = str(e)
                        raise
                    self.sig = sig
                rid = uuid.uuid4().hex[:8]
                info = None
                cancel_at = None
                last_hb = 0.0
                self._send({"cmd": "run", "id": rid, **req})
                while True:
                    if job.cancel.is_set() and cancel_at is None:
                        cancel_at = time.time()
                        try:
                            self._send({"cmd": "cancel"})
                        except WarmUnavailable:
                            return {"cancelled": True}
                    if cancel_at is not None and time.time() - cancel_at > 4:     # busy loading a model: cannot be interrupted
                        self.stop("cancelled while loading")
                        return {"cancelled": True}
                    try:
                        ev = self.events.get(timeout=0.3)
                    except queue.Empty:
                        if not self.alive():
                            raise WarmUnavailable("the worker exited. " + self._diagnosis())
                        continue
                    kind = ev.get("event")
                    if kind == "dead":
                        raise WarmUnavailable(f"the worker exited (code {ev.get('code')}). " + self._diagnosis())
                    if kind == "idle":
                        continue
                    if ev.get("id") not in (None, rid):
                        continue
                    if kind == "hb":
                        if time.time() - last_hb >= 6:
                            last_hb = time.time()
                            job.logline(f"[warm] still {ev.get('stage', 'working')} ({ev.get('seconds', 0):.0f} s) ...")
                    elif kind == "log":
                        job.logline(ev.get("line", ""))
                    elif kind == "ffmpeg":
                        job.logline("[ffmpeg] " + ev.get("line", ""))
                    elif kind == "started":
                        info = ev.get("info")
                        job.logline("$ " + " ".join(f'"{c}"' if " " in str(c) else str(c) for c in ev.get("cmd", [])))
                    elif kind == "progress":
                        if on_progress:
                            on_progress(int(ev.get("frame", 0)), int(ev.get("total", 0)), float(ev.get("fps", 0)))
                    elif kind == "cancelled":
                        return {"cancelled": True}
                    elif kind == "done":
                        return {"info": info, "frames": ev.get("frames"), "seconds": ev.get("seconds"), "fps": ev.get("fps")}
                    elif kind == "error":
                        if ev.get("unusable"):
                            raise WarmUnavailable(ev.get("msg", "unusable script"))
                        raise RuntimeError(ev.get("msg", "preview failed"))
            finally:
                self.busy, self.current_job = False, None
