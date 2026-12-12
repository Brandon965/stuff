"""Live CPU / GPU / VRAM meters for the toolbar (the numbers next to "Add to queue").

One background thread samples everything about once a second, so a polling browser tab never waits on a slow probe and
several tabs share one reading:

* CPU load: the OS itself (GetSystemTimes on Windows, /proc/stat elsewhere) - no psutil needed.
* GPU load / VRAM: the vendor's own tool when there is one (nvidia-smi, or AMD's rocm-smi on ROCm). On Windows the
  OS's own GPU performance counters are the fallback - they exist for every vendor (AMD, Intel, NVIDIA) and need
  nothing installed. VRAM total on that path comes from the display driver's registry entry.
* A value a machine cannot report stays None; the UI greys that meter out instead of inventing a number.
"""
from __future__ import annotations

import ctypes
import json
import math
import os
import shutil
import subprocess
import threading
import time
from ctypes import wintypes

IS_WIN = os.name == "nt"
NOWIN = {"creationflags": 0x08000000} if IS_WIN else {"start_new_session": True}


def _num(x) -> float | None:
    try:
        v = float(x)
        return v if math.isfinite(v) else None
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------------------
# CPU: total load, 0..100
# --------------------------------------------------------------------------------------
class _FileTime(ctypes.Structure):
    """FILETIME with explicit 32-bit halves: ctypes' wintypes versions can truncate the high half on 64-bit Python."""
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class WinCpu:
    """System-wide CPU use from GetSystemTimes (busy vs. idle core-time since the last call)."""
    def __init__(self):
        self.fn = ctypes.WinDLL("kernel32").GetSystemTimes          # windll caches the function as a Python callable,
        self.fn.restype = wintypes.BOOL                              # which ignores argtypes/restype: call the DLL handle
        self.fn.argtypes = [ctypes.POINTER(_FileTime)] * 3
        self.prev = self._read()

    @staticmethod
    def _ticks(ft) -> int:
        return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

    def _read(self):
        i, k, u = _FileTime(), _FileTime(), _FileTime()   # fresh output structs: a reused one keeps a stale value
        self.fn(ctypes.byref(i), ctypes.byref(k), ctypes.byref(u))
        return self._ticks(i), self._ticks(k), self._ticks(u)

    def load(self) -> float:
        cur = self._read()
        prev, self.prev = self.prev, cur
        if cur[1] <= prev[1] or not prev[1]:        # clock did not move (two readers racing on it): keep the last value
            return getattr(self, "last", 0.0)
        idle, kernel, user = (cur[n] - prev[n] for n in range(3))
        total = kernel + user                    # kernel time already includes the idle part
        self.last = max(0.0, min(100.0, (total - idle) / total * 100.0)) if total > 0 else 0.0
        return self.last


class ProcCpu:
    """/proc/stat on Linux; a one-shot `ps` where there is no /proc (macOS)."""
    def __init__(self):
        self.ticks = self._read()
        self.prev_total = self.ticks[1] if self.ticks else 0

    @staticmethod
    def _read():
        try:
            with open("/proc/stat") as f:
                vals = [int(x) for x in f.readline().split()[1:]]
            return vals, sum(vals)
        except OSError:
            return None

    def load(self) -> float:
        if self.ticks is None:
            try:
                out = subprocess.run(["ps", "-A", "-o", "%cpu"], capture_output=True, text=True, timeout=5).stdout
                cores = os.cpu_count() or 1
                return max(0.0, min(100.0, sum(_num(x) or 0 for x in out.split()[1:]) / cores))
            except Exception:                   # noqa: BLE001
                return 0.0
        prev, prev_total = self.ticks, self.prev_total
        cur = self._read()
        if not cur:
            return 0.0
        vals, total = cur
        self.ticks, self.prev_total = cur, total
        dt = total - prev_total
        if dt <= 0:
            return 0.0
        idle = (vals[3] if len(vals) > 3 else 0) - (prev[3] if len(prev) > 3 else 0)
        return max(0.0, min(100.0, (1 - idle / dt) * 100.0))


