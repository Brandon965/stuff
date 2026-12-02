"""
vsgen.py - registries (filters, backends, codecs) and VapourSynth script / ffmpeg command generation.

Everything the UI shows (filter list, backend list, codec list) comes from the registries below, so
adding a filter or backend is a data change, not a UI change.

Custom filters: drop a `custom_filters.json` next to this file (see README) using the same shape as the
FILTERS entries below; they are merged in at start-up.
"""
from __future__ import annotations

import json
import os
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


FILTERS["bm3d"] = {
    "name": "Denoise (BM3D, CPU)",
    "desc": "BM3D (vapoursynth-bm3d, plugin API 4). CPU only, so slow on large frames; best as a PRE filter (denoise, then "
            "upscale). On YUV only the luma plane is denoised (chroma is kept). Needs the bm3d plugin and "
            "libfftw3f-3.dll (Settings > Set up components installs both). Temporal radius > 0 uses V-BM3D and is much slower.",
    "plugin": "bm3d",
    "params": [
        {"key": "sigma", "label": "Sigma (strength)", "type": "float", "default": 3.0, "min": 0, "step": 0.5},
        {"key": "profile", "label": "Profile", "type": "select", "default": "fast",
         "options": ["fast", "lc", "np", "high", "vn"]},
        {"key": "radius", "label": "Temporal radius (0 = spatial only, max 16)", "type": "int", "default": 0, "min": 0, "max": 16},
        {"key": "final", "label": "Second (final) pass: better quality, ~2x slower", "type": "bool", "default": True},
        {"key": "block_step", "label": "Block step override (0 = profile default; lower = slower, fewer artifacts)",
         "type": "int", "default": 0, "min": 0, "max": 8},
        {"key": "bm_range", "label": "Block-match range override (0 = profile default)", "type": "int", "default": 0, "min": 0, "max": 64},
    ],
    "code": (
        "# BM3D: YUV -> denoise luma only (chroma kept); RGB goes through OPP; gray as is. Runs on 32-bit float.\n"
        "_bm_f = clip.format\n"
        "_bm_rgb = _bm_f.color_family == vs.RGB\n"
        "_bm_src = core.std.ShufflePlanes(clip, 0, vs.GRAY) if _bm_f.color_family == vs.YUV else clip\n"
        "if _bm_rgb:\n"
        "    _bm_in = core.bm3d.RGB2OPP(core.resize.Point(_bm_src, format=vs.RGBS), sample=1)\n"
        "    _bm_kw = dict(profile=$profile, sigma=[$sigma] * 3, matrix=100)\n"
        "else:\n"
        "    _bm_in = core.resize.Point(_bm_src, format=vs.GRAYS)\n"
        "    _bm_kw = dict(profile=$profile, sigma=[$sigma])\n"
        "if $block_step:\n"
        "    _bm_kw['block_step'] = $block_step\n"
        "if $bm_range:\n"
        "    _bm_kw['bm_range'] = $bm_range\n"
        "if $radius > 0:\n"
        "    _bm_o = core.bm3d.VAggregate(core.bm3d.VBasic(_bm_in, radius=$radius, **_bm_kw), radius=$radius, sample=1)\n"
        "    if $final:\n"
        "        _bm_o = core.bm3d.VAggregate(core.bm3d.VFinal(_bm_in, ref=_bm_o, radius=$radius, **_bm_kw), radius=$radius, sample=1)\n"
        "else:\n"
        "    _bm_o = core.bm3d.Basic(_bm_in, **_bm_kw)\n"
        "    if $final:\n"
        "        _bm_o = core.bm3d.Final(_bm_in, ref=_bm_o, **_bm_kw)\n"
        "if _bm_rgb:\n"
        "    _bm_o = core.bm3d.OPP2RGB(_bm_o, sample=1)\n"
        "    clip = core.resize.Point(_bm_o, format=_bm_f.id, dither_type='error_diffusion')\n"
        "else:\n"
        "    _bm_o = core.resize.Point(_bm_o, format=_bm_src.format.id, dither_type='error_diffusion')\n"
        "    clip = core.std.ShufflePlanes([_bm_o, clip, clip], [0, 1, 2], vs.YUV) if _bm_f.color_family == vs.YUV else _bm_o"
    ),
}

