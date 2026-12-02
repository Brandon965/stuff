"""
vsgen.py - registries (filters, backends, codecs) and VapourSynth script / ffmpeg command generation.

Everything the UI shows (filter list, backend list, codec list) comes from the registries below, so
adding a filter or backend is a data change, not a UI change.

Custom filters: drop a `custom_filters.json` next to this file (see README) using the same shape as the
FILTERS entries below; they are merged in at start-up.
"""
from __future__ import annotations

import json
import shlex
from pathlib import Path
from string import Template

BASE = Path(__file__).parent

# --------------------------------------------------------------------------------------
# Source plugins
# --------------------------------------------------------------------------------------
SOURCES = [
    {"id": "bestsource", "name": "BestSource (bs)", "plugin": "bs"},
    {"id": "lsmas", "name": "L-SMASH-Works (lsmas)", "plugin": "lsmas"},
    {"id": "ffms2", "name": "FFMS2 (ffms2)", "plugin": "ffms2"},
]

MATRICES = [
    {"id": "auto", "name": "Auto (from source, else by height)"},
    {"id": "709", "name": "BT.709 (HD)"},
    {"id": "470bg", "name": "BT.601 / 470bg (PAL SD)"},
    {"id": "170m", "name": "BT.601 / 170m (NTSC SD)"},
    {"id": "2020ncl", "name": "BT.2020 NCL"},
]