# --------------------------------------------------------------------------------------
# GPU: {"load", "used_mb", "total_mb", "name"} where load is 0..100
# --------------------------------------------------------------------------------------
def nvidia_smi() -> dict | None:
    """Utilisation + memory of the first NVIDIA card (CSV query, so the field order is fixed)."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    fields = "utilization.gpu,memory.used,memory.total,name"
    try:
        r = subprocess.run([exe, f"--query-gpu={fields}", "--format=csv,noheader,nounits", "-i", "0"],
                           capture_output=True, text=True, timeout=5, **NOWIN)
    except Exception:                           # noqa: BLE001
        return None
    lines = [l for l in (r.stdout or "").strip().splitlines() if l.strip()]
    if r.returncode != 0 or not lines:
        return None
    p = [x.strip() for x in lines[0].split(",")]
    if len(p) < 3:
        return None
    used, total = _num(p[1]), _num(p[2])
    if not used or not total:
        return None
    return {"load": _num(p[0]), "used_mb": used, "total_mb": total, "name": p[3] if len(p) > 3 else "GPU"}


def rocm_smi() -> dict | None:
    """GPU utilisation + VRAM on AMD ROCm, from rocm-smi's JSON output."""
    exe = shutil.which("rocm-smi")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "--showuse", "--showmeminfo", "vram", "--json"], capture_output=True, text=True,
                           timeout=6, **NOWIN)
        d = json.loads(r.stdout or "{}")
    except Exception:                           # noqa: BLE001
        return None
    for card in d.values():
        if not isinstance(card, dict):
            continue
        used, total = _num(card.get("VRAM Total Used Memory (B)")), _num(card.get("VRAM Total Memory (B)"))
        if total:
            return {"load": _num(card.get("GPU use (%)")), "used_mb": (used or 0) / 1048576, "total_mb": total / 1048576,
                    "name": card.get("Card series") or "AMD GPU"}
    return None