FILTERS["bm3dvk2"] = {
    "name": "Denoise (BM3D, GPU / Vulkan)",
    "desc": "BM3D on the GPU through Vulkan (vapoursynth-bm3dvk2): works on AMD, NVIDIA and Intel, much faster than the "
            "CPU version. Best as a PRE filter (denoise, then upscale). On YUV only the luma plane is denoised (chroma "
            "is kept). Needs a Vulkan 1.4 driver with subgroup support. Temporal radius > 0 is V-BM3D (slower, more VRAM). "
            "Settings > Set up components installs it.",
    "plugin": "bm3dvk2",
    "params": [
        {"key": "sigma", "label": "Sigma (strength)", "type": "float", "default": 3.0, "min": 0, "step": 0.5},
        {"key": "profile", "label": "Profile", "type": "select", "default": "fast",
         "options": ["fast", "lc", "np", "high", "vn"]},
        {"key": "radius", "label": "Temporal radius (0 = spatial only)", "type": "int", "default": 0, "min": 0, "max": 16},
        {"key": "final", "label": "Second (final) pass: better quality, ~2x slower", "type": "bool", "default": True},
        {"key": "block_step", "label": "Block step override (0 = profile default; lower = slower, fewer artifacts)",
         "type": "int", "default": 0, "min": 0, "max": 8},
        {"key": "bm_range", "label": "Block-match range override (0 = profile default)", "type": "int", "default": 0, "min": 0, "max": 64},
    ],
    "code": (
        "# BM3D (Vulkan): YUV -> denoise luma only (chroma kept); RGB and gray as is. Runs on 32-bit float.\n"
        "_bm_f = clip.format\n"
        "_bm_rgb = _bm_f.color_family == vs.RGB\n"
        "_bm_src = core.std.ShufflePlanes(clip, 0, vs.GRAY) if _bm_f.color_family == vs.YUV else clip\n"
        "_bm_in = core.resize.Point(_bm_src, format=vs.RGBS if _bm_rgb else vs.GRAYS)\n"
        "_bm_kw = dict(profile=$profile, sigma=[$sigma] * 3 if _bm_rgb else [$sigma], radius=$radius)\n"
        "if $block_step:\n"
        "    _bm_kw['block_step'] = $block_step\n"
        "if $bm_range:\n"
        "    _bm_kw['bm_range'] = $bm_range\n"
        "_bm_o = core.bm3dvk2.BM3D(_bm_in, **_bm_kw)\n"
        "if $final:\n"
        "    _bm_o = core.bm3dvk2.BM3D(_bm_in, ref=_bm_o, **_bm_kw)\n"
        "if _bm_rgb:\n"
        "    clip = core.resize.Point(_bm_o, format=_bm_f.id, dither_type='error_diffusion')\n"
        "else:\n"
        "    _bm_o = core.resize.Point(_bm_o, format=_bm_src.format.id, dither_type='error_diffusion')\n"
        "    clip = core.std.ShufflePlanes([_bm_o, clip, clip], [0, 1, 2], vs.YUV) if _bm_f.color_family == vs.YUV else _bm_o"
    ),
}