# --------------------------------------------------------------------------------------
# Filters. `code` is a string.Template operating on the variable `clip`.
#   - int/float/bool params are inserted as Python literals
#   - select/text params are inserted via repr() (so write $kernel, not "$kernel")
#   - "code" params are inserted raw (multi-line allowed)
# `plugin` is the VapourSynth plugin namespace needed (shown as a warning in the UI if missing),
# `pymod` is a python module needed.
# --------------------------------------------------------------------------------------
FILTERS: dict[str, dict] = {
    "trim": {
        "name": "Trim frames",
        "desc": "Keep only frames start..end (end 0 = until the last frame).",
        "params": [
            {"key": "start", "label": "Start", "type": "int", "default": 0, "min": 0},
            {"key": "end", "label": "End", "type": "int", "default": 0, "min": 0},
        ],
        "code": "_e = $end if $end > 0 else None\nclip = clip[$start:_e]",
    },
    "crop": {
        "name": "Crop",
        "desc": "Remove black bars / borders (pixels).",
        "params": [
            {"key": "left", "label": "Left", "type": "int", "default": 0, "min": 0},
            {"key": "right", "label": "Right", "type": "int", "default": 0, "min": 0},
            {"key": "top", "label": "Top", "type": "int", "default": 0, "min": 0},
            {"key": "bottom", "label": "Bottom", "type": "int", "default": 0, "min": 0},
        ],
        "code": "clip = core.std.Crop(clip, left=$left, right=$right, top=$top, bottom=$bottom)",
    },
    "qtgmc": {
        "name": "Deinterlace (QTGMC)",
        "desc": "Needs havsfunc + its plugin dependencies. Use before upscaling (pre stage).",
        "pymod": "havsfunc",
        "params": [
            {"key": "preset", "label": "Preset", "type": "select", "default": "Medium",
             "options": ["Faster", "Fast", "Medium", "Slow", "Slower"]},
            {"key": "tff", "label": "Top field first", "type": "bool", "default": True},
            {"key": "fpsdiv", "label": "FPS divisor (1 = double rate)", "type": "int", "default": 2, "min": 1, "max": 2},
        ],
        "code": "import havsfunc as haf\nclip = haf.QTGMC(clip, Preset=$preset, TFF=$tff, FPSDivisor=$fpsdiv)",
    },
    "dfttest": {
        "name": "Denoise (DFTTest)",
        "desc": "Frequency-domain denoiser. Good first step for noisy/compressed sources.",
        "plugin": "dfttest",
        "params": [
            {"key": "sigma", "label": "Sigma", "type": "float", "default": 1.5, "min": 0, "step": 0.1},
            {"key": "tbsize", "label": "Temporal size (1 = spatial)", "type": "int", "default": 1, "min": 1, "max": 7},
        ],
        "code": "clip = core.dfttest.DFTTest(clip, sigma=$sigma, tbsize=$tbsize)",
    },
    "knlm": {
        "name": "Denoise (KNLMeansCL)",
        "desc": "GPU (OpenCL) non-local means. Runs on the same GPU as the model, so it can slow things down.",
        "plugin": "knlm",
        "params": [
            {"key": "h", "label": "Strength (h)", "type": "float", "default": 0.8, "min": 0, "step": 0.1},
            {"key": "d", "label": "Temporal radius", "type": "int", "default": 1, "min": 0, "max": 5},
            {"key": "a", "label": "Search radius", "type": "int", "default": 2, "min": 1, "max": 8},
            {"key": "s", "label": "Similarity radius", "type": "int", "default": 4, "min": 0, "max": 8},
            {"key": "channels", "label": "Channels", "type": "select", "default": "Y", "options": ["Y", "UV", "YUV"]},
        ],
        "code": "clip = core.knlm.KNLMeansCL(clip, d=$d, a=$a, s=$s, h=$h, channels=$channels)",
    },
    "deband": {
        "name": "Deband (neo_f3kdb)",
        "desc": "Removes banding; best as a post filter on 10-bit output.",
        "plugin": "neo_f3kdb",
        "params": [
            {"key": "range", "label": "Range", "type": "int", "default": 15, "min": 1, "max": 31},
            {"key": "y", "label": "Y threshold", "type": "int", "default": 48, "min": 0, "max": 511},
            {"key": "c", "label": "Chroma threshold", "type": "int", "default": 48, "min": 0, "max": 511},
            {"key": "grain", "label": "Grain", "type": "int", "default": 16, "min": 0, "max": 100},
            {"key": "dyn", "label": "Dynamic grain", "type": "bool", "default": False},
        ],
        "code": ("clip = core.neo_f3kdb.Deband(clip, range=$range, y=$y, cb=$c, cr=$c, "
                 "grainy=$grain, grainc=$grain, sample_mode=2, dynamic_grain=$dyn)"),
    },
    "cas": {
        "name": "Sharpen (CAS)",
        "desc": "Contrast Adaptive Sharpening on luma. Light touch, post stage.",
        "plugin": "cas",
        "params": [
            {"key": "sharp", "label": "Sharpness", "type": "float", "default": 0.3, "min": 0, "max": 1, "step": 0.05},
        ],
        "code": "clip = core.cas.CAS(clip, sharpness=$sharp, planes=[0])",
    },
    "grain": {
        "name": "Add grain",
        "desc": "Re-adds fine grain after upscaling (hides plastic look).",
        "plugin": "grain",
        "params": [
            {"key": "var", "label": "Luma variance", "type": "float", "default": 0.4, "min": 0, "step": 0.1},
            {"key": "const", "label": "Static grain", "type": "bool", "default": False},
        ],
        "code": "clip = core.grain.Add(clip, var=$var, uvar=0.0, constant=$const)",
    },
    "resize": {
        "name": "Resize",
        "desc": "Plain resize with a zimg kernel. 0 keeps that dimension.",
        "params": [
            {"key": "kernel", "label": "Kernel", "type": "select", "default": "Spline36",
             "options": ["Point", "Bilinear", "Bicubic", "Lanczos", "Spline16", "Spline36", "Spline64"]},
            {"key": "width", "label": "Width", "type": "int", "default": 0, "min": 0},
            {"key": "height", "label": "Height", "type": "int", "default": 0, "min": 0},
        ],
        "code": ("_w = $width or clip.width\n_h = $height or clip.height\n"
                 "clip = getattr(core.resize, $kernel)(clip, width=_w, height=_h)"),
    },
    "custom": {
        "name": "Custom VapourSynth code",
        "desc": "Your own code. `core`, `vs` and `clip` are available; assign the result back to `clip`.",
        "params": [
            {"key": "src", "label": "Code", "type": "code", "default": "# clip = core.std.FlipHorizontal(clip)\n"},
        ],
        "code": "$src",
    },
}