_WIN_GPU_PS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$e = (Get-Counter '\GPU Engine(*engtype_3D)\Utilization Percentage').CounterSamples
$m = Get-CimInstance Win32_PerfRawData_GPUPerformanceCounters_GPUAdapterMemory | sort DedicatedUsage -Descending | select -First 1
ConvertTo-Json -Compress @{
  e = @($e | % { @{ n = $_.InstanceName; u = $_.CookedValue } })
  m = if ($m) { @{ n = $m.Name; u = $m.DedicatedUsage } } else { $null }
}
"""


def win_gpu_totals() -> tuple[dict, float | None]:
    """GPU counter readings: {engine InstanceName: % busy over the last sample} and the busiest adapter's
    DedicatedUsage (bytes in use). Get-Counter is used because it scales the raw busy-time counter to the percentage
    the Task Manager shows; the WMI raw object would need that scaling by hand."""
    exe = shutil.which("powershell") or shutil.which("pwsh")
    if not exe:
        return {}, None
    try:
        r = subprocess.run([exe, "-NoProfile", "-NonInteractive", "-Command", _WIN_GPU_PS], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=15, **NOWIN)
        d = json.loads((r.stdout or "").strip() or "{}")
    except Exception:                           # noqa: BLE001
        return {}, None
    engines = d.get("e") or []
    if isinstance(engines, dict):
        engines = [engines]
    out = {}
    for row in engines:
        name, u = (row or {}).get("n"), _num((row or {}).get("u"))
        if name and u is not None:
            out[name] = min(100.0, max(0.0, u))
    mem = d.get("m") or {}
    return out, _num(mem.get("u"))


# --------------------------------------------------------------------------------------
# PDH: the same GPU counters straight from Windows' Performance Data Helper, in-process (no PowerShell process per
# sample). Used when the vendor's tool is missing; falls back to the Get-Counter one when PDH cannot translate the names.
# --------------------------------------------------------------------------------------
class PdhGpu:
    PATH_ENGINE = r"\GPU Engine(*engtype_3D)\Utilization Percentage"
    PATH_MEM = r"\GPU Adapter Memory(*)\Dedicated Usage"

    def __init__(self):
        self.ok = False
        if not IS_WIN:
            return
        self.pdh = ctypes.WinDLL("pdh.dll")
        self.q = ctypes.c_void_p()
        self.counters: list[tuple] = []
        try:
            if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.q)) != 0:
                return
            self.e, self.m = self._add(self.PATH_ENGINE), self._add(self.PATH_MEM)
            if not self.e:
                self.close()
                return
            self.pdh.PdhCollectQueryData(self.q)        # first sample: the rate counters need one before they read
            time.sleep(0.25)
            self.ok = True
        except Exception:                   # noqa: BLE001
            self.close()

    def _add(self, path: str):
        h = ctypes.c_void_p()
        if self.pdh.PdhAddEnglishCounterW(self.q, ctypes.c_wchar_p(path), 0, ctypes.byref(h)) != 0:
            return None
        self.counters.append((path, h))
        return h

    def close(self) -> None:
        try:
            if self.q:
                self.pdh.PdhCloseQuery(self.q)
        except Exception:                   # noqa: BLE001
            pass
        self.q = None
        self.ok = False

    def read(self) -> tuple[dict, float | None] | None:
        """({engine: % busy}, most-used adapter's bytes) or None when the counters could not be read."""
        if not self.ok:
            return None
        if self.pdh.PdhCollectQueryData(self.q) != 0:
            self.close()
            return None
        engines = self._items(self.e)
        mem = self._items(self.m)
        best = None
        for val, _ in mem.values():
            if val is not None and (best is None or val > best):
                best = val
        return ({k: v for k, (v, u) in engines.items() if u is not None}, best)

    def _items(self, h) -> dict:
        """PDH_FMT_COUNTERVALUE_ITEM_W list for one counter -> {instance name: (number or None, raw)}.
        struct PDH_FMT_COUNTERVALUE_ITEM_W { LPWSTR szName; PDH_FMT_COUNTERVALUE FmtValue; } is 24 bytes on 64-bit:
        name at 0, CStatus at 8, the value union (double) at 16. The strings live in the same buffer after the array."""
        size, n = wintypes.DWORD(0), wintypes.DWORD(0)
        r = self.pdh.PdhGetFormattedCounterArrayW(h, ctypes.c_ulong(0x00000200), ctypes.byref(size), ctypes.byref(n), None)
        if (r & 0xFFFFFFFF) != 0x800007D2 or not size.value:      # PDH_MORE_DATA is what a sizing call returns
            return {}
        buf = ctypes.create_string_buffer(size.value)
        r = self.pdh.PdhGetFormattedCounterArrayW(h, ctypes.c_ulong(0x00000200), ctypes.byref(size), ctypes.byref(n), buf)
        if (r & 0xFFFFFFFF) != 0:
            return {}
        item_t = 8 + 16                                       # LPWSTR + PDH_FMT_COUNTERVALUE (DWORD + padded union)
        addr = ctypes.addressof(buf)
        out = {}
        for i in range(n.value):
            base = addr + i * item_t
            name_ptr = ctypes.c_void_p.from_address(base).value
            kind = ctypes.c_ulong.from_address(base + 8).value      # CStatus: 0 = valid
            raw = ctypes.c_double.from_address(base + 16).value
            name = ctypes.wstring_at(name_ptr) if name_ptr else ""
            if not name:
                continue
            val = raw if kind == 0 else None
            out[name] = (val, raw)
        return out


def win_vram_total() -> float | None:
    """Installed VRAM in MB from the display driver's registry entry (Win32_VideoController's AdapterRAM is 32-bit and
    caps at 4 GB, so it cannot be used)."""
    if not IS_WIN:
        return None
    try:
        import winreg
        key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            for i in range(32):
                try:
                    sub = winreg.OpenKey(k, f"{i:04d}")
                except OSError:
                    continue
                try:
                    size, _ = winreg.QueryValueEx(sub, "HardwareInformation.qwMemorySize")
                except OSError:
                    continue
                if size:
                    return float(size) / 1048576
    except OSError:
        pass
    return None


# --------------------------------------------------------------------------------------
# The sampler the Flask route reads
# --------------------------------------------------------------------------------------
class Meter:
    def __init__(self):
        self.cpu = WinCpu() if IS_WIN else ProcCpu()
        self.lock = threading.Lock()
        self.data: dict = {"cpu": None, "gpu": None, "vram": None, "gpu_name": None,
                           "vram_used_mb": None, "vram_total_mb": None, "cores": os.cpu_count()}
        self.vram_total: float | None = None
        self.vram_total_at = 0.0
        self.pdh = PdhGpu() if IS_WIN else None      # in-process GPU counters; PowerShell is only the last resort
        threading.Thread(target=self._loop, daemon=True).start()

    def _win_gpu(self) -> dict | None:
        readings = self.pdh.read() if self.pdh and self.pdh.ok else None
        if readings is not None:
            engines, used = readings
        else:
            engines, used = win_gpu_totals()          # PDH unavailable: one PowerShell call, as before
        if not engines:
            return None
        # Several processes report the same engine. Group by adapter + engine type, take the busiest reading of each,
        # then the busiest engine overall: that is how the OS totals one card's use (never a sum of processes).
        by_engine: dict[str, float] = {}
        for name, u in engines.items():
            key = name.split("_eng_")[0] + "_" + name.rsplit("_engtype_", 1)[-1]
            by_engine[key] = max(by_engine.get(key, 0.0), u)
        if time.time() - self.vram_total_at > 60:      # the installed amount never changes mid-run: cache it
            self.vram_total, self.vram_total_at = win_vram_total(), time.time()
        return {"load": max(by_engine.values()) if by_engine else None,
                "used_mb": None if used is None else used / 1048576,
                "total_mb": self.vram_total, "name": "GPU"}

    def _gpu(self) -> dict | None:
        """The vendor's own tool first (most precise), then Windows' GPU counters, which need nothing installed."""
        for probe in (nvidia_smi, rocm_smi) if not IS_WIN else (nvidia_smi, rocm_smi, self._win_gpu):
            g = probe()
            if g:
                return g
        return None

    def _sample(self) -> None:
        cpu = self.cpu.load()
        g = self._gpu()
        gpu = vram = name = None
        used = total = None
        if g:
            gpu, name = g.get("load"), g.get("name")
            used, total = g.get("used_mb"), g.get("total_mb")
            if used is not None and total:
                vram = used / total * 100.0
        with self.lock:
            def pre(v: float | None) -> str | None:
                return None if v is None else ("+" if round(v) > 0 else "") + str(int(round(v))) + "%"
            self.data = {
                "ok": True,
                "cpu": round(cpu, 1),
                "gpu": None if gpu is None else round(gpu, 1),
                "vram": None if vram is None else round(vram, 1),
                "pre": {"cpu": pre(cpu), "gpu": pre(gpu), "vram": pre(vram)},     # signed, like a task monitor
                "gpu_name": name,
                "vram_used_mb": None if used is None else round(used),
                "vram_total_mb": None if total is None else round(total),
                "cores": os.cpu_count(),
            }

    def _loop(self) -> None:
        while True:
            try:
                self._sample()
            except Exception as e:              # noqa: BLE001  (a meter must never take the server down)
                with self.lock:
                    self.data = {**self.data, "ok": False, "error": f"{type(e).__name__}: {e}"}
            time.sleep(1.0)

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.data)


METERS = Meter()