FILTERS["temporalfix_model"] = {
    "name": "Temporal fix (AI model)",
    "desc": "vs_temporalfix: removes the frame-to-frame flicker/'fizzle' that image upscalers leave on video. Use as a "
            "POST filter (after the upscale). Needs vs_temporalfix (installed by Settings > Set up components). DirectML works on AMD (Windows); "
            "CUDA/TensorRT need NVIDIA. Runs on RGBH: converted there and back automatically.",
    "pymod": "vs_temporalfix",
    "params": [
        {"key": "strength", "label": "Strength (0-3; higher resolution needs more)", "type": "float", "default": 2.0,
         "min": 0, "max": 3, "step": 0.1},
        {"key": "backend", "label": "Backend", "type": "select", "default": "directml",
         "options": ["directml", "cuda", "tensorrt", "cpu"]},
        {"key": "tiles", "label": "Tiles (more = less VRAM, slower)", "type": "int", "default": 1, "min": 1, "max": 8},
        {"key": "gpu_id", "label": "GPU", "type": "int", "default": 0, "min": 0, "max": 7},
        {"key": "num_streams", "label": "Streams (TensorRT only)", "type": "int", "default": 1, "min": 1, "max": 8},
        {"key": "exclude", "label": "Exclude frame ranges, e.g. [10 20] [600 900]", "type": "text", "default": ""},
    ],
    "code": (
        "import vs_temporalfix\n"
        "_tf_f = clip.format\n"
        "if _tf_f.color_family == vs.RGB:\n"
        "    _tf = core.resize.Point(clip, format=vs.RGBH)\n"
        "else:\n"
        "    _tf = core.resize.Bicubic(clip, format=vs.RGBH, matrix_in_s=_MX)\n"
        "_tf = vs_temporalfix.model(_tf, strength=$strength, exclude=$exclude or None, backend=$backend, "
        "tiles=$tiles, num_streams=$num_streams, gpu_id=$gpu_id)\n"
        "if _tf_f.color_family == vs.RGB:\n"
        "    clip = core.resize.Point(_tf, format=_tf_f.id)\n"
        "else:\n"
        "    clip = core.resize.Bicubic(_tf, format=_tf_f.id, matrix_s=_MX, dither_type='error_diffusion')"
    ),
}
FILTERS["temporalfix_classic"] = {
    "name": "Temporal fix (classic, CPU)",
    "desc": "vs_temporalfix classic: the original CPU version. Harder to tune and only really good on 2D animation. "
            "Crop black borders first (they cause ghosting). Use as a POST filter. Needs vs_temporalfix (installed by Settings > Set up components).",
    "pymod": "vs_temporalfix",
    "params": [
        {"key": "strength", "label": "Strength (400-700 is typical)", "type": "float", "default": 500.0, "min": 0, "step": 10},
        {"key": "tr", "label": "Temporal radius (frames averaged)", "type": "int", "default": 6, "min": 1, "max": 20},
        {"key": "denoise", "label": "Also remove leftover grain/flicker", "type": "bool", "default": False},
        {"key": "exclude", "label": "Exclude frame ranges, e.g. [10 20] [600 900]", "type": "text", "default": ""},
        {"key": "debug", "label": "Debug (show unfixed areas in pink)", "type": "bool", "default": False},
    ],
    "code": ("import vs_temporalfix\n"
             "clip = vs_temporalfix.classic(clip, strength=$strength, tr=$tr, denoise=$denoise, "
             "exclude=$exclude or None, debug=$debug)"),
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
            {"key": "force_rebuild", "label": "Force rebuild (delete the cached program first)", "type": "bool", "default": False},
            # vsmlrt runs migraphx-driver with env=custom_env, which is EMPTY by default. Hand it our environment so
            # PATH (HIP DLLs), TEMP and the Settings > extra environment variables (ROCM_PATH, HSA_*) reach the compile
            # step. (No "Device" option: vsmlrt raises unless device_id is 0 for MIGraphX.)
            {"key": "custom_env", "label": "env", "type": "code", "default": "dict(os.environ)", "hidden": True},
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
FFV1_PROFILES = {
    # all: FFV1 version 3, intra-only (-g 1), per-slice CRC so corruption is detectable, sliced for multithreading
    "archival": ["-level", "3", "-coder", "1", "-context", "1", "-g", "1", "-slices", "24", "-slicecrc", "1"],
    "fast": ["-level", "3", "-coder", "0", "-g", "1", "-slices", "24", "-slicecrc", "1"],
}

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
    {"id": "ffv1", "name": "FFV1 (lossless, CPU)", "q_label": "Lossless", "q_default": 0, "q_min": 0, "q_max": 0,
     "presets": list(FFV1_PROFILES), "preset_default": "archival", "bits": [8, 10],
     "containers": ["mkv"], "lossless": True,
     "note": "Lossless and intra-only: files are very large (often 5-20x an x265 encode), but it is the right "
             "choice for an intermediate you will edit or re-encode later. 'archival' = range coder (smaller), "
             "'fast' = Golomb-Rice coder (much quicker, bigger). Matroska only."},
]
CODEC_BY_ID = {c["id"]: c for c in CODECS}