def _load_custom_filters() -> None:
    f = BASE / "custom_filters.json"
    if not f.exists():
        return
    try:
        extra = json.loads(f.read_text(encoding="utf-8"))
        for fid, spec in extra.items():
            spec.setdefault("params", [])
            spec.setdefault("desc", "")
            spec["custom"] = True
            FILTERS[fid] = spec
    except Exception as e:  # never kill the server over a bad user file
        print(f"[vsgen] could not load custom_filters.json: {e}")

_load_custom_filters()

# --------------------------------------------------------------------------------------
# Inference backends (vs-mlrt). `cls` is the attribute on vsmlrt.Backend; `plugin` is the
# VapourSynth plugin namespace that must exist. Params are filtered at script run time against
# what the installed vsmlrt.py actually supports, so older/newer wrappers don't crash on unknown kwargs.
# --------------------------------------------------------------------------------------
BACKENDS = [
    {
        "id": "migx", "name": "MIGraphX", "cls": "MIGX", "plugin": "migx", "vendor": "AMD",
        "desc": "AMD ROCm/HIP graph compiler. Compiles the model to an .mxr program on first use "
                "(slow once, cached after). Uses a fixed tile size.",
        "needs_tile": True,
        "params": [
            {"key": "fp16", "label": "FP16", "type": "bool", "default": True},
            {"key": "num_streams", "label": "Streams", "type": "int", "default": 1, "min": 1, "max": 8},
            {"key": "fast_math", "label": "Fast math", "type": "bool", "default": True},
            {"key": "exhaustive_tune", "label": "Exhaustive tune (very slow compile)", "type": "bool", "default": False},
            {"key": "force_rebuild", "label": "Force rebuild", "type": "bool", "default": False},
            {"key": "device_id", "label": "Device", "type": "int", "default": 0, "min": 0, "max": 7},
        ],
    },
    {
        "id": "dml", "name": "DirectML", "cls": "ORT_DML", "plugin": "ort", "vendor": "Any DX12 GPU",
        "desc": "ONNX Runtime + DirectML. No compile step, works on any DX12 GPU (Windows only).",
        "params": [
            {"key": "fp16", "label": "FP16", "type": "bool", "default": True},
            {"key": "num_streams", "label": "Streams", "type": "int", "default": 1, "min": 1, "max": 8},
            {"key": "device_id", "label": "Device", "type": "int", "default": 0, "min": 0, "max": 7},
        ],
    },
    {
        "id": "ncnn", "name": "NCNN (Vulkan)", "cls": "NCNN_VK", "plugin": "ncnn", "vendor": "Any Vulkan GPU",
        "desc": "Vulkan compute. Works on AMD/Intel/NVIDIA; some models are unsupported.",
        "params": [
            {"key": "fp16", "label": "FP16", "type": "bool", "default": True},
            {"key": "num_streams", "label": "Streams", "type": "int", "default": 1, "min": 1, "max": 8},
            {"key": "device_id", "label": "Device", "type": "int", "default": 0, "min": 0, "max": 7},
        ],
    },
    {
        "id": "ortcuda", "name": "ORT CUDA", "cls": "ORT_CUDA", "plugin": "ort", "vendor": "NVIDIA",
        "desc": "ONNX Runtime CUDA provider.",
        "params": [
            {"key": "fp16", "label": "FP16", "type": "bool", "default": True},
            {"key": "num_streams", "label": "Streams", "type": "int", "default": 1, "min": 1, "max": 8},
            {"key": "device_id", "label": "Device", "type": "int", "default": 0, "min": 0, "max": 7},
        ],
    },
    {
        "id": "trt", "name": "TensorRT", "cls": "TRT", "plugin": "trt", "vendor": "NVIDIA",
        "desc": "NVIDIA TensorRT (engine build on first use).",
        "needs_tile": False,
        "params": [
            {"key": "fp16", "label": "FP16", "type": "bool", "default": True},
            {"key": "num_streams", "label": "Streams", "type": "int", "default": 1, "min": 1, "max": 8},
            {"key": "use_cuda_graph", "label": "CUDA graphs", "type": "bool", "default": True},
            {"key": "device_id", "label": "Device", "type": "int", "default": 0, "min": 0, "max": 7},
        ],
    },
    {
        "id": "ovgpu", "name": "OpenVINO GPU", "cls": "OV_GPU", "plugin": "ov", "vendor": "Intel",
        "desc": "OpenVINO on Intel GPUs.",
        "params": [
            {"key": "fp16", "label": "FP16", "type": "bool", "default": True},
            {"key": "num_streams", "label": "Streams", "type": "int", "default": 1, "min": 1, "max": 8},
            {"key": "device_id", "label": "Device", "type": "int", "default": 0, "min": 0, "max": 7},
        ],
    },
    {
        "id": "ortcpu", "name": "ORT CPU", "cls": "ORT_CPU", "plugin": "ort", "vendor": "CPU",
        "desc": "CPU fallback. Slow, but useful for testing a model.",
        "params": [
            {"key": "num_streams", "label": "Streams", "type": "int", "default": 1, "min": 1, "max": 16},
        ],
    },
]
BACKEND_BY_ID = {b["id"]: b for b in BACKENDS}

# --------------------------------------------------------------------------------------
# Encoders
# --------------------------------------------------------------------------------------
X264_PRESETS = ["ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow", "slower", "veryslow"]
CODECS = [
    {"id": "libx265", "name": "x265 (HEVC, CPU)", "q_label": "CRF", "q_default": 18, "q_min": 0, "q_max": 51,
     "presets": X264_PRESETS, "preset_default": "medium", "bits": [8, 10]},
    {"id": "libx264", "name": "x264 (H.264, CPU)", "q_label": "CRF", "q_default": 17, "q_min": 0, "q_max": 51,
     "presets": X264_PRESETS, "preset_default": "slow", "bits": [8, 10]},
    {"id": "libsvtav1", "name": "SVT-AV1 (CPU)", "q_label": "CRF", "q_default": 28, "q_min": 0, "q_max": 63,
     "presets": [str(i) for i in range(0, 13)], "preset_default": "6", "bits": [8, 10]},
    {"id": "hevc_amf", "name": "HEVC AMF (AMD GPU)", "q_label": "QP", "q_default": 20, "q_min": 0, "q_max": 51,
     "presets": ["speed", "balanced", "quality"], "preset_default": "quality", "bits": [8, 10]},
    {"id": "av1_amf", "name": "AV1 AMF (AMD GPU, RDNA3+)", "q_label": "QP", "q_default": 80, "q_min": 0, "q_max": 255,
     "presets": ["speed", "balanced", "quality"], "preset_default": "quality", "bits": [8, 10]},
    {"id": "h264_amf", "name": "H.264 AMF (AMD GPU)", "q_label": "QP", "q_default": 20, "q_min": 0, "q_max": 51,
     "presets": ["speed", "balanced", "quality"], "preset_default": "quality", "bits": [8]},
    {"id": "ffv1", "name": "FFV1 (Lossless, CPU)", "q_label": "Level", "q_default": 0, "q_min": 0, "q_max": 3,
     "presets": ["0", "1", "3"], "preset_default": "0", "bits": [8, 10, 12, 14, 16], "container": "mkv"},
]
CODEC_BY_ID = {c["id"]: c for c in CODECS}