def effective_container(cfg: dict) -> str:
    """The container actually used: the chosen one if the codec can go in it, else the codec's first choice
    (e.g. FFV1 cannot be muxed into MP4)."""
    e = _merge_cfg(cfg)["encode"]
    codec = CODEC_BY_ID.get(e.get("codec"), CODECS[0])
    allowed = codec.get("containers", ["mkv", "mp4"])
    c = e.get("container", "mkv")
    return c if c in allowed else allowed[0]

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
import os, sys, json, vapoursynth as vs
core = vs.core

# Folders the UI installed Python helpers into (e.g. vsmlrt.py). Embedded Python ignores PYTHONPATH.
for _p in filter(None, os.environ.get("VSU_PYPATH", "").split(os.pathsep)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Plugins the UI installed: load them explicitly in case this VapourSynth build does not autoload that folder.
_pd = os.environ.get("VSU_PLUGDIR")
_plug_errors = {}
if _pd and os.path.isdir(_pd):
    for _f in sorted(os.listdir(_pd)):
        if _f.lower().endswith(".dll"):
            try:
                core.std.LoadPlugin(os.path.join(_pd, _f))
            except Exception as _e:   # already autoloaded, or a support DLL that is not a plugin
                _plug_errors[_f] = str(_e).strip()

def _log(*a):
    # NEVER print() to stdout here: vspipe sends the video stream on stdout.
    sys.stderr.write(" ".join(str(x) for x in a) + "\\n"); sys.stderr.flush()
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

MXR_HELPER = '''\
def _drop_mxr(path, shape, b):
    # "Force rebuild": delete the cached MIGraphX program so vsmlrt compiles it again
    import inspect, tempfile
    try:
        f = vsmlrt.get_mxr_path
        kw = dict(network_path=path, opt_shapes=shape, fp16=b.fp16, fast_math=b.fast_math,
                  exhaustive_tune=b.exhaustive_tune, device_id=b.device_id, short_path=b.short_path)
        if "bf16" in inspect.signature(f).parameters:
            kw["bf16"] = getattr(b, "bf16", False)
        p = f(**kw)
        for q in (p, os.path.join(tempfile.gettempdir(), os.path.splitdrive(p)[1][1:])):
            if os.path.exists(q):
                os.remove(q)
                _log("[vsgen] removed cached MIGraphX program", q)
    except Exception as e:
        _log("[vsgen] could not clear the MIGraphX cache:", e)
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


# --------------------------------------------------------------------------------------
# ONNX input inspection (no `onnx` package needed: reads just the protobuf fields we need)
# --------------------------------------------------------------------------------------
_CHANNEL_CACHE: dict = {}


def _pb_varint(buf, i):
    shift = v = 0
    while True:
        b = buf[i]
        i += 1
        v |= (b & 0x7F) << shift
        if not b & 0x80:
            return v, i
        shift += 7


def _pb_fields(buf, start, end):
    """Yield (field_number, wire_type, value) of one protobuf message; length-delimited values come back as (start, end)."""
    i = start
    while i < end:
        key, i = _pb_varint(buf, i)
        fn, wt = key >> 3, key & 7
        if wt == 0:
            v, i = _pb_varint(buf, i)
            yield fn, wt, v
        elif wt == 2:
            n, i = _pb_varint(buf, i)
            yield fn, wt, (i, i + n)
            i += n
        elif wt == 1:
            yield fn, wt, (i, i + 8)
            i += 8
        elif wt == 5:
            yield fn, wt, (i, i + 4)
            i += 4
        else:
            raise ValueError("unsupported protobuf wire type")


def _pb_blobs(buf, start, end):
    """Only the length-delimited fields of a message: (field_number, (start, end))."""
    for fn, wt, v in _pb_fields(buf, start, end):
        if wt == 2:
            yield fn, v


def onnx_input_shape(path: str) -> list | None:
    """Shape of the first real (non-initializer) 4-D graph input as [N, C, H, W]; symbolic/dynamic dims are None.
    Layout: ModelProto.graph(7) -> GraphProto.input(11) = ValueInfoProto{name(1), type(2)} ->
    TypeProto.tensor_type(1) -> Tensor.shape(2) -> TensorShapeProto.dim(1) -> Dimension.dim_value(1)."""
    import mmap
    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
            graph = next((span for fn, span in _pb_blobs(buf, 0, len(buf)) if fn == 7), None)
            if graph is None:
                return None
            inits, inputs = set(), []
            for fn, span in _pb_blobs(buf, *graph):
                if fn == 5:                                    # initializer: TensorProto.name = field 8
                    inits.update(bytes(buf[a:b]) for f2, (a, b) in _pb_blobs(buf, *span) if f2 == 8)
                elif fn == 11:
                    inputs.append(span)
            for span in inputs:
                name, shape = b"", None
                for f2, sp2 in _pb_blobs(buf, *span):
                    if f2 == 1:
                        name = bytes(buf[sp2[0]:sp2[1]])
                    elif f2 == 2:
                        for f3, sp3 in _pb_blobs(buf, *sp2):               # tensor_type
                            if f3 != 1:
                                continue
                            for f4, sp4 in _pb_blobs(buf, *sp3):           # shape
                                if f4 != 2:
                                    continue
                                shape = []
                                for f5, sp5 in _pb_blobs(buf, *sp4):       # dim
                                    if f5 == 1:
                                        shape.append(next((v for f6, w6, v in _pb_fields(buf, *sp5)
                                                           if f6 == 1 and w6 == 0), None))
                if name not in inits and shape is not None and len(shape) == 4:
                    return shape
    except (OSError, ValueError, IndexError):
        pass
    return None


def onnx_op_types(path: str) -> set[str]:
    """Operator types used by the top-level graph (ModelProto.graph(7) -> GraphProto.node(1) -> NodeProto.op_type(4))."""
    import mmap
    ops: set[str] = set()
    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
            graph = next((span for fn, span in _pb_blobs(buf, 0, len(buf)) if fn == 7), None)
            if graph is None:
                return ops
            for fn, span in _pb_blobs(buf, *graph):
                if fn == 1:
                    for f2, (a, b) in _pb_blobs(buf, *span):
                        if f2 == 4:
                            ops.add(bytes(buf[a:b]).decode("ascii", "replace"))
    except (OSError, ValueError, IndexError):
        pass
    return ops


# Ops the NCNN backend's built-in ONNX converter rejects ("Shape/Mod not supported yet"). They show up in models
# exported with dynamic shapes (typically transformer / Swin-style networks).
NCNN_UNSUPPORTED_OPS = ("Shape", "Mod")


def model_frames_in(path: str) -> int:
    """How many consecutive RGB frames the model takes per inference: input channels / 3 (1 for ordinary models).
    e.g. a 1x27xHxW model is a 9-frame video model. Unknown / not a multiple of 3 -> 1."""
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return 1
    if key not in _CHANNEL_CACHE:
        shape = onnx_input_shape(path)
        ch = shape[1] if shape else None
        _CHANNEL_CACHE[key] = ch // 3 if ch and ch > 3 and ch % 3 == 0 else 1
    return _CHANNEL_CACHE[key]


_NAME_CACHE: dict = {}


def onnx_input_name(path: str) -> str | None:
    """Name of the first real (non-initializer) graph input. vsmlrt.inference() assumes it is called "input" and
    hands that name to migraphx-driver (--input-dim @input ...) / trtexec, so models exported with another name
    would fail to compile. vsmlrt can look it up itself, but only with the `onnx` package, which the portable
    build does not have."""
    import mmap
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return None
    if key in _NAME_CACHE:
        return _NAME_CACHE[key]
    name = None
    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
            graph = next((span for fn, span in _pb_blobs(buf, 0, len(buf)) if fn == 7), None)
            if graph is not None:
                inits, inputs = set(), []
                for fn, span in _pb_blobs(buf, *graph):
                    if fn == 5:
                        inits.update(bytes(buf[a:b]) for f2, (a, b) in _pb_blobs(buf, *span) if f2 == 8)
                    elif fn == 11:
                        inputs.append(span)
                for span in inputs:
                    nm = next((bytes(buf[a:b]) for f2, (a, b) in _pb_blobs(buf, *span) if f2 == 1), None)
                    if nm and nm not in inits:
                        name = nm.decode("utf-8")
                        break
    except (OSError, ValueError, IndexError, UnicodeDecodeError):
        name = None
    _NAME_CACHE[key] = name
    return name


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
        # "Force rebuild" is not a vsmlrt option: implemented here (see MXR_HELPER)
        force_rebuild = kw.pop("force_rebuild", "False") == "True"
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
        win = model_frames_in(model_path)
        src_arg = "clip"
        if win > 1:
            # Video model (input channels = 3 x frames): feed a sliding window of consecutive frames. vsmlrt
            # concatenates the planes of the clips in the list. The ends are padded by repeating the first/last frame.
            before, after = win // 2, win - 1 - win // 2
            L.append(f"# model takes {win} frames ({win * 3} channels): window = frames n-{before} .. n+{after}")
            L.append("_n = clip.num_frames")
            pad = "clip"
            if before:
                pad = f"clip[0] * {before} + {pad}"
            if after:
                pad = f"{pad} + clip[-1] * {after}"
            L.append(f"_padded = {pad}")
            L.append(f"_window = [_padded[_i:_i + _n] for _i in range({win})]")
            src_arg = "_window"
        in_name = onnx_input_name(model_path)
        in_arg = f", input_name={in_name!r}" if in_name else ""
        if force_rebuild and backend["id"] == "migx":
            L.append(MXR_HELPER)
            L.append(f"_drop_mxr({model_path!r}, {f'({tile}, {tile})' if tile > 0 else '(clip.width, clip.height)'}, _backend_obj)")
        if tile > 0:
            L.append(f"clip = vsmlrt.inference({src_arg}, {model_path!r}, overlap=({overlap}, {overlap}), "
                     f"tilesize=({tile}, {tile}), backend=_backend_obj{in_arg})")
        else:
            L.append(f"clip = vsmlrt.inference({src_arg}, {model_path!r}, backend=_backend_obj{in_arg})")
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
    container = effective_container(cfg)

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
        cmd += ["-c:v", "ffv1", *FFV1_PROFILES[preset]]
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
import os, sys, json, shutil, importlib.util, vapoursynth as vs
core = vs.core
for _p in filter(None, os.environ.get("VSU_PYPATH", "").split(os.pathsep)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Plugins the UI installed: load them explicitly in case this VapourSynth build does not autoload that folder.
_pd = os.environ.get("VSU_PLUGDIR")
_plug_errors = {}
if _pd and os.path.isdir(_pd):
    for _f in sorted(os.listdir(_pd)):
        if _f.lower().endswith(".dll"):
            try:
                core.std.LoadPlugin(os.path.join(_pd, _f))
            except Exception as _e:   # already autoloaded, or a support DLL that is not a plugin
                _plug_errors[_f] = str(_e).strip()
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
                 ("vsmlrt", "havsfunc", "mvsfunc", "vstools", "vsdenoise", "vs_temporalfix", "onnx", "numpy")}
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
res["plugin_dir"] = _pd
res["plugin_files"] = sorted(os.listdir(_pd)) if _pd and os.path.isdir(_pd) else []
# load errors of OUR plugin DLLs ("already loaded" just means autoload got there first)
res["plugin_errors"] = {k: v for k, v in _plug_errors.items()
                        if k.lower().startswith(("vs", "bestsource")) and "already" not in v.lower()}
out = globals().get("out")
if out:
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f)
core.std.BlankClip(width=64, height=64, length=1).set_output()
'''