# --------------------------------------------------------------------------------------
# Default config (also what the UI starts from)
# --------------------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "source": {"plugin": "bestsource", "matrix": "auto"},
    "pre": [],
    "model": {
        "path": "",
        "backend": "migx",
        "backend_params": {},          # per backend id -> {param: value}
        "tile": 512,                   # 0 = full frame
        "overlap": 16,
        "io_format": "RGBS",           # RGBS | RGBH
    },
    "post": [],
    "output": {
        "resize_mode": "none",         # none | height | scale
        "height": 1080,
        "scale": 1.0,
        "kernel": "Spline36",
        "bits": 10,
    },
    "encode": {
        "container": "mkv",
        "codec": "libx265",
        "quality": 18,
        "preset": "medium",
        "audio": "copy",               # copy | aac | opus | none
        "audio_bitrate": 192,
        "subs": "copy",                # copy | none
        "extra": "",
    },
    "threads": 0,
}

# --------------------------------------------------------------------------------------
# Script generation
# --------------------------------------------------------------------------------------
def _literal(ptype: str, value):
    if ptype == "code":
        return str(value)
    if ptype in ("select", "text"):
        return repr(str(value))
    if ptype == "bool":
        return "True" if value in (True, "true", 1, "1") else "False"
    if ptype == "int":
        return str(int(float(value)))
    if ptype == "float":
        return repr(float(value))
    return repr(value)

def render_filter(item: dict) -> str | None:
    """item = {"id": "dfttest", "enabled": True, "params": {...}} -> python code or None."""
    if not item.get("enabled", True):
        return None
    spec = FILTERS.get(item.get("id"))
    if not spec:
        return None
    values = {}
    given = item.get("params") or {}
    for p in spec["params"]:
        v = given.get(p["key"], p["default"])
        try:
            values[p["key"]] = _literal(p["type"], v)
        except (TypeError, ValueError):
            values[p["key"]] = _literal(p["type"], p["default"])
    body = Template(spec["code"]).safe_substitute(values)
    return f"# --- {spec['name']}\n{body}"

def _merge_cfg(cfg: dict) -> dict:
    """Overlay user config onto defaults (shallow per section)."""
    out = json.loads(json.dumps(DEFAULT_CONFIG))
    for k, v in (cfg or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out

HEADER = '''\
import sys, json, vapoursynth as vs
core = vs.core

def _log(*a):
    # NEVER print() to stdout here: vspipe sends the video stream on stdout.
    sys.stderr.write(" ".join(str(x) for x in a) + "\n"); sys.stderr.flush()
'''

SOURCE_LOADER = '''\
def _load(path, prefer):
    order = {"bestsource": ["bs", "lsmas", "ffms2"],
             "lsmas": ["lsmas", "bs", "ffms2"],
             "ffms2": ["ffms2", "bs", "lsmas"]}[prefer]
    for n in order:
        if n == "bs" and hasattr(core, "bs"):
            return core.bs.VideoSource(source=path)
        if n == "lsmas" and hasattr(core, "lsmas"):
            return core.lsmas.LWLibavSource(path)
        if n == "ffms2" and hasattr(core, "ffms2"):
            return core.ffms2.Source(path)
    raise RuntimeError("No source plugin available (need bs, lsmas or ffms2)")
'''

MATRIX_HELPER = '''\
def _matrix(c, want):
    if want != "auto":
        return want
    try:
        v = int(c.get_frame(0).props.get("_Matrix", 2))
    except Exception:
        v = 2
    m = {1: "709", 5: "470bg", 6: "170m", 9: "2020ncl"}.get(v)
    return m or ("709" if c.height >= 720 else "470bg")
'''

BACKEND_HELPER = '''\
def _backend(name, **kw):
    import dataclasses, inspect
    cls = getattr(vsmlrt.Backend, name)
    try:
        if dataclasses.is_dataclass(cls):
            ok = {f.name for f in dataclasses.fields(cls)}
        else:
            ok = set(inspect.signature(cls).parameters)
    except Exception:
        ok = None
    if ok is not None:
        for k in [k for k in kw if k not in ok]:
            _log("[vsgen] backend %s: parameter %r not supported by this vsmlrt.py, ignoring" % (name, k))
            kw.pop(k)
    return cls(**kw)
'''

def build_script(cfg: dict, input_path: str, mode: str = "encode", frame: int = 0) -> str:
    """
    mode:
      encode      - full pipeline, for encoding / benchmarking
      preview_out - full pipeline, single frame at `frame` (render with vspipe -s 0 -e 0)
      preview_src - source (+ pre filters) only, single frame
    The script reads an optional `report` variable (vspipe -a report=<path>) and writes a JSON file with
    clip info so the runner knows frames/fps/matrix before it starts ffmpeg.
    """
    cfg = _merge_cfg(cfg)
    m = cfg["model"]
    o = cfg["output"]
    src = cfg["source"]
    bits = int(o.get("bits", 10))
    backend = BACKEND_BY_ID.get(m.get("backend"), BACKENDS[0])
    use_model = mode != "preview_src" and bool(m.get("path"))

    L: list[str] = [HEADER]
    if int(cfg.get("threads") or 0) > 0:
        L.append(f"core.num_threads = {int(cfg['threads'])}")
    L += [SOURCE_LOADER, MATRIX_HELPER]
    L.append(f"clip = _load({input_path!r}, {src.get('plugin', 'bestsource')!r})")
    L.append("_src_w, _src_h, _src_fps = clip.width, clip.height, (clip.fps_num, clip.fps_den)")
    L.append(f"_MX = _matrix(clip, {src.get('matrix', 'auto')!r})")
    L.append("")

    L.append("# ===== PRE filters =====")
    for item in cfg.get("pre", []):
        code = render_filter(item)
        if code:
            L.append(code)
    L.append("")

    if use_model:
        L.append("# ===== Upscale model =====")
        L.append("import vsmlrt")
        L.append(BACKEND_HELPER)
        bp = dict((m.get("backend_params") or {}).get(backend["id"], {}))
        kw = {}
        for p in backend["params"]:
            v = bp.get(p["key"], p["default"])
            kw[p["key"]] = _literal(p["type"], v)
        kwargs = ", ".join(f"{k}={v}" for k, v in kw.items())
        tile = int(m.get("tile") or 0)
        overlap = int(m.get("overlap") or 0)
        rgb_fmt = "vs.RGBH" if m.get("io_format") == "RGBH" else "vs.RGBS"
        L.append(f"_backend_obj = _backend({backend['cls']!r}, {kwargs})")
        L.append("if clip.format.color_family != vs.RGB:")
        L.append(f"    clip = core.resize.Bicubic(clip, format={rgb_fmt}, matrix_in_s=_MX)")
        L.append("else:")
        L.append(f"    clip = core.resize.Bicubic(clip, format={rgb_fmt})")
        model_path = str(m["path"])
        if tile > 0:
            L.append(f"clip = vsmlrt.inference(clip, {model_path!r}, overlap=({overlap}, {overlap}), "
                     f"tilesize=({tile}, {tile}), backend=_backend_obj)")
        else:
            L.append(f"clip = vsmlrt.inference(clip, {model_path!r}, backend=_backend_obj)")
        L.append("")

    # Back to the output format (+ optional final resize in one zimg call)
    L.append("# ===== Output conversion =====")
    yuv = "vs.YUV420P10" if bits == 10 else "vs.YUV420P8"
    kernel = o.get("kernel", "Spline36")
    mode_r = o.get("resize_mode", "none")
    size_expr = ""
    if mode_r == "height" and int(o.get("height") or 0) > 0:
        L.append(f"_oh = {int(o['height'])} // 2 * 2")
        L.append("_ow = int(round(clip.width * _oh / clip.height / 2.0)) * 2")
        size_expr = ", width=_ow, height=_oh"
    elif mode_r == "scale" and float(o.get("scale") or 1) not in (0, 1.0):
        L.append(f"_ow = int(round(_src_w * {float(o['scale'])!r} / 2.0)) * 2")
        L.append(f"_oh = int(round(_src_h * {float(o['scale'])!r} / 2.0)) * 2")
        size_expr = ", width=_ow, height=_oh"
    if mode == "preview_src":
        L.append("pass  # source preview: no conversion")
    else:
        # Always convert to the chosen output format, even with no model selected (lets you test
        # a filter chain on its own). If the clip is still YUV, matrix_s is harmless.
        L.append(f"clip = getattr(core.resize, {kernel!r})(clip, format={yuv}, matrix_s=_MX, "
                 f"range_s='limited', dither_type='error_diffusion'{size_expr})")
    L.append("")

    if mode != "preview_src":
        L.append("# ===== POST filters =====")
        for item in cfg.get("post", []):
            code = render_filter(item)
            if code:
                L.append(code)
        L.append("")

    if mode in ("preview_out", "preview_src"):
        L.append(f"clip = clip[min({int(frame)}, clip.num_frames - 1)]")
        L.append("")

    L.append('''\
_rep = globals().get("report")
if _rep:
    with open(_rep, "w", encoding="utf-8") as _f:
        json.dump({"frames": clip.num_frames, "fps_num": clip.fps_num, "fps_den": clip.fps_den,
                   "width": clip.width, "height": clip.height, "matrix": _MX,
                   "src_width": _src_w, "src_height": _src_h}, _f)
clip.set_output()''')
    return "\n".join(L) + "\n"

# --------------------------------------------------------------------------------------
# ffmpeg
# --------------------------------------------------------------------------------------
FF_MATRIX = {
    "709": ("bt709", "bt709", "bt709"),
    "470bg": ("smpte170m", "smpte170m", "smpte170m"),
    "170m": ("smpte170m", "smpte170m", "smpte170m"),
    "2020ncl": ("bt2020nc", "bt2020", "bt2020-10"),
}
SWS_MATRIX = {"709": "bt709", "470bg": "bt601", "170m": "bt601", "2020ncl": "bt2020"}

def build_ffmpeg(cfg: dict, ffmpeg: str, source_file: str, out_file: str, matrix: str) -> list[str]:
    cfg = _merge_cfg(cfg)
    e = cfg["encode"]
    bits = int(cfg["output"].get("bits", 10))
    codec = CODEC_BY_ID.get(e.get("codec"), CODECS[0])
    cid = codec["id"]
    if bits not in codec["bits"]:
        bits = codec["bits"][-1]
    q = max(codec["q_min"], min(codec["q_max"], int(e.get("quality", codec["q_default"]))))
    preset = str(e.get("preset") or codec["preset_default"])
    if preset not in codec["presets"]:   # e.g. leftover preset from a different encoder
        preset = codec["preset_default"]
    container = e.get("container", "mkv")

    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostats", "-y",
           "-f", "yuv4mpegpipe", "-i", "-"]
    keep_extras = e.get("audio", "copy") != "none" or e.get("subs", "copy") != "none"
    if keep_extras:
        cmd += ["-i", source_file]
    cmd += ["-map", "0:v:0"]
    if e.get("audio", "copy") != "none":
        cmd += ["-map", "1:a?"]
    if e.get("subs", "copy") == "copy" and container == "mkv":
        cmd += ["-map", "1:s?", "-map", "1:t?"]
    elif e.get("subs", "copy") == "copy" and container == "mp4":
        cmd += ["-map", "1:s?"]
    if keep_extras:
        cmd += ["-map_chapters", "1"]

    # video
    if cid == "libx265":
        cmd += ["-c:v", "libx265", "-preset", preset, "-crf", str(q), "-x265-params", "log-level=error"]
    elif cid == "libx264":
        cmd += ["-c:v", "libx264", "-preset", preset, "-crf", str(q)]
    elif cid == "libsvtav1":
        cmd += ["-c:v", "libsvtav1", "-preset", preset, "-crf", str(q)]
    elif cid in ("hevc_amf", "h264_amf"):
        cmd += ["-c:v", cid, "-quality", preset, "-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q), "-qp_b", str(q)]
    elif cid == "av1_amf":
        cmd += ["-c:v", "av1_amf", "-quality", preset, "-rc", "cqp", "-qp_i", str(q), "-qp_p", str(q)]
    elif cid == "ffv1":
        # FFV1 lossless encoding
        cmd += ["-c:v", "ffv1", "-level", str(q)]
        # Set pixel format based on bit depth
        if bits <= 8:
            pix = "yuv420p"
        elif bits <= 10:
            pix = "yuv420p10le"
        elif bits <= 12:
            pix = "yuv420p12le"
        elif bits <= 14:
            pix = "yuv420p14le"
        else:
            pix = "yuv420p16le"
        cmd += ["-pix_fmt", pix]
        cs, cp, ct = FF_MATRIX.get(matrix, FF_MATRIX["709"])
        cmd += ["-colorspace", cs, "-color_primaries", cp, "-color_trc", ct, "-color_range", "tv"]
        # Skip the normal pixel format setting since we already did it above
        cmd.append(out_file)
        return cmd

    is_amf = cid.endswith("_amf")
    pix = ("p010le" if is_amf else "yuv420p10le") if bits == 10 else "yuv420p"
    cmd += ["-pix_fmt", pix]
    cs, cp, ct = FF_MATRIX.get(matrix, FF_MATRIX["709"])
    cmd += ["-colorspace", cs, "-color_primaries", cp, "-color_trc", ct, "-color_range", "tv"]

    # audio / subs
    a = e.get("audio", "copy")
    if a == "copy":
        cmd += ["-c:a", "copy"]
    elif a == "aac":
        cmd += ["-c:a", "aac", "-b:a", f"{int(e.get('audio_bitrate', 192))}k"]
    elif a == "opus":
        cmd += ["-c:a", "libopus", "-b:a", f"{int(e.get('audio_bitrate', 192))}k"]
    if e.get("subs", "copy") == "copy":
        cmd += ["-c:s", "copy" if container == "mkv" else "mov_text"]
        if container == "mkv":
            cmd += ["-c:t", "copy"]

    if e.get("extra"):
        cmd += shlex.split(e["extra"], posix=False)
    cmd.append(out_file)
    return cmd

def build_preview_ffmpeg(ffmpeg: str, out_png: str, matrix: str) -> list[str]:
    m = SWS_MATRIX.get(matrix, "bt709")
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "yuv4mpegpipe", "-i", "-",
            "-frames:v", "1", "-vf", f"scale=in_color_matrix={m}:in_range=tv,format=rgb24", out_png]

# --------------------------------------------------------------------------------------
# Environment probe script (run through vspipe -i)
# --------------------------------------------------------------------------------------
PROBE_SCRIPT = '''\
import json, shutil, importlib.util, vapoursynth as vs
core = vs.core
res = {}
try:
    res["plugins"] = sorted({p.namespace for p in core.plugins()})
except Exception:
    res["plugins"] = sorted(core.get_plugins().keys()) if hasattr(core, "get_plugins") else []
try:
    res["vs_version"] = str(core.version()).splitlines()[0]
except Exception:
    res["vs_version"] = "unknown"
res["pymods"] = {m: (importlib.util.find_spec(m) is not None) for m in
                 ("vsmlrt", "havsfunc", "mvsfunc", "vstools", "vsdenoise", "onnx", "numpy")}
res["backends"] = []
res["vsmlrt_path"] = None
try:
    import vsmlrt
    res["vsmlrt_path"] = getattr(vsmlrt, "__file__", None)
    res["backends"] = [n for n in ("MIGX", "ORT_DML", "NCNN_VK", "ORT_CUDA", "TRT", "OV_GPU", "OV_CPU", "ORT_CPU")
                       if hasattr(vsmlrt.Backend, n)]
except Exception as e:
    res["vsmlrt_error"] = str(e)
res["migraphx_driver"] = shutil.which("migraphx-driver")
out = globals().get("out")
if out:
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f)
core.std.BlankClip(width=64, height=64, length=1).set_output()
'''
