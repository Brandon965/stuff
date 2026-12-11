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
import re
import shlex
from pathlib import Path
from string import Template

BASE = Path(__file__).parent

# Still images the UI accepts as input. BestSource opens them (through FFmpeg) as a one-frame clip, and the result is
# written back as a PNG with the vsfpng plugin (core.fpng), so images need those two plugins and nothing else.
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".jp2", ".jxl", ".gif")


def is_image(path: str) -> bool:
    return Path(str(path or "")).suffix.lower() in IMAGE_EXTS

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
        "desc": "Keep only frames start..end (end 0 = until the last frame). The `original` clip used by Custom code and "
                "Restore original detail is trimmed the same way, so frames stay aligned.",
        "params": [
            {"key": "start", "label": "Start", "type": "int", "default": 0, "min": 0},
            {"key": "end", "label": "End", "type": "int", "default": 0, "min": 0},
        ],
        "code": "_e = $end if $end > 0 else None\nclip = clip[$start:_e]\noriginal = original[$start:_e]",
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
    "autocrop": {
        "name": "Auto crop",
        "desc": "Centre-crops the frame to a target size. It only ever removes pixels (it never pads or resizes): a "
                "dimension that is already that size or smaller is left alone. Modes: Source size x scale (the "
                "original size times a scale; 0 = the scale the pipeline actually applied), Original size (back to the "
                "source's width and height, e.g. to undo padding), Size / box (a wanted width x height, from the list or "
                "custom), Height only / Width only (the other side stays), Percent (of the current size) or Aspect ratio "
                "(crop to e.g. 4:3 or 16:9 as large as possible). Sizes keep the chroma alignment, so an odd leftover "
                "pixel can remain on 4:2:0 video. Use as a POST filter to undo padding, or anywhere to trim borders.",
        "params": [
            {"key": "mode", "label": "Mode", "type": "select", "default": "Source size x scale",
             "options": ["Source size x scale", "Original size", "Size / box", "Height only", "Width only", "Percent",
                         "Aspect ratio"]},
            {"key": "scale", "label": "Scale (Source size x scale; 0 = auto)", "type": "float", "default": 0, "min": 0, "step": 0.5},
            {"key": "box", "label": "Size / box", "type": "select", "default": "custom",
             "options": ["custom", "640x480", "640x512", "720x480", "720x540", "720x576", "768x512", "768x576",
                         "896x512", "960x768", "1024x768", "1280x768", "1472x1088", "1920x1088"]},
            {"key": "bw", "label": "Custom width", "type": "int", "default": 1920, "min": 2},
            {"key": "bh", "label": "Custom height", "type": "int", "default": 1080, "min": 2},
            {"key": "value", "label": "Height / Width in px, or Percent", "type": "int", "default": 1080, "min": 1},
            {"key": "arw", "label": "Aspect ratio, width part", "type": "int", "default": 16, "min": 1},
            {"key": "arh", "label": "Aspect ratio, height part", "type": "int", "default": 9, "min": 1},
        ],
        "code": (
            "_ac_mode = $mode\n"
            "_ac_box = $box\n"
            "if _ac_mode == 'Source size x scale':\n"
            "    _ac_s = $scale if $scale > 0 else (clip.width / _pre_w if '_pre_w' in globals() else 1.0)\n"
            "    _ac_tw, _ac_th = int(round(_src_w * _ac_s)), int(round(_src_h * _ac_s))\n"
            "elif _ac_mode == 'Original size':\n"
            "    _ac_tw, _ac_th = _src_w, _src_h\n"
            "elif _ac_mode == 'Size / box':\n"
            "    _ac_tw, _ac_th = (($bw, $bh) if _ac_box == 'custom' else tuple(int(v) for v in _ac_box.split('x')))\n"
            "elif _ac_mode == 'Height only':\n"
            "    _ac_tw, _ac_th = clip.width, $value\n"
            "elif _ac_mode == 'Width only':\n"
            "    _ac_tw, _ac_th = $value, clip.height\n"
            "elif _ac_mode == 'Percent':\n"
            "    _ac_tw, _ac_th = int(round(clip.width * $value / 100.0)), int(round(clip.height * $value / 100.0))\n"
            "else:\n"
            "    _ac_ar = $arw / $arh\n"
            "    if clip.width / clip.height > _ac_ar:\n"
            "        _ac_tw, _ac_th = int(round(clip.height * _ac_ar)), clip.height\n"
            "    else:\n"
            "        _ac_tw, _ac_th = clip.width, int(round(clip.width / _ac_ar))\n"
            "_ac_sw, _ac_sh = 1 << clip.format.subsampling_w, 1 << clip.format.subsampling_h\n"
            "_ac_dx = max(clip.width - _ac_tw, 0) // _ac_sw * _ac_sw\n"
            "_ac_dy = max(clip.height - _ac_th, 0) // _ac_sh * _ac_sh\n"
            "if _ac_dx or _ac_dy:\n"
            "    _ac_l, _ac_t = _ac_dx // 2 // _ac_sw * _ac_sw, _ac_dy // 2 // _ac_sh * _ac_sh\n"
            "    clip = core.std.Crop(clip, left=_ac_l, right=_ac_dx - _ac_l, top=_ac_t, bottom=_ac_dy - _ac_t)"
        ),
    },
    "knlm": {
        "name": "Denoise (KNLMeansCL)",
        "desc": "GPU (OpenCL) non-local means. Runs on the same GPU as the model, so it can slow things down. Needs the KNLMeansCL plugin (Settings > Plugins & filters).",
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
    "resizefit": {
        "name": "Resize within source (keeps aspect, never upscales)",
        "desc": "Resizes the frame it receives while keeping its aspect ratio, and never makes it larger than it is "
                "(unless you allow that). E.g. 768x576 -> 720x540 with Height 540. Modes: Height or Width (the other "
                "side follows the aspect ratio), Percent of the current size, or Fit in box (the largest size that fits "
                "a box such as a model's static input size; Pad adds black bars to reach the exact box). Sizes are "
                "rounded to the chosen multiple (8 or 16 suit static-shape ONNX models). Use it as a PRE filter to "
                "shrink the source before upscaling, or as a POST filter to shrink the result.",
        "params": [
            {"key": "mode", "label": "Mode", "type": "select", "default": "Height",
             "options": ["Height", "Width", "Percent", "Fit in box"]},
            {"key": "value", "label": "Height / Width in px, or Percent", "type": "int", "default": 540, "min": 1},
            {"key": "box", "label": "Box (Fit in box)", "type": "select", "default": "768x576",
             "options": ["custom", "640x480", "640x512", "720x480", "720x540", "720x576", "768x512", "768x576",
                         "896x512", "960x768", "1024x768", "1280x768", "1472x1088", "1920x1088"]},
            {"key": "bw", "label": "Custom box width", "type": "int", "default": 768, "min": 2},
            {"key": "bh", "label": "Custom box height", "type": "int", "default": 576, "min": 2},
            {"key": "mult", "label": "Round sizes to a multiple of", "type": "select", "default": "2",
             "options": ["2", "4", "8", "16", "32"]},
            {"key": "pad", "label": "Pad with black to the exact box (Fit in box)", "type": "bool", "default": False},
            {"key": "upscale", "label": "Allow making the frame larger", "type": "bool", "default": False},
            {"key": "kernel", "label": "Kernel", "type": "select", "default": "Spline36",
             "options": ["Point", "Bilinear", "Bicubic", "Lanczos", "Spline16", "Spline36", "Spline64"]},
        ],
        "code": (
            "_rf_w, _rf_h = clip.width, clip.height\n"
            "_rf_m = max(int($mult), 1 << clip.format.subsampling_w, 1 << clip.format.subsampling_h)\n"
            "_rf_box = $box\n"
            "_rf_bw, _rf_bh = (($bw, $bh) if _rf_box == 'custom' else tuple(int(v) for v in _rf_box.split('x')))\n"
            "_rf_mode = $mode\n"
            "if _rf_mode == 'Height':\n"
            "    _rf_s = $value / _rf_h\n"
            "elif _rf_mode == 'Width':\n"
            "    _rf_s = $value / _rf_w\n"
            "elif _rf_mode == 'Percent':\n"
            "    _rf_s = $value / 100.0\n"
            "else:\n"
            "    _rf_s = min(_rf_bw / _rf_w, _rf_bh / _rf_h)\n"
            "if not $upscale:\n"
            "    _rf_s = min(_rf_s, 1.0)\n"
            "_rf_fit = _rf_mode == 'Fit in box'      # a box is a limit, so round down; otherwise round to the nearest multiple\n"
            "_rf_r = (lambda v: int(v) // _rf_m * _rf_m) if _rf_fit else (lambda v: int(round(v / _rf_m)) * _rf_m)\n"
            "_rf_nw, _rf_nh = max(_rf_m, _rf_r(_rf_w * _rf_s)), max(_rf_m, _rf_r(_rf_h * _rf_s))\n"
            "if not $upscale:\n"
            "    _rf_nw, _rf_nh = min(_rf_nw, max(_rf_m, _rf_w // _rf_m * _rf_m)), min(_rf_nh, max(_rf_m, _rf_h // _rf_m * _rf_m))\n"
            "if (_rf_nw, _rf_nh) != (_rf_w, _rf_h):\n"
            "    clip = getattr(core.resize, $kernel)(clip, width=_rf_nw, height=_rf_nh)\n"
            "if $pad and _rf_fit and (clip.width < _rf_bw or clip.height < _rf_bh):\n"
            "    _rf_ew, _rf_eh = max(_rf_bw - clip.width, 0) // 2 * 2, max(_rf_bh - clip.height, 0) // 2 * 2\n"
            "    _rf_l, _rf_t = _rf_ew // 2 // (1 << clip.format.subsampling_w) * (1 << clip.format.subsampling_w), _rf_eh // 2 // (1 << clip.format.subsampling_h) * (1 << clip.format.subsampling_h)\n"
            "    if clip.format.color_family == vs.YUV and clip.format.sample_type == vs.INTEGER:      # real black (limited range), not green\n"
            "        _rf_bk = [16 << (clip.format.bits_per_sample - 8)] + [128 << (clip.format.bits_per_sample - 8)] * 2\n"
            "    else:\n"
            "        _rf_bk = [0.0] * clip.format.num_planes\n"
            "    clip = core.std.AddBorders(clip, left=_rf_l, right=_rf_ew - _rf_l, top=_rf_t, bottom=_rf_eh - _rf_t, color=_rf_bk)"),
    },
    "custom": {
        "name": "Custom VapourSynth code",
        "desc": "Your own code. `core`, `vs` and `clip` are available; assign the result back to `clip`. `original` is the source "
                "video as loaded (before any filter, original size and format; only Trim is applied to it so frames stay aligned), "
                "e.g. to compare against or merge with: "
                "`original = core.resize.Spline36(original, clip.width, clip.height, format=clip.format.id)`.",
        "params": [
            {"key": "name", "label": "Name (shown on the filter card; required to save as a filter)", "type": "text", "default": ""},
            {"key": "src", "label": "Code", "type": "code", "default": "# clip = core.std.FlipHorizontal(clip)\n"},
        ],
        "code": "$src",
    },
}


FILTERS["detailblend"] = {
    "name": "Restore original detail (detail mask)",
    "desc": "Blends the original (pre-upscale) video back in where it has detail: a detail mask of the source decides where, "
            "and 'Strength' caps how much. Lower = sharper upscale, higher = more original detail. Use as a POST filter. "
            "Needs vs-jetpack (Settings > Plugins & filters). Uses the same source as Custom code's `original`.",
    "pymod": "vstools",
    "params": [
        {"key": "strength", "label": "Strength (0 = none, 1 = full original where there is detail)", "type": "float",
         "default": 0.3, "min": 0, "max": 1, "step": 0.05},
        {"key": "taps", "label": "Lanczos taps for resizing the original", "type": "int", "default": 4, "min": 1, "max": 16},
    ],
    "code": (
        "from vsmasktools import detail_mask\n"
        "from vstools import get_y\n"
        "# the mask must have the clip's bit depth (MaskedMerge needs the same format or its gray equivalent)\n"
        "_dm_gray = clip.format.replace(color_family=vs.GRAY, subsampling_w=0, subsampling_h=0)\n"
        "_dm_mask = detail_mask(get_y(original))\n"
        "_dm_mask = core.resize.Bilinear(_dm_mask, width=clip.width, height=clip.height, format=_dm_gray.id)\n"
        "_dm_mask = core.std.Expr(_dm_mask, expr='x $strength *')\n"
        "_dm_orig = core.resize.Lanczos(original, width=clip.width, height=clip.height, format=clip.format.id, filter_param_a=$taps)\n"
        "clip = core.std.MaskedMerge(clip, _dm_orig, _dm_mask)"
    ),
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
        "# the Vulkan plugin returns GPU-resident frames: bring them back to the CPU before the CPU resize/dither below\n"
        "try:\n"
        "    _bm_o = core.std.GPUDownload(_bm_o)\n"
        "except (vs.Error, AttributeError):\n"
        "    pass  # already a CPU clip (or this VapourSynth has no GPU clips)\n"
        "if _bm_rgb:\n"
        "    clip = core.resize.Point(_bm_o, format=_bm_f.id, dither_type='error_diffusion')\n"
        "else:\n"
        "    _bm_o = core.resize.Point(_bm_o, format=_bm_src.format.id, dither_type='error_diffusion')\n"
        "    clip = core.std.ShufflePlanes([_bm_o, clip, clip], [0, 1, 2], vs.YUV) if _bm_f.color_family == vs.YUV else _bm_o"
    ),
}

FILTERS["bifrost"] = {
    "name": "Derainbow (Bifrost)",
    "desc": "Temporal derainbowing (vapoursynth-bifrost). Removes rainbow/dot-crawl colour artifacts from composite video "
            "on static areas; moving blocks keep their original chroma. Use as a PRE filter, directly after the source. "
            "Needs 8-16 bit YUV. Rainbows added AFTER telecine: leave 'Interlaced' on and run it before inverse telecine. "
            "Rainbows added BEFORE telecine: fix the telecine first, then turn 'Interlaced' off. "
            "Settings > Set up components installs it.",
    "plugin": "bifrost",
    "params": [
        {"key": "interlaced", "label": "Interlaced (splits fields; off for progressive / already IVTC'd video)", "type": "bool", "default": True},
        {"key": "luma_thresh", "label": "Luma threshold (blocks changing less than this count as static)", "type": "float", "default": 10.0, "min": 0, "step": 1},
        {"key": "variation", "label": "Variation (min chroma change that counts as a rainbow; raise to cut false positives)", "type": "int", "default": 5, "min": 0, "max": 255},
        {"key": "conservative_mask", "label": "Conservative mask (only process detected rainbow pixels)", "type": "bool", "default": False},
        {"key": "blockx", "label": "Block width", "type": "int", "default": 4, "min": 2, "max": 64},
        {"key": "blocky", "label": "Block height", "type": "int", "default": 4, "min": 2, "max": 64},
    ],
    "code": ("clip = core.bifrost.Bifrost(clip, luma_thresh=$luma_thresh, variation=$variation, "
             "conservative_mask=$conservative_mask, interlaced=$interlaced, blockx=$blockx, blocky=$blocky)"),
}
FILTERS["dotkill"] = {
    "name": "Dot crawl removal (DotKill)",
    "desc": "vapoursynth-dotkill. S = purely spatial (luma only, use it AFTER field matching / IVTC, 1-4 iterations). "
            "T = spatio-temporal dot crawl + rainbow remover and Z = pseudo-spatial; both are for NTSC video whose "
            "rainbows were added after 3:2 pulldown and must run BEFORE field matching, with the right cycle offset "
            "(find it by trial and error; 0-4). Needs 8-16 bit 4:2:0 YUV (S also takes gray). Use as a PRE filter. "
            "Settings > Plugins & filters installs it.",
    "plugin": "dotkill",
    "params": [
        {"key": "mode", "label": "Mode", "type": "select", "default": "S (spatial)", "options": ["S (spatial)", "T (spatio-temporal)", "Z (pseudo-spatial)"]},
        {"key": "iterations", "label": "Iterations (S only, 1-4 works best)", "type": "int", "default": 1, "min": 1, "max": 10},
        {"key": "offset", "label": "Pulldown cycle offset (T/Z, 0-4)", "type": "int", "default": 0, "min": 0, "max": 4},
        {"key": "order", "label": "Field order (T/Z; usually 0)", "type": "int", "default": 0, "min": 0, "max": 1},
        {"key": "dupthresh", "label": "Block change threshold (T only, 32-128; 0 = same as Z)", "type": "int", "default": 64, "min": 0, "max": 255},
        {"key": "tratio", "label": "Temporal ratio (T only; higher = less artifacting in motion)", "type": "int", "default": 3, "min": 1, "max": 16},
        {"key": "show", "label": "Show debug overlay (T only)", "type": "bool", "default": False},
    ],
    "code": (
        "_dk = $mode[0]\n"
        "if _dk == 'S':\n"
        "    clip = core.dotkill.DotKillS(clip, iterations=$iterations)\n"
        "elif _dk == 'T':\n"
        "    clip = core.dotkill.DotKillT(clip, order=$order, offset=$offset, dupthresh=$dupthresh, tratio=$tratio, show=$show)\n"
        "else:\n"
        "    clip = core.dotkill.DotKillZ(clip, order=$order, offset=$offset)"
    ),
}
FILTERS["mvdegrain"] = {
    "name": "Denoise (MVTools MDegrain)",
    "desc": "Motion-compensated temporal denoise with vapoursynth-mvtools (Super + Analyse + Degrain1-3). Good for "
            "grain/noise on moving footage; best as a PRE filter (denoise, then upscale). Needs 8-16 bit integer "
            "YUV or gray (not float). Higher temporal radius = stronger but slower. "
            "Settings > Plugins & filters installs it.",
    "plugin": "mv",
    "params": [
        {"key": "tr", "label": "Temporal radius (frames each side, 1-3)", "type": "int", "default": 2, "min": 1, "max": 3},
        {"key": "thsad", "label": "Strength (thsad: higher = more denoise, more blur/ghosting)", "type": "int", "default": 150, "min": 1, "max": 1000},
        {"key": "thsadc", "label": "Chroma strength (thsadc)", "type": "int", "default": 150, "min": 1, "max": 1000},
        {"key": "blksize", "label": "Block size", "type": "select", "default": "16", "options": ["8", "16", "32"]},
        {"key": "pel", "label": "Sub-pixel precision (pel: 1 fast, 2 better)", "type": "select", "default": "2", "options": ["1", "2", "4"]},
        {"key": "search", "label": "Search mode (4 = exhaustive-ish/UMH, 3 = EPZ, 5 = hex)", "type": "int", "default": 4, "min": 0, "max": 5},
        {"key": "planes", "label": "Planes", "type": "select", "default": "YUV", "options": ["Y", "UV", "YUV"]},
    ],
    "code": (
        "_mv_bs = int($blksize)\n"
        "_mv_chroma = $planes != 'Y'\n"
        "_mv_sup = core.mv.Super(clip, pel=int($pel), sharp=2, chroma=_mv_chroma)\n"
        "_mv_vecs = []\n"
        "for _mv_d in range(1, $tr + 1):\n"
        "    for _mv_isb in (True, False):\n"
        "        _mv_vecs.append(core.mv.Analyse(_mv_sup, isb=_mv_isb, delta=_mv_d, blksize=_mv_bs, overlap=_mv_bs // 2, "
        "search=$search, truemotion=True, chroma=_mv_chroma))\n"
        "clip = getattr(core.mv, 'Degrain%d' % $tr)(clip, _mv_sup, *_mv_vecs, thsad=$thsad, thsadc=$thsadc, "
        "plane={'Y': 0, 'UV': 3, 'YUV': 4}[$planes])"
    ),
}
FILTERS["fixchromableeding"] = {
    "name": "Fix chroma bleeding (FixChromaBleedingMod)",
    "desc": "Pulls bleeding colour (mostly red/magenta) back towards edges: shifts the chroma and merges it in through a "
            "mask built from the V plane. Needs integer YUV (8-16 bit). Use as a PRE filter. Bundled with the UI "
            "(vsfuncs/chromableeding.py), nothing to install.",
    "params": [
        {"key": "cx", "label": "Chroma shift X", "type": "int", "default": 4, "min": -32, "max": 32},
        {"key": "cy", "label": "Chroma shift Y", "type": "int", "default": 4, "min": -32, "max": 32},
        {"key": "thr", "label": "Mask threshold (higher = more area treated)", "type": "float", "default": 4.0, "min": 0, "step": 0.5},
        {"key": "strength", "label": "Chroma saturation of the shifted copy", "type": "float", "default": 0.8, "min": 0, "step": 0.1},
        {"key": "blur", "label": "Blur the mask", "type": "bool", "default": False},
    ],
    "code": ("import chromableeding\n"
             "clip = chromableeding.FixChromaBleedingMod(clip, cx=$cx, cy=$cy, thr=$thr, strength=$strength, blur=$blur)"),
}

FILTERS["chromashift"] = {
    "name": "Chroma shift (sub-pixel X/Y)",
    "desc": "Moves only the colour (U/V) planes by a sub-pixel amount; luma is untouched. Fixes chroma that sits off the "
            "edges (misregistered colour, VHS/analogue shifts) when the bleeding fix can't. Amounts are in luma pixels: "
            "positive X = colour moves right, positive Y = down. Typical values are fractions like 0.5 or -1.25. "
            "Needs YUV; other formats pass through unchanged. Use as a PRE filter. Nothing to install.",
    "params": [
        {"key": "x", "label": "Shift X (luma pixels, + = right)", "type": "float", "default": 0.0, "min": -16, "max": 16, "step": 0.05},
        {"key": "y", "label": "Shift Y (luma pixels, + = down)", "type": "float", "default": 0.0, "min": -16, "max": 16, "step": 0.05},
        {"key": "kernel", "label": "Interpolation", "type": "select", "default": "Spline36",
         "options": ["Bicubic", "Spline36", "Lanczos", "Bilinear"]},
    ],
    "code": ("if clip.format.color_family == vs.YUV and clip.format.num_planes == 3:\n"
             "    _cs_dx = $x / (1 << clip.format.subsampling_w)\n"
             "    _cs_dy = $y / (1 << clip.format.subsampling_h)\n"
             "    _cs_f = getattr(core.resize, $kernel)\n"
             "    _cs_p = [core.std.ShufflePlanes(clip, i, vs.GRAY) for i in range(3)]\n"
             "    for _i in (1, 2):\n"
             "        _cs_p[_i] = _cs_f(_cs_p[_i], src_left=-_cs_dx, src_top=-_cs_dy)\n"
             "    clip = core.std.ShufflePlanes(_cs_p, [0, 0, 0], vs.YUV)"),
}

FILTERS["chromasnap"] = {
    "name": "Chroma snap to luma edges (guided)",
    "desc": "Fixes soft, smeared colour (low-resolution chroma from VHS / analogue / old DVD sources) by using the sharp "
            "luma plane as a guide: colour is pulled back onto the black outlines instead of bleeding past them "
            "(a guided filter, built-in VapourSynth functions only, nothing to install). Works best on flat-colour "
            "animation. Runs in 32-bit float and returns the clip in its original format. YUV only; other formats pass "
            "through. Use as a PRE filter; run it before Derainbow/Dot crawl if those struggle with the soft colour. "
            "Tip: set 'Preview' to U or V to look at one colour plane on its own.",
    "params": [
        {"key": "radius", "label": "Radius (luma pixels; about as wide as the colour smear)", "type": "int", "default": 6, "min": 1, "max": 32},
        {"key": "eps", "label": "Edge sensitivity (lower = snaps harder to luma edges, higher = softer)", "type": "float",
         "default": 0.002, "min": 0.00005, "max": 1, "step": 0.0005},
        {"key": "mix", "label": "Strength (0 = original colour, 1 = fully snapped)", "type": "float", "default": 1.0, "min": 0, "max": 1, "step": 0.05},
        {"key": "show", "label": "Preview", "type": "select", "default": "off", "options": ["off", "U", "V"]},
    ],
    "code": ("_gf_f = clip.format\n"
             "if _gf_f.color_family == vs.YUV and _gf_f.num_planes == 3:\n"
             "    _gf_c = core.resize.Spline36(clip, format=vs.YUV444PS, matrix_s=_MX, matrix_in_s=_MX)\n"
             "    _gf_y = core.std.ShufflePlanes(_gf_c, 0, vs.GRAY)\n"
             "    _gf_r = $radius\n"
             "    _gf_box = lambda c: core.std.BoxBlur(c, hradius=_gf_r, vradius=_gf_r)\n"
             "    _gf_mi = _gf_box(_gf_y)\n"
             "    _gf_vi = core.std.Expr([_gf_box(core.std.Expr([_gf_y, _gf_y], 'x y *')), _gf_mi], 'x y y * -')\n"
             "    _gf_out = []\n"
             "    for _gf_n in (1, 2):\n"
             "        _gf_p = core.std.ShufflePlanes(_gf_c, _gf_n, vs.GRAY)\n"
             "        _gf_mp = _gf_box(_gf_p)\n"
             "        _gf_ip = _gf_box(core.std.Expr([_gf_y, _gf_p], 'x y *'))\n"
             "        _gf_a = core.std.Expr([_gf_ip, _gf_mi, _gf_mp, _gf_vi], 'x y z * - a ' + repr($eps) + ' + /')\n"
             "        _gf_b = core.std.Expr([_gf_mp, _gf_a, _gf_mi], 'x y z * -')\n"
             "        _gf_q = core.std.Expr([_gf_box(_gf_a), _gf_y, _gf_box(_gf_b)], 'x y * z +')\n"
             "        _gf_out.append(core.std.Merge(_gf_p, _gf_q, weight=$mix))\n"
             "    if $show == 'off':\n"
             "        _gf_m = core.std.CopyFrameProps(core.std.ShufflePlanes([_gf_y, _gf_out[0], _gf_out[1]], [0, 0, 0], vs.YUV), _gf_c)\n"
             "        clip = core.resize.Spline36(_gf_m, format=_gf_f.id, matrix_s=_MX, matrix_in_s=_MX, dither_type='error_diffusion')\n"
             "    else:\n"
             "        clip = core.std.Expr(_gf_out[0 if $show == 'U' else 1], 'x 0.5 +')"),
}

COLORRESTORE_HELPER = '''\\
def _cr_align(ref, n_out, fps_out, offset, bytime):
    """The reference clip with exactly n_out frames, frame n of it belonging to frame n of the clip (offset frames later;
    by time when the frame rates differ). A still image is repeated."""
    n_ref = ref.num_frames
    if n_ref == 1:
        return core.std.Loop(ref, n_out)
    ratio = 1.0
    if bytime and ref.fps_num and ref.fps_den and fps_out[0] and fps_out[1]:
        ratio = (ref.fps_num / float(ref.fps_den)) / (fps_out[0] / float(fps_out[1]))
    if n_ref == n_out and offset == 0 and abs(ratio - 1.0) < 1e-6:
        return ref
    last = n_ref - 1
    return core.std.FrameEval(core.std.BlankClip(ref, length=n_out),
                              lambda n: ref[min(max(int(round(n * ratio)) + offset, 0), last)])

def _cr_stat_clips(plane):
    f = core.std.Expr(plane, "x 65535 /", format=vs.GRAYS)
    return core.std.PlaneStats(f), core.std.PlaneStats(core.std.Expr(f, "x x *"))

def _cr_match_plane(c, r, strength):
    """Per frame: move the mean and the spread of plane c towards those of plane r (strength 0..1)."""
    c1, c2 = _cr_stat_clips(c)
    r1, r2 = _cr_stat_clips(r)
    def fn(n, f):
        ac, bc = f[0].props["PlaneStatsAverage"], f[1].props["PlaneStatsAverage"]
        ar, br = f[2].props["PlaneStatsAverage"], f[3].props["PlaneStatsAverage"]
        sc = max(bc - ac * ac, 1e-8) ** 0.5
        sr = max(br - ar * ar, 1e-8) ** 0.5
        g = 1.0 + (min(max(sr / sc, 0.25), 4.0) - 1.0) * strength
        d = (ar - ac) * strength
        return core.std.Expr(c, "x 65535 / %r - %r * %r + %r + 65535 *" % (ac, g, ac, d))
    return core.std.FrameEval(c, fn, prop_src=[c1, c2, r1, r2])

def _color_restore(clip, ref_path, mode="chroma", strength=1.0, smooth=0, offset=0, bytime=True,
                   crop=(0, 0, 0, 0), kernel="Spline36", matchluma=False):
    """Bring the colours of `clip` back with an older copy of the same video as the reference. The reference is opened
    separately, cropped, scaled to the clip's size and lined up frame by frame; its colour matrix is converted to the clip's.
      chroma: the colour planes (U, V) of the reference replace those of the clip (the picture stays the clip's own);
      match:  the clip's colour (and optionally brightness) balance is moved towards the reference, frame by frame."""
    import os as _os
    if not _os.path.isfile(ref_path):
        raise RuntimeError("Colour restore: reference file not found: " + str(ref_path))
    f = clip.format
    if f.color_family == vs.GRAY:
        return clip
    if f.color_family == vs.RGB:
        b = core.resize.Spline36(clip, format=vs.YUV444P16, matrix_s=_MX)
    else:
        b = core.resize.Spline36(clip, format=vs.YUV444P16, matrix_s=_MX, matrix_in_s=_MX)
    ref = _load(ref_path, _SRC_PREFER)
    cl, ct, cr_, cb = [int(v) for v in crop]
    kw = dict(width=b.width, height=b.height, format=vs.YUV444P16, matrix_s=_MX)
    if ref.format.color_family != vs.RGB:
        kw["matrix_in_s"] = _matrix(ref, "auto")
    if cl or ct or cr_ or cb:
        kw.update(src_left=cl, src_top=ct, src_width=ref.width - cl - cr_, src_height=ref.height - ct - cb)
    rb = getattr(core.resize, kernel)(ref, **kw)
    rb = _cr_align(rb, b.num_frames, (b.fps_num, b.fps_den), int(offset), bool(bytime))
    if mode == "chroma":
        if smooth > 0:
            rb = core.std.BoxBlur(rb, planes=[1, 2], hradius=int(smooth), vradius=int(smooth))
        out = core.std.Merge(b, core.std.ShufflePlanes([b, rb, rb], [0, 1, 2], vs.YUV), weight=[0, strength, strength])
    else:
        planes = [core.std.ShufflePlanes(b, i, vs.GRAY) for i in range(3)]
        refp = [core.std.ShufflePlanes(rb, i, vs.GRAY) for i in range(3)]
        new = [planes[0] if not matchluma else _cr_match_plane(planes[0], refp[0], strength),
               _cr_match_plane(planes[1], refp[1], strength), _cr_match_plane(planes[2], refp[2], strength)]
        out = core.std.ShufflePlanes(new, [0, 0, 0], vs.YUV)
    out = core.std.CopyFrameProps(out, b)
    if f.color_family == vs.RGB:
        return core.resize.Spline36(out, format=f.id, matrix_in_s=_MX, dither_type="error_diffusion")
    return core.resize.Spline36(out, format=f.id, matrix_s=_MX, matrix_in_s=_MX, dither_type="error_diffusion")
'''

FILTERS["colorrestore"] = {
    "name": "Colour restore from a reference (old source)",
    "desc": "Restores faded, shifted or damaged colour by using an older copy of the same video as the colour reference. "
            "The reference is opened separately, cropped if you say so, scaled to the current size, converted to the "
            "current colour matrix and lined up frame by frame (by time when the frame rates differ; use 'Frame offset' "
            "if it starts later or earlier). It must show the same shots in the same order, but need not be sharp or "
            "perfectly aligned. 'Chroma from reference' takes the colour planes from the reference and keeps your own "
            "picture (best when the colour of your clip is damaged: rainbows, bleeding, washed out). 'Match colours to "
            "reference' only moves the colour balance of each frame towards the reference (best for a colour cast or "
            "fade; it cannot fix colours that are in the wrong place). A single image works as a reference too. Use it "
            "as a PRE filter. Nothing to install.",
    "params": [
        {"key": "ref", "label": "Reference video / image (the old source)", "type": "file", "default": ""},
        {"key": "mode", "label": "Method", "type": "select", "default": "Chroma from reference",
         "options": ["Chroma from reference", "Match colours to reference"]},
        {"key": "strength", "label": "Strength (0 = unchanged, 1 = fully like the reference)", "type": "float", "default": 1.0, "min": 0, "max": 1, "step": 0.05},
        {"key": "smooth", "label": "Soften the reference colour (pixels; hides misalignment)", "type": "int", "default": 2, "min": 0, "max": 32},
        {"key": "matchluma", "label": "Also match brightness / contrast", "type": "bool", "default": False},
        {"key": "offset", "label": "Frame offset (reference frame = frame + offset)", "type": "int", "default": 0, "min": -100000, "max": 100000},
        {"key": "bytime", "label": "Line up by time (when the frame rates differ)", "type": "bool", "default": True},
        {"key": "cl", "label": "Crop the reference: left (pixels)", "type": "int", "default": 0, "min": 0, "max": 4000},
        {"key": "ct", "label": "Crop the reference: top", "type": "int", "default": 0, "min": 0, "max": 4000},
        {"key": "cr", "label": "Crop the reference: right", "type": "int", "default": 0, "min": 0, "max": 4000},
        {"key": "cb", "label": "Crop the reference: bottom", "type": "int", "default": 0, "min": 0, "max": 4000},
        {"key": "kernel", "label": "Scaling of the reference", "type": "select", "default": "Spline36",
         "options": ["Spline36", "Bicubic", "Bilinear", "Lanczos"]},
    ],
    "code": COLORRESTORE_HELPER + ("clip = _color_restore(clip, $ref, mode={'Chroma from reference': 'chroma', 'Match colours to reference': 'match'}[$mode], "
                                   "strength=$strength, smooth=$smooth, offset=$offset, bytime=$bytime, crop=($cl, $ct, $cr, $cb), "
                                   "kernel=$kernel, matchluma=$matchluma)"),
}

FILTERS["grainsynth"] = {
    "name": "Film grain (Grain Synth, fitted models)",
    "desc": "Adds film grain that was fitted to real footage: grain strength follows the brightness of the picture, the grain "
            "has the measured size and clumping, and the colour channels carry their own grain. Port of the VapourKit "
            "'Grain Synth' filter in plain numpy, so it needs NO torch and NO Nvidia GPU (about 0.5 s per 1080p frame on "
            "one CPU core). 'mega_v1' = stronger, harsher grain, 'real_v5' = softer. The grain size is in pixels and the "
            "models were fitted at 1440x1080, so use it as a POST filter, after the upscale. Output 4:4:4 keeps the colour "
            "grain (4:2:0 throws most of it away). The grain is seeded by frame number, so previews and re-renders match. "
            "Your own models: put a .npz or a Grain Synth .pth into the 'models/grain' folder, or pick the file below. "
            "Bundled (vsfuncs/vsgrainsynth.py), nothing to install.",
    "params": [
        {"key": "model", "label": "Model", "type": "select", "default": "mega_v1", "options": ["mega_v1", "real_v5"]},
        {"key": "custom", "label": "Own model file (.npz / .pth, optional; replaces the choice above)", "type": "file", "default": ""},
        {"key": "strength", "label": "Strength (1 = as fitted)", "type": "float", "default": 1.0, "min": 0, "max": 4, "step": 0.05},
        {"key": "seed", "label": "Seed", "type": "int", "default": 0, "min": 0, "max": 1000000},
        {"key": "fmt", "label": "Output format", "type": "select", "default": "YUV444P16",
         "options": ["YUV444P16", "YUV444P10", "Same as the input"]},
    ],
    "code": ("import vsgrainsynth\n"
             "clip = vsgrainsynth.grain(clip, model=($custom or $model), strength=$strength, seed=$seed, matrix_s=_MX, "
             "output_format={'YUV444P16': vs.YUV444P16, 'YUV444P10': vs.YUV444P10, 'Same as the input': None}[$fmt])"),
}

FILTERS["cinegrain"] = {
    "name": "Film grain (cinegrain2: 35mm / 16mm)",
    "desc": "Realistic film grain, a VapourSynth port of the mpv shader cinegrain2 (mr-berndt): white noise, a Gaussian blur that "
            "sets the grain size, applied multiplicatively like film density, with a five-zone equalizer that shapes how strong "
            "the grain is from black to white and independent red / green / blue grain (red coarser, blue finer). Presets: "
            "the film-stock levels 35mm, 35mm heavy, 16mm, 16mm heavy and 8mm (amplitude 1.0, grain size 0.37 / 0.72 / 1.16 / 1.68 / 2.66, "
            "shadows +0.65, highs -0.65, white -2), plus the official '35mm high' and '16mm low' presets; 'Custom' shows every control. The grain size scales with the "
            "picture height (calibrated for 2160p), so it looks the same at 1080p and 4K. Use it as a POST filter. Seeded by "
            "frame number, so previews and renders match. Plain numpy, nothing to install, about 0.2 s per 1080p frame. "
            "(Softening radius is approximated with a Gaussian instead of the shader's ring sampling.)",
    "params": [
        {"key": "preset", "label": "Preset", "type": "select", "default": "16mm", "options": ["35mm", "35mm heavy", "16mm", "16mm heavy", "8mm", "16mm low", "35mm high", "16mm standard", "35mm standard", "Custom"]},
        {"key": "level", "label": "Grain amplitude", "type": "float", "default": 0.106, "min": 0, "max": 5, "step": 0.005},
        {"key": "g1", "label": "Equalizer: Black (luma 0.00; -1 = no grain, 0 = flat, +3 = 4x)", "type": "float", "default": 0.0, "min": -3, "max": 3, "step": 0.01},
        {"key": "g2", "label": "Equalizer: Shadow (0.13)", "type": "float", "default": -0.01, "min": -3, "max": 3, "step": 0.01},
        {"key": "g3", "label": "Equalizer: Mid (0.30)", "type": "float", "default": -0.12, "min": -3, "max": 3, "step": 0.01},
        {"key": "g4", "label": "Equalizer: High (0.60)", "type": "float", "default": -0.82, "min": -3, "max": 3, "step": 0.01},
        {"key": "g5", "label": "Equalizer: White (1.00)", "type": "float", "default": -1.0, "min": -3, "max": 3, "step": 0.01},
        {"key": "size", "label": "Grain size (blur sigma; 0 = fine 35mm noise, about 2.5 = heavy 8mm clumps)", "type": "float", "default": 1.5, "min": 0, "max": 3, "step": 0.05},
        {"key": "chroma", "label": "Colour grain (0 = grey grain, 1 = full colour)", "type": "float", "default": 0.05, "min": 0, "max": 1, "step": 0.01},
        {"key": "softblur", "label": "Soften the grain (pixels, 0 = off)", "type": "float", "default": 0.0, "min": 0, "max": 10, "step": 0.25},
        {"key": "seed", "label": "Seed", "type": "int", "default": 0, "min": 0, "max": 1000000},
        {"key": "fmt", "label": "Output format", "type": "select", "default": "Same as the input",
         "options": ["Same as the input", "YUV444P16", "YUV444P10"]},
    ],
    "code": ("import vscinegrain\n"
             "clip = vscinegrain.grain(clip, preset=$preset, level=$level, gains=($g1, $g2, $g3, $g4, $g5), size=$size, "
             "chroma=$chroma, softblur=$softblur, seed=$seed, matrix_s=_MX, "
             "output_format={'YUV444P16': vs.YUV444P16, 'YUV444P10': vs.YUV444P10, 'Same as the input': None}[$fmt])"),
}

FILTERS["colorgrade"] = {'name': 'Colour: grade (levels, contrast, saturation, hue)', 'desc': "Whole-picture colour correction in 32-bit float using built-in VapourSynth functions only (nothing to install). Order: input levels -> gamma -> output levels -> contrast -> brightness for the picture, and hue / saturation / warm-cool / green-magenta on the colour. Works on RGB or YUV and returns the clip in its original format. Put it AFTER the model to grade the upscaled picture, or before it to fix a bad source first. To change only one colour (e.g. make green greener but leave dark green alone) use 'Colour: selective'.", 'params': [{'key': 'brightness', 'label': 'Brightness (%, added)', 'type': 'float', 'default': 0.0, 'min': -50, 'max': 50, 'step': 0.5}, {'key': 'contrast', 'label': 'Contrast (1 = unchanged, pivots around mid grey)', 'type': 'float', 'default': 1.0, 'min': 0, 'max': 3, 'step': 0.02}, {'key': 'gamma', 'label': 'Gamma (above 1 = brighter midtones)', 'type': 'float', 'default': 1.0, 'min': 0.1, 'max': 4, 'step': 0.02}, {'key': 'saturation', 'label': 'Saturation (1 = unchanged, 0 = black & white)', 'type': 'float', 'default': 1.0, 'min': 0, 'max': 3, 'step': 0.02}, {'key': 'hue', 'label': 'Hue rotation (degrees)', 'type': 'float', 'default': 0.0, 'min': -180, 'max': 180, 'step': 1}, {'key': 'temp', 'label': 'Temperature (negative = cooler/blue, positive = warmer/orange)', 'type': 'float', 'default': 0.0, 'min': -100, 'max': 100, 'step': 1}, {'key': 'tint', 'label': 'Tint (negative = green, positive = magenta)', 'type': 'float', 'default': 0.0, 'min': -100, 'max': 100, 'step': 1}, {'key': 'in_lo', 'label': 'Input black (%)', 'type': 'float', 'default': 0.0, 'min': 0, 'max': 99, 'step': 0.5}, {'key': 'in_hi', 'label': 'Input white (%)', 'type': 'float', 'default': 100.0, 'min': 1, 'max': 100, 'step': 0.5}, {'key': 'out_lo', 'label': 'Output black (%)', 'type': 'float', 'default': 0.0, 'min': 0, 'max': 99, 'step': 0.5}, {'key': 'out_hi', 'label': 'Output white (%)', 'type': 'float', 'default': 100.0, 'min': 1, 'max': 100, 'step': 0.5}], 'code': '_cg_f = clip.format\n_cg_ok = _cg_f.color_family in (vs.RGB, vs.YUV) and _cg_f.num_planes == 3\nif _cg_ok:\n    _cg_rgb = _cg_f.color_family == vs.RGB\n    if _cg_rgb:\n        _cg_c = core.resize.Spline36(clip, format=vs.YUV444PS, matrix_s=_MX)\n    else:\n        _cg_c = core.resize.Spline36(clip, format=vs.YUV444PS, matrix_s=_MX, matrix_in_s=_MX)\n    _cg_p = [core.std.ShufflePlanes(_cg_c, i, vs.GRAY) for i in range(3)]\n    import math as _m\n    _cg_il, _cg_ih = $in_lo / 100.0, max($in_hi / 100.0, $in_lo / 100.0 + 0.001)\n    _cg_ol, _cg_oh = $out_lo / 100.0, max($out_hi / 100.0, $out_lo / 100.0 + 0.001)\n    _cg_a = _m.radians($hue)\n    _cg_cs, _cg_sn = _m.cos(_cg_a) * $saturation, _m.sin(_cg_a) * $saturation\n    _cg_ty = (-$temp + $tint) * 0.0006\n    _cg_tz = ($temp + $tint) * 0.0006\n    _cg_ey = ("x %r - %r * 0 max 1 min %r pow %r * %r + 0.5 - %r * 0.5 + %r + 0 max 1 min"\n              % (_cg_il, 1.0 / (_cg_ih - _cg_il), 1.0 / $gamma, _cg_oh - _cg_ol, _cg_ol, $contrast, $brightness / 100.0))\n    _cg_eu = "y %r * z %r * - %r +" % (_cg_cs, _cg_sn, _cg_ty)\n    _cg_ev = "y %r * z %r * + %r +" % (_cg_sn, _cg_cs, _cg_tz)\n    _cg_o = [core.std.Expr(_cg_p, e) for e in (_cg_ey, _cg_eu, _cg_ev)]\n    _cg_o = core.std.CopyFrameProps(core.std.ShufflePlanes(_cg_o, [0, 0, 0], vs.YUV), _cg_c)\n    if _cg_rgb:\n        clip = core.resize.Spline36(_cg_o, format=_cg_f.id, matrix_in_s=_MX, dither_type=\'error_diffusion\')\n    else:\n        clip = core.resize.Spline36(_cg_o, format=_cg_f.id, matrix_s=_MX, matrix_in_s=_MX, dither_type=\'error_diffusion\')\n'}

FILTERS["colorselect"] = {'name': 'Colour: selective (change one colour, leave the rest)', 'desc': "Secondary colour correction: picks pixels by hue, then limits them by colourfulness and brightness, and only those pixels get the changes. Example, greener greens but dark greens untouched: Target = Green, Brightness min = 40 (%), Saturation gain = 1.4. The selection is smooth-edged (Softness) and can be blurred (Feather). Turn on 'Show mask' to see what is selected: white = fully changed, black = untouched. Add several of these to the pipeline for several colours. Built-in VapourSynth functions only; runs in 32-bit float, any RGB/YUV format.", 'params': [{'key': 'target', 'label': 'Target colour', 'type': 'select', 'default': 'Green', 'options': ['Red', 'Orange', 'Skin tones', 'Yellow', 'Green', 'Cyan', 'Blue', 'Purple', 'Magenta', 'Custom hue']}, {'key': 'hue_c', 'label': 'Custom hue (0 red, 60 yellow, 120 green, 180 cyan, 240 blue, 300 magenta)', 'type': 'float', 'default': 120.0, 'min': 0, 'max': 360, 'step': 1}, {'key': 'width', 'label': 'Hue range (+/- degrees around the target)', 'type': 'float', 'default': 30.0, 'min': 1, 'max': 180, 'step': 1}, {'key': 'hsoft', 'label': 'Hue softness (degrees of fade-out outside the range)', 'type': 'float', 'default': 20.0, 'min': 0, 'max': 90, 'step': 1}, {'key': 'sat_lo', 'label': 'Colourfulness min (%; raise to skip washed-out colours)', 'type': 'float', 'default': 0.0, 'min': 0, 'max': 100, 'step': 1}, {'key': 'sat_hi', 'label': 'Colourfulness max (%)', 'type': 'float', 'default': 100.0, 'min': 0, 'max': 100, 'step': 1}, {'key': 'luma_lo', 'label': 'Brightness min (%; raise to leave dark areas alone)', 'type': 'float', 'default': 0.0, 'min': 0, 'max': 100, 'step': 1}, {'key': 'luma_hi', 'label': 'Brightness max (%; lower to leave highlights alone)', 'type': 'float', 'default': 100.0, 'min': 0, 'max': 100, 'step': 1}, {'key': 'soft', 'label': 'Softness of the colourfulness / brightness limits (%)', 'type': 'float', 'default': 10.0, 'min': 0.5, 'max': 50, 'step': 0.5}, {'key': 'feather', 'label': 'Feather (blur the selection, pixels; 0 = off)', 'type': 'int', 'default': 0, 'min': 0, 'max': 64}, {'key': 'hue_shift', 'label': 'Hue shift (degrees)', 'type': 'float', 'default': 0.0, 'min': -180, 'max': 180, 'step': 1}, {'key': 'sat_gain', 'label': 'Saturation gain (1 = unchanged)', 'type': 'float', 'default': 1.3, 'min': 0, 'max': 4, 'step': 0.05}, {'key': 'bright', 'label': 'Brightness change (%, added)', 'type': 'float', 'default': 0.0, 'min': -50, 'max': 50, 'step': 0.5}, {'key': 'gain', 'label': 'Brightness gain (1 = unchanged)', 'type': 'float', 'default': 1.0, 'min': 0, 'max': 3, 'step': 0.05}, {'key': 'show', 'label': 'Show mask (white = changed, black = untouched)', 'type': 'bool', 'default': False}], 'code': '_cg_f = clip.format\n_cg_ok = _cg_f.color_family in (vs.RGB, vs.YUV) and _cg_f.num_planes == 3\nif _cg_ok:\n    _cg_rgb = _cg_f.color_family == vs.RGB\n    if _cg_rgb:\n        _cg_c = core.resize.Spline36(clip, format=vs.YUV444PS, matrix_s=_MX)\n    else:\n        _cg_c = core.resize.Spline36(clip, format=vs.YUV444PS, matrix_s=_MX, matrix_in_s=_MX)\n    _cg_p = [core.std.ShufflePlanes(_cg_c, i, vs.GRAY) for i in range(3)]\n    import math as _m, colorsys as _cs\n    _kr, _kb = {"709": (0.2126, 0.0722), "2020ncl": (0.2627, 0.0593)}.get(_MX, (0.299, 0.114))\n    def _uv(_h):\n        _r, _g, _b = _cs.hsv_to_rgb((_h % 360.0) / 360.0, 1.0, 1.0)\n        _y = _kr * _r + (1 - _kr - _kb) * _g + _kb * _b\n        return (_b - _y) / (2 * (1 - _kb)), (_r - _y) / (2 * (1 - _kr))\n    _hues = {"Red": 0, "Orange": 30, "Skin tones": 22, "Yellow": 60, "Green": 120, "Cyan": 180, "Blue": 225, "Purple": 275, "Magenta": 320}\n    _h0 = _hues.get($target, $hue_c)\n    _tu, _tv = _uv(_h0)\n    _cmax = _m.hypot(_tu, _tv)\n    _tu, _tv = _tu / _cmax, _tv / _cmax\n    _a0 = _m.atan2(_tv, _tu)\n    def _cosd(_d):                       # cosine of the colour-plane angle between the target and the hue _d degrees away\n        _s = 0.0\n        for _e in (_h0 - _d, _h0 + _d):\n            _u, _v = _uv(_e)\n            _s += abs((_m.atan2(_v, _u) - _a0 + _m.pi) % (2 * _m.pi) - _m.pi)\n        return _m.cos(min(_s / 2, _m.pi))\n    _c_in, _c_out = _cosd($width), _cosd(min($width + $hsoft, 180.0))\n    def _sm(_e):                         # smoothstep of an expression already scaled to 0..1\n        return "%s 0 max 1 min dup dup * swap -2 * 3 + *" % _e\n    def _band(_e, _lo, _hi, _s):\n        _lo, _hi, _s = _lo / 100.0, _hi / 100.0, max(_s / 100.0, 0.001)\n        _o = []\n        if _lo > 0:\n            _o.append(_sm("%s %r - %r /" % (_e, _lo - _s, _s)))\n        if _hi < 1:\n            _o.append(_sm("%r %s - %r /" % (_hi + _s, _e, _s)))\n        return _o\n    _mag = "y dup * z dup * + sqrt"\n    _cosx = "y %r * z %r * + %s 0.000001 + /" % (_tu, _tv, _mag)\n    _parts = [_sm("%s %r - %r /" % (_cosx, _c_out, max(_c_in - _c_out, 0.000001)))]\n    _parts += _band("%s %r /" % (_mag, _cmax), $sat_lo, $sat_hi, $soft)\n    _parts += _band("x", $luma_lo, $luma_hi, $soft)\n    _mexpr = " ".join(_parts[:1] + [q + " *" for q in _parts[1:]])\n    _cg_m = core.std.Expr(_cg_p, _mexpr)\n    if $feather > 0:\n        _cg_m = core.std.BoxBlur(_cg_m, hradius=$feather, vradius=$feather, hpasses=2, vpasses=2)\n    _ra = _m.radians($hue_shift)\n    _co, _si, _sg = _m.cos(_ra), _m.sin(_ra), $sat_gain - 1.0\n    _ins = _cg_p + [_cg_m]      # x, y, z = Y, U, V; a = the mask\n    if $show:\n        _cg_o = [core.std.Expr(_ins, "a"), core.std.BlankClip(_cg_p[1], color=[0.0]), core.std.BlankClip(_cg_p[2], color=[0.0])]\n    else:\n        _cg_o = [core.std.Expr(_ins, "x a %r * + 1 a %r * + * 0 max 1 min" % ($bright / 100.0, $gain - 1.0)),\n                 core.std.Expr(_ins, "y %r * z %r * - y - a * y + 1 a %r * + *" % (_co, _si, _sg)),\n                 core.std.Expr(_ins, "y %r * z %r * + z - a * z + 1 a %r * + *" % (_si, _co, _sg))]\n    _cg_o = core.std.CopyFrameProps(core.std.ShufflePlanes(_cg_o, [0, 0, 0], vs.YUV), _cg_c)\n    if _cg_rgb:\n        clip = core.resize.Spline36(_cg_o, format=_cg_f.id, matrix_in_s=_MX, dither_type=\'error_diffusion\')\n    else:\n        clip = core.resize.Spline36(_cg_o, format=_cg_f.id, matrix_s=_MX, matrix_in_s=_MX, dither_type=\'error_diffusion\')\n'}

FILTERS["colorgrade"]["pickers"] = [
    {"id": "wb", "label": "Pick neutral grey (white balance)",
     "title": "Click something that should be grey or white in the preview. Temperature and tint are set so it becomes neutral. "
              "Pick on the result (B) to refine the current grade, or on the source (A) to start from scratch."}]
FILTERS["colorselect"]["pickers"] = [
    {"id": "hue", "label": "Pick colour", "title": "Click the colour you want to change in the preview: sets Target colour to its hue."},
    {"id": "huerange", "label": "Pick colour + range",
     "title": "Like Pick colour, and also limits Brightness and Colourfulness to a band around the clicked pixel, so only similar "
              "shades are selected (darker or paler versions of the colour are left alone)."}]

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
        {"key": "strength", "label": "Strength (400-700 is typical)", "type": "int", "default": 500, "min": 0, "step": 10},
        {"key": "tr", "label": "Temporal radius (frames averaged)", "type": "int", "default": 6, "min": 1, "max": 20},
        {"key": "denoise", "label": "Denoise", "type": "bool", "default": False},
        {"key": "exclude", "label": "Exclude frame ranges, e.g. [10 20] [600 900]", "type": "text", "default": ""},
        {"key": "debug", "label": "Debug (show unfixed areas in pink)", "type": "bool", "default": False},
        # vs_temporalfix >= 2.2 runs its pre-filter on subsampled (4:2:0) chroma and resizes to width/32 x height/32
        # (AverageColorFixFast(..., 32)). When either result is odd - 480/32 = 15, 1080/32 = 33, 1440/32 = 45 -
        # the resize fails with "Resize error 1027: image dimensions must be divisible by subsampling factor".
        # Padding the picture to a multiple of 128 (edge pixels repeated, cropped off again afterwards) avoids it.
        {"key": "pad_multiple", "label": "Pad picture to a multiple of (avoids 'divisible by subsampling factor' errors; 0 = off)",
         "type": "int", "default": 128, "min": 0, "max": 512, "step": 64},
    ],
    "code": ("import vs_temporalfix\n"
             "_tfc_w, _tfc_h, _tfc_m = clip.width, clip.height, $pad_multiple\n"
             "_tfc_pw, _tfc_ph = (-_tfc_w % _tfc_m, -_tfc_h % _tfc_m) if _tfc_m > 1 else (0, 0)\n"
             "if _tfc_pw or _tfc_ph:\n"
             "    clip = core.resize.Point(clip, _tfc_w + _tfc_pw, _tfc_h + _tfc_ph, src_left=0, src_top=0, "
             "src_width=_tfc_w + _tfc_pw, src_height=_tfc_h + _tfc_ph)\n"
             "clip = vs_temporalfix.classic(clip, strength=$strength, tr=$tr, denoise=$denoise, "
             "exclude=$exclude or None, debug=$debug)\n"
             "if _tfc_pw or _tfc_ph:\n"
             "    clip = core.std.Crop(clip, right=_tfc_pw, bottom=_tfc_ph)"),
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


def save_custom_filter(name: str, code: str) -> dict:
    """Add (or replace) a named Custom-code filter in custom_filters.json and make it live in FILTERS now.
    A name is required: without one nothing is saved (raises ValueError). Returns {id, name}."""
    name = " ".join(str(name or "").split())
    if not name:
        raise ValueError("Give the filter a name before saving it.")
    fid = "cf_" + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:40] or "custom")
    f = BASE / "custom_filters.json"
    try:
        extra = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except Exception:
        extra = {}
    spec = {"name": name,
            "desc": "Your saved Custom VapourSynth code. `core`, `vs` and `clip` are available; assign the result back to `clip`.",
            "params": [], "code": str(code or ""), "custom": True}
    extra[fid] = spec
    f.write_text(json.dumps(extra, indent=1), encoding="utf-8")
    FILTERS[fid] = spec
    return {"id": fid, "name": name}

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
    "cache_mb": 0,                     # VapourSynth frame cache limit in MB (0 = VapourSynth default)
}


# --------------------------------------------------------------------------------------
# Script generation
# --------------------------------------------------------------------------------------
def _literal(ptype: str, value):
    if ptype == "code":
        return str(value)
    if ptype in ("select", "text", "file"):
        return repr(str(value))
    if ptype == "bool":
        return "True" if value in (True, "true", 1, "1") else "False"
    if ptype == "int":
        return str(int(float(value)))
    if ptype == "float":
        return repr(float(value))
    return repr(value)

def _stem(p) -> str:
    return Path(re.split(r"[\\/]", str(p))[-1]).stem      # works for C:\\x\\m.onnx and /x/m.onnx alike


def chain_items(cfg: dict) -> list[dict]:
    """The pipeline as one ordered list of {"type": "filter"|"model", ...}. `cfg["chain"]` (several models, filters
    anywhere between them) wins; older configs (pre / model / post) are converted."""
    ch = cfg.get("chain")
    if isinstance(ch, list):
        return [dict(x) for x in ch if isinstance(x, dict)]
    out = [dict(f, type="filter") for f in cfg.get("pre") or []]
    out.append(dict(cfg.get("model") or {}, type="model"))
    out += [dict(f, type="filter") for f in cfg.get("post") or []]
    return out


def split_chain(cfg: dict):
    """-> (pre filters, steps, post filters, has_model). `steps` runs from the first to the last model node:
    [("filter", item) | ("model", dict)]. Filters before the first model node run on the source clip, filters after
    the last one run after the output conversion; filters between models run on the model's RGB output. Model
    nodes with no path (or switched off) are skipped. With no model node at all every filter is a pre filter."""
    items = chain_items(cfg)
    idx = [i for i, x in enumerate(items) if x.get("type") == "model"]
    if not idx:
        return [x for x in items if x.get("type") != "model"], [], [], False
    pre = [x for x in items[:idx[0]]]
    post = [x for x in items[idx[-1] + 1:]]
    steps = []
    for x in items[idx[0]:idx[-1] + 1]:
        if x.get("type") == "model":
            if x.get("path") and x.get("enabled", True) is not False:
                steps.append(("model", x))
        else:
            steps.append(("filter", x))
    has = any(k == "model" for k, _ in steps)
    if not has:
        steps = []
    return pre, steps, post, has


def bench_stages(cfg: dict) -> list[tuple[str, str]]:
    """The stages a speed check times, in order: [(stage id for build_script, label)]. Each later stage includes the
    earlier ones, so the cost of a stage is the difference between neighbouring results."""
    pre, steps, post, has = split_chain(_merge_cfg(cfg))
    out = [("decode", "Decode (source filter)")]       # filters between two models are timed together with the next model
    if any(x.get("type") != "model" for x in pre):
        out.append(("pre", "Pre filters"))
    k = 0
    for kind, it in steps:
        if kind == "model":
            k += 1
            out.append((f"model{k}", "Model" + (f" {k}" if sum(1 for a, _ in steps if a == "model") > 1 else "") + f": {_stem(it['path'])}"))
    out.append(("full", "Convert + post filters" if post else "Output conversion"))
    return out


def model_label(cfg: dict) -> str | None:
    """Name(s) of the upscale model(s) a job uses (several joined with +), or None when it only runs filters."""
    _, steps, _, has = split_chain(_merge_cfg(cfg))
    names = [_stem(x["path"]) for k, x in steps if k == "model"]
    return "+".join(names) if names else None


def first_model(cfg: dict) -> dict:
    _, steps, _, _ = split_chain(_merge_cfg(cfg))
    for k, x in steps:
        if k == "model":
            return x
    return _merge_cfg(cfg).get("model") or {}


def render_filter(item: dict) -> str | None:
    """item = {"id": "crop", "enabled": True, "params": {...}} -> python code or None."""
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
    title = spec["name"]
    if item.get("id") == "custom":        # a custom filter can carry the user's own name
        own = " ".join(str(given.get("name") or "").split())
        if own:
            title = f"{spec['name']}: {own}"
    return f"# --- {title}\n{body}"


def _merge_cfg(cfg: dict) -> dict:
    """Overlay user config onto defaults (shallow per section)."""
    out = json.loads(json.dumps(DEFAULT_CONFIG))
    for k, v in (cfg or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


# --------------------------------------------------------------------------------------
# Filters from Selur's VapoursynthScriptsInHybrid (https://github.com/Selur/VapoursynthScriptsInHybrid).
# The scripts are downloaded by Settings > Plugins & filters ("Selur's Hybrid scripts") into vs-scripts/selur_hybrid
# and imported from there; the plugins they use come from the pip wheels listed next to it. `plugins` = every entry
# must be loaded; "a|b" means any one of a, b is enough.
# --------------------------------------------------------------------------------------
SELUR_IMPORT = (
    "for _p in os.environ.get('VSU_PYPATH', '').split(os.pathsep):\n"
    "    _d = os.path.join(_p, 'selur_hybrid')\n"
    "    if _p and os.path.isdir(_d) and _d not in sys.path:\n"
    "        sys.path.append(_d)      # appended: the scripts use generic module names (helpers, misc, color ...)\n"
)
_SELUR_NOTE = (" From Selur's Hybrid scripts: install \"Selur's Hybrid scripts\" in Settings > Plugins & filters "
               "(it also installs the plugins it needs). Needs integer YUV/gray (8-16 bit).")
_PLANES3 = {"key": "planes", "label": "Planes", "type": "select", "default": "YUV", "options": ["Y", "UV", "YUV"]}

FILTERS["selur_td2"] = {
    "name": "Temporal degrain (TemporalDegrain2)",
    "desc": "Motion-compensated temporal denoise (TemporalDegrain2: MVTools degrain, with optional FFT post-filter and "
            "sharpening). Best as a PRE filter on grainy/noisy footage; slow at high radius." + _SELUR_NOTE,
    "plugins": ["mv"], "pymod": "degrain",
    "params": [
        {"key": "tr", "label": "Temporal radius (degrainTR, 1-3)", "type": "int", "default": 1, "min": 1, "max": 3},
        {"key": "grain", "label": "Grain level (0 light, 1 medium, 2 heavy)", "type": "int", "default": 2, "min": 0, "max": 2},
        {"key": "planes", "label": "Planes", "type": "select", "default": "YUV", "options": ["Y", "UV", "YUV"]},
        {"key": "postfft", "label": "Post FFT denoise (0 off, 1 FFT3D, 2 DFTTest, 3 KNLMeans/NLMeans)", "type": "int", "default": 0, "min": 0, "max": 3},
        {"key": "postsigma", "label": "Post denoise sigma", "type": "int", "default": 1, "min": 0, "max": 100},
        {"key": "sharp", "label": "Extra sharpening", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + (
                "from degrain import TemporalDegrain2\n"
        "clip = TemporalDegrain2(clip, degrainTR=$tr, degrainPlane={'Y': 0, 'UV': 3, 'YUV': 4}[$planes], "
        "grainLevel=$grain, postFFT=$postfft, postSigma=$postsigma, extraSharp=$sharp)"),
}
FILTERS["selur_finedehalo"] = {
    "name": "Dehalo (FineDehalo)",
    "desc": "Removes halos around edges while protecting real detail (DeHalo_alpha limited by an edge mask). Use it "
            "before the upscale, or after it with a larger radius, on over-sharpened sources." + _SELUR_NOTE,
    "pymod": "dehalo",
    "params": [
        {"key": "rx", "label": "Radius X", "type": "float", "default": 2.0, "min": 0.5, "step": 0.1},
        {"key": "ry", "label": "Radius Y (0 = same as X)", "type": "float", "default": 0, "min": 0, "step": 0.1},
        {"key": "thmi", "label": "Mask min threshold", "type": "int", "default": 80, "min": 0, "max": 255},
        {"key": "thma", "label": "Mask max threshold", "type": "int", "default": 128, "min": 0, "max": 255},
        {"key": "thlimi", "label": "Limit min", "type": "int", "default": 50, "min": 0, "max": 255},
        {"key": "thlima", "label": "Limit max", "type": "int", "default": 100, "min": 0, "max": 255},
        {"key": "darkstr", "label": "Dark halo strength", "type": "float", "default": 1.0, "min": 0, "step": 0.1},
        {"key": "brightstr", "label": "Bright halo strength", "type": "float", "default": 1.0, "min": 0, "step": 0.1},
        {"key": "contra", "label": "Contra-sharpen (0 = off)", "type": "float", "default": 0.0, "min": 0, "step": 0.1},
        {"key": "excl", "label": "Exclude edges next to other edges", "type": "bool", "default": True},
    ],
    "code": SELUR_IMPORT + (
             "from dehalo import FineDehalo\n"
             "clip = FineDehalo(clip, rx=$rx, ry=($ry or None), thmi=$thmi, thma=$thma, thlimi=$thlimi, thlima=$thlima, "
             "darkstr=$darkstr, brightstr=$brightstr, contra=$contra, excl=$excl)"),
}
FILTERS["selur_dehaloalpha"] = {
    "name": "Dehalo (DeHalo_alpha)",
    "desc": "The classic DeHalo_alpha: shrinks bright/dark halos by comparing the frame with a blurred, minimum/maximum "
            "version. Simpler and more aggressive than FineDehalo (no edge protection)." + _SELUR_NOTE,
    "pymod": "dehalo",
    "params": [
        {"key": "rx", "label": "Radius X", "type": "float", "default": 2.0, "min": 0.5, "step": 0.1},
        {"key": "ry", "label": "Radius Y", "type": "float", "default": 2.0, "min": 0.5, "step": 0.1},
        {"key": "darkstr", "label": "Dark halo strength", "type": "float", "default": 1.0, "min": 0, "step": 0.1},
        {"key": "brightstr", "label": "Bright halo strength", "type": "float", "default": 1.0, "min": 0, "step": 0.1},
        {"key": "lowsens", "label": "Low sensitivity", "type": "float", "default": 50.0, "min": 0, "max": 255, "step": 1},
        {"key": "highsens", "label": "High sensitivity", "type": "float", "default": 50.0, "min": 0, "max": 255, "step": 1},
        {"key": "ss", "label": "Supersampling", "type": "float", "default": 1.5, "min": 1, "step": 0.1},
    ],
    "code": SELUR_IMPORT + (
             "from dehalo import DeHalo_alpha\n"
             "clip = DeHalo_alpha(clip, rx=$rx, ry=$ry, darkstr=$darkstr, brightstr=$brightstr, lowsens=$lowsens, "
             "highsens=$highsens, ss=$ss)"),
}
FILTERS["selur_hqdering"] = {
    "name": "Dering (HQDeringmod)",
    "desc": "Removes ringing (the ghost lines next to sharp edges) by smoothing only a mask of the areas around edges. "
            "It denoises with DFTTest, so it needs one of: vsfeel (Vulkan, installed here), neo_fft3d, dfttest or "
            "vszipcu." + _SELUR_NOTE,
    "plugins": ["vsfeel|neo_fft|dfttest|vszipcu|dfttest2"], "pymod": "dering",
    "params": [
        {"key": "mrad", "label": "Mask grow radius", "type": "int", "default": 1, "min": 0, "max": 8},
        {"key": "msmooth", "label": "Mask smoothing", "type": "int", "default": 1, "min": 0, "max": 8},
        {"key": "incedge", "label": "Include edges in the mask", "type": "bool", "default": False},
        {"key": "mthr", "label": "Ring mask threshold", "type": "int", "default": 60, "min": 0, "max": 255},
        {"key": "sigma", "label": "Smoothing strength (sigma)", "type": "float", "default": 128.0, "min": 0, "step": 4},
        {"key": "sharp", "label": "Sharpness (0-3)", "type": "int", "default": 1, "min": 0, "max": 3},
        {"key": "thr", "label": "Limit threshold", "type": "float", "default": 12.0, "min": 0, "step": 1},
        {"key": "elast", "label": "Limit elasticity", "type": "float", "default": 2.0, "min": 1, "step": 0.1},
        {"key": "planes", "label": "Planes", "type": "select", "default": "Y", "options": ["Y", "YUV"]},
    ],
    "code": SELUR_IMPORT + (
             "from dering import HQDeringmod\n"
             "clip = HQDeringmod(clip, mrad=$mrad, msmooth=$msmooth, incedge=$incedge, mthr=$mthr, sigma=$sigma, "
             "sharp=$sharp, thr=$thr, elast=$elast, planes={'Y': 0, 'YUV': [0, 1, 2]}[$planes])"),
}
FILTERS["selur_mdering"] = {
    "name": "Dering (mdering, light)",
    "desc": "A light, fast de-ringing filter that needs only built-in VapourSynth filters (nothing to install apart "
            "from the scripts)." + _SELUR_NOTE,
    "pymod": "dering",
    "params": [{"key": "thr", "label": "Threshold", "type": "float", "default": 2.0, "min": 0, "step": 0.5}],
    "code": SELUR_IMPORT + "from dering import mdering\nclip = mdering(clip, thr=$thr)",
}

# --- sharpening, linework (sharpen.py, msmoosh.py, hysteria.py, linedarken.py, edge.py, gaussblur.py)
FILTERS["selur_lsfmod"] = {
    "name": "Sharpen (LSFmod)",
    "desc": "Limited Sharpen Faster: sharpens with a soft threshold and a detail mask, so flat areas and noise stay "
            "clean. defaults 'fast' is the quick preset; raise strength for more punch. Good as a POST filter on "
            "upscaled HD." + _SELUR_NOTE,
    "pymod": "sharpen",
    "params": [
        {"key": "strength", "label": "Strength", "type": "int", "default": 100, "min": 0, "max": 400},
        {"key": "smode", "label": "Sharpening type", "type": "select", "default": "3",
         "options": ["1 (unsharp)", "2 (range mask)", "3 (range mask + limit)"],
         "map": {"1 (unsharp)": 1, "2 (range mask)": 2, "3 (range mask + limit)": 3}},
        {"key": "destr", "label": "Dark halo strength", "type": "float", "default": 0.8, "min": 0, "step": 0.1},
        {"key": "brightstr", "label": "Bright halo strength", "type": "float", "default": 1.0, "min": 0, "step": 0.1},
    ],
    "code": SELUR_IMPORT + (
             "from sharpen import LSFmod\n"
             "_lsf_smode = {'1 (unsharp)': 1, '2 (range mask)': 2, '3 (range mask + limit)': 3}[$smode]\n"
             "clip = LSFmod(clip, strength=$strength, Smode=_lsf_smode, defaults='fast', "
             "overshoot=$destr, undershoot=$brightstr)"),
}

FILTERS["selur_finesharp"] = {
    "name": "Sharpen (FineSharp)",
    "desc": "FineSharp: unsharp masking with a low-pass and a line mask, tuned for HD. Sharper than LSFmod, but "
            "noisier when pushed. POST filter." + _SELUR_NOTE,
    "pymod": "sharpen",
    "params": [
        {"key": "mode", "label": "Mode", "type": "int", "default": 1, "min": 0, "max": 3},
        {"key": "sstr", "label": "Sharpening strength", "type": "float", "default": 2.0, "min": 0, "max": 10, "step": 0.1},
        {"key": "cstr", "label": "Contrast strength", "type": "float", "default": 0.0, "min": 0, "max": 10, "step": 0.1},
        {"key": "pstr", "label": "Clipping protection", "type": "float", "default": 1.0, "min": 0, "max": 4, "step": 0.1},
    ],
    "code": SELUR_IMPORT + (
             "from sharpen import FineSharp\n"
             "clip = FineSharp(clip, mode=$mode, sstr=$sstr, cstr=$cstr, pstr=$pstr)"),
}

FILTERS["selur_detailsharpen"] = {
    "name": "Sharpen (DetailSharpen)",
    "desc": "DetailSharpen: sharpens only the detail band (it compares the clip with a lightly blurred copy) and "
            "merges it back with a strength limit. Gentler on gradients than a plain unsharp mask." + _SELUR_NOTE,
    "pymod": "sharpen",
    "params": [
        {"key": "z", "label": "Radius (z)", "type": "int", "default": 4, "min": 1, "max": 16},
        {"key": "sstr", "label": "Strength (sstr)", "type": "float", "default": 1.5, "min": 0, "max": 10, "step": 0.1},
        {"key": "ldmp", "label": "Smoothing (ldmp)", "type": "float", "default": 1.0, "min": 0, "max": 10, "step": 0.1},
        {"key": "mode", "label": "Mode", "type": "int", "default": 1, "min": 0, "max": 2},
    ],
    "code": SELUR_IMPORT + "from sharpen import DetailSharpen\nclip = DetailSharpen(clip, z=$z, sstr=$sstr, ldmp=$ldmp, mode=$mode)",
}

FILTERS["selur_unsharp"] = {
    "name": "Sharpen (UnsharpMask)",
    "desc": "The plain gaussian unsharp mask: subtract a blurred copy and add it back scaled. Fast, no halo "
            "protection - keep the strength low on clean sources." + _SELUR_NOTE,
    "pymod": "sharpen",
    "params": [
        {"key": "strength", "label": "Strength", "type": "float", "default": 64, "min": 0, "max": 400, "step": 1},
        {"key": "radius", "label": "Radius", "type": "float", "default": 3.0, "min": 0.1, "max": 40, "step": 0.1},
        {"key": "threshold", "label": "Threshold", "type": "int", "default": 8, "min": 0, "max": 255},
    ],
    "code": SELUR_IMPORT + "from sharpen import UnsharpMask\nclip = UnsharpMask(clip, strength=$strength, radius=$radius, threshold=$threshold)",
}

FILTERS["selur_awarp"] = {
    "name": "Warp sharp (aWarpSharp2)",
    "desc": "aWarpSharp2: narrows bright edges so lines look crisper without adding a halo. Very good before an "
            "upscale (it thins lines the model would otherwise thicken)." + _SELUR_NOTE,
    "plugins": ["warpsharp"], "pymod": "sharpen",
    "params": [
        {"key": "thresh", "label": "Threshold", "type": "int", "default": 128, "min": 0, "max": 255},
        {"key": "blur", "label": "Blur", "type": "int", "default": 2, "min": 1, "max": 8},
        {"key": "depth", "label": "Warp depth", "type": "int", "default": 16, "min": 0, "max": 64},
        {"key": "planes", "label": "Planes", "type": "select", "default": "Y", "options": ["Y", "YUV"]},
    ],
    "code": SELUR_IMPORT + (
             "from sharpen import AWarpSharp2\n"
             "clip = AWarpSharp2(clip, thresh=$thresh, blur=$blur, depth=$depth, "
             "planes={'Y': 0, 'YUV': [0, 1, 2]}[$planes])"),
}

FILTERS["selur_psharpen"] = {
    "name": "Sharpen (psharpen)",
    "desc": "psharpen: a fast luma unsharp mask with a threshold, no edge mask. Cheap, good for a light touch." + _SELUR_NOTE,
    "pymod": "sharpen",
    "params": [
        {"key": "strength", "label": "Strength", "type": "int", "default": 25, "min": 0, "max": 200},
        {"key": "threshold", "label": "Threshold", "type": "int", "default": 75, "min": 0, "max": 255},
    ],
    "code": SELUR_IMPORT + "from sharpen import psharpen\nclip = psharpen(clip, strength=$strength, threshold=$threshold)",
}

FILTERS["selur_msmooth"] = {
    "name": "Smooth flat areas (MSmooth)",
    "desc": "MSmooth: smooths flat areas while keeping the edges (a median-guided mask). Removes grain without "
            "softening lines." + _SELUR_NOTE,
    "pymod": "msmoosh",
    "params": [
        {"key": "strength", "label": "Strength", "type": "int", "default": 3, "min": 0, "max": 24},
        {"key": "threshold", "label": "Threshold", "type": "float", "default": 6.0, "min": 0, "max": 255, "step": 0.5},
        {"key": "mask", "label": "Show the mask instead", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + "from msmoosh import MSmooth\nclip = MSmooth(clip, strength=$strength, threshold=$threshold, mask=$mask)",
}

FILTERS["selur_msharpen"] = {
    "name": "Sharpen edges (MSharpen)",
    "desc": "MSharpen: sharpens only the edges and leaves flat areas alone, so it is very safe on soft, grainy "
            "sources." + _SELUR_NOTE,
    "pymod": "msmoosh",
    "params": [
        {"key": "strength", "label": "Strength", "type": "float", "default": 39.0, "min": 0, "max": 200, "step": 0.5},
        {"key": "threshold", "label": "Threshold", "type": "float", "default": 6.0, "min": 0, "max": 255, "step": 0.5},
        {"key": "mask", "label": "Show the mask instead", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + "from msmoosh import MSharpen\nclip = MSharpen(clip, strength=$strength, threshold=$threshold, mask=$mask)",
}

FILTERS["selur_hysteria"] = {
    "name": "Sharpen (Hysteria, mild)",
    "desc": "Hysteria: a mild, very fast sharpener with a built-in detail threshold. Good on animation and clean "
            "live-action when you only want a little more edge definition." + _SELUR_NOTE,
    "pymod": "hysteria",
    "params": [
        {"key": "strength", "label": "Strength", "type": "float", "default": 1.0, "min": 0, "max": 4, "step": 0.05},
        {"key": "lowthresh", "label": "Low threshold", "type": "int", "default": 6, "min": 0, "max": 255},
        {"key": "highthresh", "label": "High threshold", "type": "int", "default": 20, "min": 0, "max": 255},
        {"key": "luma_cap", "label": "Luma cap", "type": "int", "default": 191, "min": 0, "max": 255},
    ],
    "code": SELUR_IMPORT + (
             "from hysteria import Hysteria\n"
             "clip = Hysteria(clip, strength=$strength, lowthresh=$lowthresh, highthresh=$highthresh, "
             "luma_cap=$luma_cap)"),
}

FILTERS["selur_linedarken"] = {
    "name": "Line darken (FastLineDarkenMOD)",
    "desc": "Darkens the outlines (line art, ink, animation) without thickening them, and can thin them. Very "
            "effective on anime before an upscale." + _SELUR_NOTE,
    "pymod": "linedarken",
    "params": [
        {"key": "strength", "label": "Strength", "type": "float", "default": 48, "min": 0, "max": 200, "step": 1},
        {"key": "thinning", "label": "Line thinning", "type": "float", "default": 0, "min": 0, "max": 100, "step": 1},
        {"key": "protection", "label": "Protection (0-10)", "type": "float", "default": 5, "min": 0, "max": 10, "step": 1},
        {"key": "luma_cap", "label": "Luma cap", "type": "int", "default": 191, "min": 0, "max": 255},
    ],
    "code": SELUR_IMPORT + (
             "from linedarken import FastLineDarkenMOD\n"
             "clip = FastLineDarkenMOD(clip, strength=$strength, thinning=$thinning, protection=$protection, "
             "luma_cap=$luma_cap)"),
}

FILTERS["selur_toon"] = {
    "name": "Line darken + sharpen (Toon)",
    "desc": "Toon: line darkening plus a small sharpening, tuned for animation." + _SELUR_NOTE,
    "pymod": "linedarken",
    "params": [
        {"key": "strength", "label": "Strength", "type": "float", "default": 1.0, "min": 0, "max": 10, "step": 0.1},
        {"key": "l_thr", "label": "Lower threshold", "type": "int", "default": 2, "min": 0, "max": 255},
        {"key": "u_thr", "label": "Upper threshold", "type": "int", "default": 12, "min": 0, "max": 255},
        {"key": "depth", "label": "Depth", "type": "int", "default": 32, "min": 0, "max": 128},
    ],
    "code": SELUR_IMPORT + (
             "from linedarken import Toon\n"
             "clip = Toon(clip, str=$strength, l_thr=$l_thr, u_thr=$u_thr, depth=$depth)"),
}

FILTERS["selur_gaussblur"] = {
    "name": "Blur / soften (GaussBlur)",
    "desc": "A gaussian blur with a radius in pixels. A small radius softens model output; 'inverse' turns it into a "
            "sharpen instead." + _SELUR_NOTE,
    "pymod": "gaussblur",
    "params": [
        {"key": "sigma", "label": "Radius (sigma)", "type": "float", "default": 1.0, "min": 0.1, "max": 20, "step": 0.1},
        {"key": "mode", "label": "Mode", "type": "select", "default": "hv", "options": ["hv", "v", "h", "blur", "inverse"]},
    ],
    "code": SELUR_IMPORT + "from gaussblur import GaussBlur\nclip = GaussBlur(clip, sigma=$sigma, mode=$mode)",
}

# --- deband, light denoise (deband.py, denoise.py)
FILTERS["selur_gradfun3"] = {
    "name": "Deband (GradFun3)",
    "desc": "The reference debanding filter: a f3kdb pass limited by a gradient mask, so only the smooth areas that "
            "show banding are touched. Worth doing before upscaling any 8-bit source with soft gradients or skies." + _SELUR_NOTE,
    "plugins": ["fmtc", "zsmooth|vsfeel|vszip|dfttest", "mv"], "pymod": "deband",
    "params": [
        {"key": "thr", "label": "Strength (thr)", "type": "float", "default": 0.35, "min": 0, "max": 4, "step": 0.05},
        {"key": "radius", "label": "Radius", "type": "int", "default": 16, "min": 4, "max": 48},
        {"key": "smode", "label": "Smoothing mode (0-6)", "type": "int", "default": 2, "min": 0, "max": 6},
        {"key": "staticnoise", "label": "Static (non-moving) noise", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + (
             "from deband import GradFun3\n"
             "clip = GradFun3(clip, thr=$thr, radius=$radius, smode=$smode, staticnoise=$staticnoise)"),
}

FILTERS["selur_mclean"] = {
    "name": "Light denoise (mClean)",
    "desc": "mClean: a light, fast denoiser with an edge-aware mask. Good as a POST filter to calm the grain an "
            "upscale model adds, without smearing detail." + _SELUR_NOTE,
    "plugins": ["zsmooth|vszip"], "pymod": "denoise",
    "params": [
        {"key": "thSAD", "label": "Strength (thSAD)", "type": "int", "default": 400, "min": 0, "max": 2000},
        {"key": "chroma", "label": "Also denoise chroma", "type": "bool", "default": True},
        {"key": "sharp", "label": "Sharpening", "type": "int", "default": 10, "min": 0, "max": 100},
        {"key": "deband", "label": "Deband afterwards", "type": "int", "default": 0, "min": 0, "max": 4},
    ],
    "code": SELUR_IMPORT + (
             "from denoise import mClean\n"
             "clip = mClean(clip, thSAD=$thSAD, chroma=$chroma, sharp=$sharp, deband=$deband)"),
}

FILTERS["selur_ezdenoise"] = {
    "name": "Denoise (EZDenoise)",
    "desc": "EZDenoise: a simple motion-compensated denoiser (MVTools) with a few knobs. Decent on compressed "
            "sources; use it as a PRE filter." + _SELUR_NOTE,
    "plugins": ["mv"], "pymod": "denoise",
    "params": [
        {"key": "thSAD", "label": "Strength (thSAD)", "type": "int", "default": 150, "min": 0, "max": 2000},
        {"key": "tr", "label": "Temporal radius", "type": "int", "default": 3, "min": 1, "max": 6},
        {"key": "blkSize", "label": "Block size", "type": "int", "default": 8, "min": 4, "max": 32},
        {"key": "chroma", "label": "Also denoise chroma", "type": "bool", "default": True},
    ],
    "code": SELUR_IMPORT + (
             "from denoise import EZDenoise\n"
             "clip = EZDenoise(clip, thSAD=$thSAD, tr=$tr, blkSize=$blkSize, chroma=$chroma)"),
}

FILTERS["selur_bm3d"] = {
    "name": "Denoise (BM3D, strong)",
    "desc": "BM3D: one of the strongest denoisers available (it searches for similar blocks across the frame). Slow, "
            "but it removes noise lighter filters cannot, without smearing. Best as a PRE filter on very noisy "
            "sources." + _SELUR_NOTE,
    "plugins": ["bm3d|bm3dvk2"], "pymod": "denoise",
    "params": [
        {"key": "sigma", "label": "Noise sigma", "type": "float", "default": 5.0, "min": 0.1, "max": 100, "step": 0.5},
        {"key": "radius1", "label": "Radius (0 = profile default)", "type": "int", "default": 0, "min": 0, "max": 4},
        {"key": "chroma", "label": "Also denoise chroma", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + (
             "from denoise import BM3D\n"
             "clip = BM3D(clip, sigma=$sigma, radius1=$radius1, chroma=$chroma)"),
}

# --- anti-aliasing (antiAliasing.py)
FILTERS["selur_daa"] = {
    "name": "Anti-alias (daa)",
    "desc": "daa: the classic, quick anti-aliaser (an edge-directed resize blended with a masked nnedi3 pass). Cheap  Needs an edge-directed resize plugin (nnedi3 or eedi2), which this UI does not install: put the DLL in your VapourSynth plugins folder first."
            "and safe; great on animation lines and rotated edges." + _SELUR_NOTE,
    "plugins": ["znedi3|nnedi3|nnedi3cl|nnedi3_hip"], "pymod": "antiAliasing",
    "params": [
        {"key": "nsize", "label": "nnedi3 nsize (0 = auto)", "type": "int", "default": 0, "min": 0, "max": 4},
        {"key": "nns", "label": "nnedi3 nns (0 = auto)", "type": "int", "default": 0, "min": 0, "max": 4},
        {"key": "opencl", "label": "Use OpenCL (nnedi3cl)", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + (
             "from antiAliasing import daa\n"
             "clip = daa(clip, nsize=($nsize or None), nns=($nns or None), opencl=$opencl)"),
}

FILTERS["selur_daamod"] = {
    "name": "Anti-alias (daamod, light)",
    "desc": "daamod: a lighter variant of daa - same idea, less smoothing of real detail. Needs an edge-directed resize plugin (nnedi3 or eedi2), which this UI does not install: put the DLL in your VapourSynth plugins folder first." + _SELUR_NOTE,
    "plugins": ["znedi3|nnedi3|nnedi3cl|nnedi3_hip"], "pymod": "antiAliasing",
    "params": [
        {"key": "rep", "label": "Edge repair", "type": "int", "default": 9, "min": 0, "max": 24},
        {"key": "opencl", "label": "Use OpenCL (nnedi3cl)", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + "from antiAliasing import daamod\nclip = daamod(clip, rep=$rep, opencl=$opencl)",
}

FILTERS["selur_ediaa"] = {
    "name": "Anti-alias (ediaa)",
    "desc": "ediaa: anti-aliases by re-rendering only the edges with eedi2 and blending them back with a mask. Needs an edge-directed resize plugin (nnedi3 or eedi2), which this UI does not install: put the DLL in your VapourSynth plugins folder first." + _SELUR_NOTE,
    "plugins": ["eedi2|eedi3m|eedi3cl"], "pymod": "antiAliasing",
    "params": [],
    "code": SELUR_IMPORT + "from antiAliasing import ediaa\nclip = ediaa(clip)",
}

FILTERS["selur_maa"] = {
    "name": "Anti-alias (maa, strong)",
    "desc": "maa: a stronger anti-aliaser that runs a masked nnedi3 pass and blends the original back in. Slower than  Needs an edge-directed resize plugin (nnedi3 or eedi2), which this UI does not install: put the DLL in your VapourSynth plugins folder first."
            "daa, better on diagonal edges." + _SELUR_NOTE,
    "plugins": ["znedi3|nnedi3|nnedi3cl|nnedi3_hip"], "pymod": "antiAliasing",
    "params": [],
    "code": SELUR_IMPORT + "from antiAliasing import maa\nclip = maa(clip)",
}

FILTERS["selur_nnedi3aa"] = {
    "name": "Anti-alias (nnedi3aa)",
    "desc": "nnedi3aa: the simple masked nnedi3 anti-alias pass (the one inside daa). Fast and predictable. Needs an edge-directed resize plugin (nnedi3 or eedi2), which this UI does not install: put the DLL in your VapourSynth plugins folder first." + _SELUR_NOTE,
    "plugins": ["znedi3|nnedi3|nnedi3cl|nnedi3_hip"], "pymod": "antiAliasing",
    "params": [{"key": "opencl", "label": "Use OpenCL (nnedi3cl)", "type": "bool", "default": False}],
    "code": SELUR_IMPORT + "from antiAliasing import nnedi3aa\nclip = nnedi3aa(clip, opencl=$opencl)",
}

FILTERS["selur_aaf"] = {
    "name": "Anti-alias (aaf, fine lines)",
    "desc": "aaf: an edge-directed anti-alias aimed at fine diagonal lines (text, thin line art). Needs an edge-directed resize plugin (nnedi3 or eedi2), which this UI does not install: put the DLL in your VapourSynth plugins folder first." + _SELUR_NOTE,
    "plugins": ["znedi3|nnedi3|nnedi3cl|nnedi3_hip"], "pymod": "antiAliasing",
    "params": [
        {"key": "mode", "label": "Mode", "type": "select", "default": "repair", "options": ["repair", "sharpen", "both"]},
        {"key": "aas", "label": "Strength (aas)", "type": "float", "default": -0.7, "min": -1, "max": 1, "step": 0.05},
        {"key": "aay", "label": "Threshold (aay)", "type": "int", "default": 28, "min": 0, "max": 255},
    ],
    "code": SELUR_IMPORT + "from antiAliasing import aaf\nclip = aaf(clip, mode=$mode, aas=$aas, aay=$aay)",
}

FILTERS["selur_santiag"] = {
    "name": "Anti-alias (santiag, custom)",
    "desc": "santiag: the configurable anti-alias pipeline. Pick a resize for the vertical and the horizontal pass;  Needs an edge-directed resize plugin (nnedi3 or eedi2), which this UI does not install: put the DLL in your VapourSynth plugins folder first."
            "'nnedi3' plus 'nnedi3' is the usual high-quality choice." + _SELUR_NOTE,
    "plugins": ["znedi3|nnedi3|eedi3m|eedi2"], "pymod": "antiAliasing",
    "params": [
        {"key": "typeh", "label": "Horizontal pass", "type": "select", "default": "nnedi3",
         "options": ["nnedi3", "eedi2", "eedi3", "spline36", "lanczos"]},
        {"key": "typev", "label": "Vertical pass", "type": "select", "default": "nnedi3",
         "options": ["nnedi3", "eedi2", "eedi3", "spline36", "lanczos"]},
        {"key": "opencl", "label": "Use OpenCL", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + (
             "from antiAliasing import santiag\n"
             "clip = santiag(clip, typeh=$typeh, typev=$typev, opencl=$opencl)"),
}

# --- artifacts: spots, scratches, stripes, flicker (artifacts.py, fromDoom9.py)
FILTERS["selur_despot"] = {
    "name": "Remove spots (DeSpot)",
    "desc": "DeSpot: removes short-lived spots (dust, dirt, dropouts) by comparing each pixel with its temporal "
            "neighbourhood. Run it before the upscale so the model does not sharpen the dirt. Tune it in the module "
            "for anything unusual - it takes no simple numeric knobs." + _SELUR_NOTE,
    "plugins": ["zsmooth|vszip"], "pymod": "artifacts",
    "params": [],
    "code": SELUR_IMPORT + "from artifacts import DeSpot\nclip = DeSpot(clip)",
}

FILTERS["selur_removespots"] = {
    "name": "Remove spots (RemoveSpots)",
    "desc": "RemoveSpots: a temporal median with a luma guard, for heavier dirt than DeSpot handles. Slower, but it "
            "keeps detail that a plain median would smear." + _SELUR_NOTE,
    "plugins": ["zsmooth|vszip|mv"], "pymod": "artifacts",
    "params": [
        {"key": "limit", "label": "Limit (max change)", "type": "int", "default": 16, "min": 0, "max": 255},
        {"key": "grey", "label": "Only luma", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + "from artifacts import RemoveSpots\nclip = RemoveSpots(clip, grey=$grey, limit=$limit)",
}

FILTERS["selur_descratch"] = {
    "name": "Remove scratches (DescratchHighPass)",
    "desc": "DescratchHighPass: finds thin, high-contrast lines (scratches, hair) with a high-pass mask and replaces "
            "them with a temporal median." + _SELUR_NOTE,
    "plugins": ["zsmooth|vszip|mv"], "pymod": "artifacts",
    "params": [
        {"key": "gain", "label": "Scratch sensitivity (gain)", "type": "float", "default": 6.0, "min": 0, "max": 40, "step": 0.5},
        {"key": "hradius", "label": "Mask radius", "type": "int", "default": 8, "min": 1, "max": 32},
        {"key": "limit", "label": "Limit", "type": "float", "default": 4.0, "min": 0, "max": 100, "step": 0.5},
    ],
    "code": SELUR_IMPORT + (
             "from artifacts import DescratchHighPass\n"
             "clip = DescratchHighPass(clip, gain=$gain, hradius=$hradius, limit=$limit)"),
}

FILTERS["selur_destripe"] = {
    "name": "Remove stripes (DeStripe)",
    "desc": "DeStripe: removes horizontal/vertical stripes (tape dropouts, scanner banding) by comparing each pixel "
            "with its neighbours along the stripe direction." + _SELUR_NOTE,
    "pymod": "fromDoom9",
    "params": [
        {"key": "thr", "label": "Threshold", "type": "int", "default": 256, "min": 0, "max": 256},
        {"key": "rad", "label": "Radius", "type": "int", "default": 2, "min": 1, "max": 16},
        {"key": "vertical", "label": "Vertical stripes", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + (
             "from fromDoom9 import DeStripe\n"
             "clip = DeStripe(clip, thr=$thr, rad=$rad, vertical=$vertical)"),
}

FILTERS["selur_deflicker"] = {
    "name": "Remove flicker (Small_Deflicker)",
    "desc": "Small_Deflicker: flattens frame-to-frame brightness changes (old transfers, animation shot on film)." + _SELUR_NOTE,
    "pymod": "fromDoom9",
    "params": [
        {"key": "preset", "label": "Preset (0-4)", "type": "int", "default": 2, "min": 0, "max": 4},
        {"key": "cnr", "label": "Chroma noise reduction", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + "from fromDoom9 import Small_Deflicker\nclip = Small_Deflicker(clip, preset=$preset, cnr=$cnr)",
}

# --- colour / levels / white balance (color.py)
FILTERS["selur_smoothlevels"] = {
    "name": "Levels (SmoothLevels)",
    "desc": "SmoothLevels: levels that roll off smoothly instead of hard-clipping, with an optional limiter. Use it to "
            "lift shadows, tame highlights or raise contrast without banding." + _SELUR_NOTE,
    "plugins": ["zsmooth|vszip"], "pymod": "color",
    "params": [
        {"key": "input_low", "label": "Input black", "type": "int", "default": 16, "min": 0, "max": 255},
        {"key": "gamma", "label": "Gamma", "type": "float", "default": 1.0, "min": 0.1, "max": 10, "step": 0.05},
        {"key": "input_high", "label": "Input white", "type": "int", "default": 235, "min": 0, "max": 255},
        {"key": "output_low", "label": "Output black", "type": "int", "default": 16, "min": 0, "max": 255},
        {"key": "output_high", "label": "Output white", "type": "int", "default": 235, "min": 0, "max": 255},
        {"key": "chroma", "label": "Chroma processing", "type": "int", "default": 50, "min": 0, "max": 100},
    ],
    "code": SELUR_IMPORT + (
             "from color import SmoothLevels\n"
             "clip = SmoothLevels(clip, input_low=$input_low, gamma=$gamma, input_high=$input_high, "
             "output_low=$output_low, output_high=$output_high, chroma=$chroma)"),
}

FILTERS["selur_autowhite"] = {
    "name": "White balance (AutoWhite)",
    "desc": "AutoWhite: measures each frame and corrects the white balance so the brightest areas become neutral. "
            "Handy for old transfers with a colour cast." + _SELUR_NOTE,
    "pymod": "color",
    "params": [],
    "code": SELUR_IMPORT + "from color import AutoWhite\nclip = AutoWhite(clip)",
}

FILTERS["selur_autogain"] = {
    "name": "Auto gain (AutoGain)",
    "desc": "AutoGain: raises the exposure of dark frames towards a target, smoothly and with scene-change detection. "
            "A light auto-exposure correction." + _SELUR_NOTE,
    "pymod": "color",
    "params": [
        {"key": "strength", "label": "Strength", "type": "float", "default": 0.5, "min": 0, "max": 1, "step": 0.05},
        {"key": "gain_limit", "label": "Gain limit", "type": "float", "default": 1.0, "min": 0, "max": 4, "step": 0.1},
        {"key": "darken", "label": "Also darken bright frames", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + "from color import AutoGain\nclip = AutoGain(clip, strength=$strength, gain_limit=$gain_limit, darken=$darken)",
}

FILTERS["selur_rgbadjust"] = {
    "name": "Colour balance (RGBAdjust)",
    "desc": "RGBAdjust: per-channel gain and bias, or a single hue tint with the 'tweak' helper below. Use the bias "
            "to remove a constant colour cast." + _SELUR_NOTE,
    "pymod": "color",
    "params": [
        {"key": "r", "label": "Red gain", "type": "float", "default": 1.0, "min": 0, "max": 4, "step": 0.01},
        {"key": "g", "label": "Green gain", "type": "float", "default": 1.0, "min": 0, "max": 4, "step": 0.01},
        {"key": "b", "label": "Blue gain", "type": "float", "default": 1.0, "min": 0, "max": 4, "step": 0.01},
        {"key": "rb", "label": "Red bias", "type": "float", "default": 0.0, "min": -0.5, "max": 0.5, "step": 0.01},
        {"key": "gb", "label": "Green bias", "type": "float", "default": 0.0, "min": -0.5, "max": 0.5, "step": 0.01},
        {"key": "bb", "label": "Blue bias", "type": "float", "default": 0.0, "min": -0.5, "max": 0.5, "step": 0.01},
    ],
    "code": SELUR_IMPORT + (
             "from color import RGBAdjust\n"
             "clip = RGBAdjust(clip, r=$r, g=$g, b=$b, rb=$rb, gb=$gb, bb=$bb)"),
}

FILTERS["selur_tweak"] = {
    "name": "Hue / saturation / brightness (Tweak)",
    "desc": "Tweak: rotate the hue, scale saturation and shift brightness or contrast. The classic quick colour "
            "adjustment." + _SELUR_NOTE,
    "pymod": "color",
    "params": [
        {"key": "hue", "label": "Hue (degrees)", "type": "float", "default": 0.0, "min": -180, "max": 180, "step": 1},
        {"key": "sat", "label": "Saturation", "type": "float", "default": 1.0, "min": 0, "max": 4, "step": 0.02},
        {"key": "bright", "label": "Brightness", "type": "float", "default": 0.0, "min": -1, "max": 1, "step": 0.02},
        {"key": "cont", "label": "Contrast", "type": "float", "default": 1.0, "min": 0, "max": 4, "step": 0.02},
    ],
    "code": SELUR_IMPORT + "from color import Tweak\nclip = Tweak(clip, hue=$hue, sat=$sat, bright=$bright, cont=$cont)",
}

FILTERS["selur_limitfilter"] = {
    "name": "Limit change (LimitFilter)",
    "desc": "LimitFilter: caps how far a filtered clip may differ from the source - a safety net that stops a filter "
            "from inventing detail. It works best after a filter, with 'src' wired in Custom code." + _SELUR_NOTE,
    "pymod": "color",
    "params": [
        {"key": "thr", "label": "Threshold", "type": "float", "default": 0.25, "min": 0, "max": 1, "step": 0.01},
        {"key": "elast", "label": "Elasticity", "type": "float", "default": 2.0, "min": 1, "max": 10, "step": 0.1},
    ],
    "code": SELUR_IMPORT + "from color import LimitFilter\nclip = LimitFilter(clip, original, thr=$thr, elast=$elast)",
}

# --- chroma problems (chromashift.py, derainbow.py, decrawl.py, chromaBleeding.py, autoChromaFix.py)
FILTERS["selur_chromashift"] = {
    "name": "Chroma position (ChromaShift)",
    "desc": "ChromaShift: moves the chroma planes by whole pixels. DVD/BD transfers of the same title often disagree "
            "by one or two pixels - fix that here before comparing or merging them." + _SELUR_NOTE,
    "pymod": "chromashift",
    "params": [
        {"key": "left", "label": "Chroma left (px)", "type": "int", "default": 0, "min": 0, "max": 16},
        {"key": "right", "label": "Chroma right (px)", "type": "int", "default": 0, "min": 0, "max": 16},
        {"key": "top", "label": "Chroma up (px)", "type": "int", "default": 0, "min": 0, "max": 16},
        {"key": "bottom", "label": "Chroma down (px)", "type": "int", "default": 0, "min": 0, "max": 16},
    ],
    "code": SELUR_IMPORT + (
             "from chromashift import ChromaShift\n"
             "clip = ChromaShift(clip, shift_left=$left, shift_right=$right, shift_top=$top, shift_bottom=$bottom)"),
}

FILTERS["selur_derainbow"] = {
    "name": "Remove rainbow (LUTDeRainbow)",
    "desc": "LUTDeRainbow: removes rainbow artifacts (colour fringes on high-contrast edges, common on VHS) by "
            "replacing the chroma of thin structures with the neighbours'." + _SELUR_NOTE,
    "pymod": "derainbow",
    "params": [
        {"key": "cthresh", "label": "Chroma threshold", "type": "int", "default": 10, "min": 0, "max": 255},
        {"key": "ythresh", "label": "Luma threshold", "type": "int", "default": 10, "min": 0, "max": 255},
    ],
    "code": SELUR_IMPORT + "from derainbow import LUTDeRainbow\nclip = LUTDeRainbow(clip, cthresh=$cthresh, ythresh=$ythresh)",
}

FILTERS["selur_chubbyrain"] = {
    "name": "Remove rainbow (ChubbyRain2)",
    "desc": "ChubbyRain2: a newer, motion-aware rainbow remover. Stronger than LUTDeRainbow on moving footage." + _SELUR_NOTE,
    "plugins": ["mv"], "pymod": "derainbow",
    "params": [
        {"key": "th", "label": "Threshold", "type": "int", "default": 10, "min": 0, "max": 255},
        {"key": "radius", "label": "Radius", "type": "int", "default": 10, "min": 1, "max": 32},
        {"key": "interlaced", "label": "Interlaced source", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + "from derainbow import ChubbyRain2\nclip = ChubbyRain2(clip, th=$th, radius=$radius, interlaced=$interlaced)",
}

FILTERS["selur_lutdecrawl"] = {
    "name": "Remove crawl (LUTDeCrawl)",
    "desc": "LUTDeCrawl: removes 'crawling' dots - single pixels of wrong colour that move around on VHS/digital noise "
            "in flat areas." + _SELUR_NOTE,
    "pymod": "decrawl",
    "params": [
        {"key": "ythresh", "label": "Luma threshold", "type": "int", "default": 10, "min": 0, "max": 255},
        {"key": "cthresh", "label": "Chroma threshold", "type": "int", "default": 10, "min": 0, "max": 255},
        {"key": "maxdiff", "label": "Max difference", "type": "int", "default": 50, "min": 0, "max": 255},
    ],
    "code": SELUR_IMPORT + "from decrawl import LUTDeCrawl\nclip = LUTDeCrawl(clip, ythresh=$ythresh, cthresh=$cthresh, maxdiff=$maxdiff)",
}

FILTERS["selur_fixchromableeding"] = {
    "name": "Fix chroma bleeding",
    "desc": "FixChromaBleedingMod: shrinks the chroma that bleeds across sharp edges (red-on-black text, colour "
            "fringes). It moves colour back into the edges it belongs to." + _SELUR_NOTE,
    "pymod": "chromaBleeding",
    "params": [
        {"key": "cx", "label": "Mask radius X", "type": "int", "default": 4, "min": 0, "max": 24},
        {"key": "cy", "label": "Mask radius Y", "type": "int", "default": 4, "min": 0, "max": 24},
        {"key": "thr", "label": "Threshold", "type": "float", "default": 4.0, "min": 0, "max": 50, "step": 0.5},
        {"key": "strength", "label": "Strength", "type": "float", "default": 0.8, "min": 0, "max": 1, "step": 0.05},
    ],
    "code": SELUR_IMPORT + (
             "from chromaBleeding import FixChromaBleedingMod\n"
             "clip = FixChromaBleedingMod(clip, cx=$cx, cy=$cy, thr=$thr, strength=$strength)"),
}

FILTERS["selur_autochromafix"] = {
    "name": "Auto chroma alignment (AutoChromaFix)",
    "desc": "AutoChromaFix: measures the chroma against the luma of a reference frame and shifts it to line up, "
            "automatically. For sources whose chroma sits a pixel or two off." + _SELUR_NOTE,
    "plugins": ["mv"], "pymod": "autoChromaFix",
    "params": [
        {"key": "accuracy", "label": "Accuracy", "type": "float", "default": 0.25, "min": 0.01, "max": 1, "step": 0.01},
        {"key": "maxshift", "label": "Max shift", "type": "int", "default": 2, "min": 0, "max": 8},
        {"key": "show", "label": "Print the measured shift on the video (debug overlay)", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + (
             "from autoChromaFix import AutoChromaFix\n"
             "import inspect as _insp\n"
             "_acf_kw = dict(accuracy=$accuracy, maxshift=$maxshift)\n"
             "try:\n"
             "    if 'nodisplay' in _insp.signature(AutoChromaFix).parameters:\n"
             "        _acf_kw['nodisplay'] = not $show      # the script writes 'U: h=.. v=..' onto the frame unless this is True\n"
             "except (TypeError, ValueError):\n"
             "    pass\n"
             "clip = AutoChromaFix(clip, **_acf_kw)"),
}

# --- film dirt (removeDirt.py, DustDenoise.py, RainbowSmooth.py)
FILTERS["selur_removedirt"] = {
    "name": "Remove dirt (RemoveDirt)",
    "desc": "RemoveDirt: the classic dust/dirt remover for film scans (a temporal median compared with the frame). "
            "Run it before the upscale so the model does not magnify the dirt." + _SELUR_NOTE,
    "plugins": ["zsmooth|vszip"], "pymod": "removeDirt",
    "params": [
        {"key": "limit", "label": "Limit", "type": "int", "default": 10, "min": 0, "max": 255},
        {"key": "repmode", "label": "Repair mode", "type": "int", "default": 16, "min": 0, "max": 32},
        {"key": "remgrainmode", "label": "Remove grain mode", "type": "int", "default": 17, "min": 0, "max": 32},
    ],
    "code": SELUR_IMPORT + (
             "from removeDirt import RemoveDirt\n"
             "clip = RemoveDirt(clip, limit=$limit, repmode=$repmode, remgrainmode=$remgrainmode)"),
}

FILTERS["selur_removedirtmc"] = {
    "name": "Remove dirt, motion compensated (RemoveDirtMC)",
    "desc": "RemoveDirtMC: dirt removal with motion compensation (MVTools), so moving objects are not mistaken for "
            "dirt. Slower, much better on action." + _SELUR_NOTE,
    "plugins": ["zsmooth|vszip", "mv"], "pymod": "removeDirt",
    "params": [
        {"key": "limit", "label": "Limit", "type": "int", "default": 6, "min": 0, "max": 255},
        {"key": "repmode", "label": "Repair mode", "type": "int", "default": 0, "min": 0, "max": 32},
        {"key": "remgrainmode", "label": "Remove grain mode", "type": "int", "default": 0, "min": 0, "max": 32},
        {"key": "block_size", "label": "Block size", "type": "int", "default": 16, "min": 4, "max": 32},
    ],
    "code": SELUR_IMPORT + (
             "from removeDirt import RemoveDirtMC\n"
             "clip = RemoveDirtMC(clip, limit=$limit, repmode=$repmode, remgrainmode=$remgrainmode, "
             "block_size=$block_size)"),
}

FILTERS["selur_dustdenoise"] = {
    "name": "Remove dust (DustDenoise)",
    "desc": "DustDenoise: a configurable dust remover with motion compensation and edge protection. The most capable "
            "of the dirt filters; it is also the heaviest." + _SELUR_NOTE,
    "plugins": ["mv"], "pymod": "DustDenoise",
    "params": [
        {"key": "limit", "label": "Limit (0 = profile)", "type": "int", "default": 0, "min": 0, "max": 255},
        {"key": "edge_thresh", "label": "Edge threshold", "type": "int", "default": 32, "min": 0, "max": 255},
        {"key": "tr", "label": "Temporal radius", "type": "int", "default": 2, "min": 0, "max": 6},
    ],
    "code": SELUR_IMPORT + (
             "from DustDenoise import DustDenoise\n"
             "clip = DustDenoise(clip, limit=($limit or None), edge_thresh=$edge_thresh, tr=$tr)"),
}

FILTERS["selur_rainbowsmooth"] = {
    "name": "Remove rainbow (RainbowSmooth, smooth)",
    "desc": "RainbowSmooth: smooths rainbow bands away with a blurred chroma, blended back where the colour differs "
            "most. A gentler alternative to the LUT-based removers." + _SELUR_NOTE,
    "pymod": "RainbowSmooth",
    "params": [
        {"key": "radius", "label": "Radius", "type": "int", "default": 3, "min": 1, "max": 16},
        {"key": "lthresh", "label": "Low threshold", "type": "int", "default": 0, "min": 0, "max": 255},
        {"key": "hthresh", "label": "High threshold", "type": "int", "default": 220, "min": 0, "max": 255},
    ],
    "code": SELUR_IMPORT + (
             "from RainbowSmooth import RainbowSmooth\n"
             "clip = RainbowSmooth(clip, radius=$radius, lthresh=$lthresh, hthresh=$hthresh)"),
}

# --- look / grain (addGrain.py, masked.py, proToon.py, rekt.py)
FILTERS["selur_grainfactory"] = {
    "name": "Add grain (GrainFactory3)",
    "desc": "GrainFactory3: adds three layers of synthetic film grain, weighted by brightness. Use it after a clean "
            "upscale to get the film look back (or to hide remaining banding)." + _SELUR_NOTE,
    "plugins": ["mv"], "pymod": "addGrain",
    "params": [
        {"key": "g1str", "label": "Grain in highlights", "type": "float", "default": 7.0, "min": 0, "max": 40, "step": 0.5},
        {"key": "g2str", "label": "Grain in midtones", "type": "float", "default": 5.0, "min": 0, "max": 40, "step": 0.5},
        {"key": "g3str", "label": "Grain in shadows", "type": "float", "default": 3.0, "min": 0, "max": 40, "step": 0.5},
    ],
    "code": SELUR_IMPORT + (
             "from addGrain import GrainFactory3\n"
             "clip = GrainFactory3(clip, g1str=$g1str, g2str=$g2str, g3str=$g3str)"),
}

FILTERS["selur_protoon"] = {
    "name": "Toon look (proToon)",
    "desc": "proToon: the full version of the line darkening, with line protection, an optional mask and edge-drawn "
            "support. For animation going through an upscale." + _SELUR_NOTE,
    "pymod": "proToon",
    "params": [
        {"key": "strength", "label": "Line darkening", "type": "float", "default": 48, "min": 0, "max": 200, "step": 1},
        {"key": "luma_cap", "label": "Luma cap", "type": "int", "default": 191, "min": 0, "max": 255},
        {"key": "threshold", "label": "Threshold", "type": "int", "default": 4, "min": 0, "max": 255},
        {"key": "thinning", "label": "Line thinning", "type": "float", "default": 0, "min": 0, "max": 100, "step": 1},
        {"key": "sharpen", "label": "Sharpen the lines", "type": "bool", "default": True},
    ],
    "code": SELUR_IMPORT + (
             "from proToon import proToon\n"
             "clip = proToon(clip, strength=$strength, luma_cap=$luma_cap, threshold=$threshold, "
             "thinning=$thinning, sharpen=$sharpen)"),
}

TEXTURE_HELPER = '''\
def _texture_transfer(clip, ref_path, radius=3, passes=1, edge=True, chroma=True, matrix="709"):
    """Lehmer-style merge: take the high-frequency detail (and optionally the chroma) of a reference clip
    (e.g. a Blu-ray of the same title) and merge it into the low frequencies of `clip` (e.g. a DVD), scaled to
    clip's size. Both must be already synced and colour-matched; this only transfers detail, it does not align."""
    import os as _os
    if not _os.path.isfile(ref_path):
        raise RuntimeError("Texture transfer: reference file not found: " + str(ref_path))
    if matrix in (None, "", "auto"):
        matrix = _matrix(clip, "auto")
    ref = _load(ref_path, _SRC_PREFER)
    # The reference is assumed to be colour-matched already; 4:4:4 16-bit keeps the detail we merge.
    if ref.width != clip.width or ref.height != clip.height:
        ref = core.resize.Bicubic(ref, width=clip.width, height=clip.height, format=vs.YUV444P16)
    else:
        ref = core.resize.Bicubic(ref, format=vs.YUV444P16)
    if clip.format.color_family == vs.YUV:
        base = core.resize.Bicubic(clip, format=vs.YUV444P16)
    else:
        base = core.resize.Bicubic(clip, format=vs.YUV444P16, matrix_s=matrix)

    def _merge(tv, cr):
        tv_high = core.std.MakeDiff(tv, tv.std.BoxBlur(hradius=radius, hpasses=passes, vradius=radius, vpasses=passes))
        tv_low = core.std.MakeDiff(tv, tv_high)
        cr_high = core.std.MakeDiff(cr, cr.std.BoxBlur(hradius=radius, hpasses=passes, vradius=radius, vpasses=passes))
        cr_high = core.std.Expr([tv_high, cr_high],
            "x 32768 - 3 pow y 32768 - 3 pow + x 32768 - 2 pow y 32768 - 2 pow 0.0001 + + / 32768 +")
        return core.std.MergeDiff(tv_low, cr_high)

    base_l = core.std.ShufflePlanes(base, 0, vs.GRAY)
    ref_l = core.std.ShufflePlanes(ref, 0, vs.GRAY)
    merged_l = _merge(base_l, ref_l)
    if edge:
        mask = None
        if hasattr(core, "edgemasks"):
            # EdgeMasks (the recommended replacement for TCanny). 'scale' is the zimg-style array form.
            for op in ("Tritical", "Sobel"):
                fn = getattr(core.edgemasks, op, None)
                if fn is not None:
                    try:
                        mask = fn(base_l, planes=[0], scale=[8.0])
                    except Exception:
                        mask = None
                    if mask is not None:
                        break
        elif hasattr(core, "tcanny"):
            mask = core.tcanny.TCanny(base_l, op=0, mode=1, sigma=0.1, scale=8.0, t_h=8.0, t_l=1.0, opt=1)
        if mask is not None:
            mask = core.std.Levels(mask, min_in=4000, min_out=0)
            merged_l = core.std.MaskedMerge(merged_l, base_l, mask)
    if chroma:
        out = core.std.ShufflePlanes([merged_l, ref, ref], [0, 1, 2], colorfamily=vs.YUV)
    else:
        out = core.std.ShufflePlanes([merged_l, base, base], [0, 1, 2], colorfamily=vs.YUV)
    return core.resize.Bicubic(out, format=clip.format)
'''

FILTERS["texture_transfer"] = {
    "name": "Texture / detail transfer (Lehmer merge)",
    "desc": "Combines a higher-quality reference of the same shot (e.g. a Blu-ray of a DVD) with your source: the "
            "reference's fine detail is merged into the source's low frequencies, edge detail of the source is kept, "
            "and the reference's sharper chroma can be added. The reference is opened separately and rescaled to the "
            "current size. The two sources MUST already be perfectly synced and aligned (e.g. with vs_align) and "
            "colour-matched (e.g. vs_colorfix) - this filter only transfers detail, it does not align or match "
            "colours. Use it as a PRE filter (best on the source before upscaling). Edge protection needs the "
            "EdgeMasks plugin (or the older TCanny); without either the edge step is skipped. Very different "
            "sources may look better without the edge mask or the reference chroma.",
    "plugins": ["edgemasks|tcanny"],
    "params": [
        {"key": "ref", "label": "Reference video file (Blu-ray etc.)", "type": "file", "default": ""},
        {"key": "radius", "label": "Detail radius (BoxBlur radius)", "type": "int", "default": 3, "min": 1, "max": 12},
        {"key": "passes", "label": "BoxBlur passes (higher = smoother split)", "type": "int", "default": 1, "min": 1, "max": 3},
        {"key": "edge", "label": "Protect edges (TCanny mask)", "type": "bool", "default": True},
        {"key": "chroma", "label": "Add the reference's chroma", "type": "bool", "default": True},
        {"key": "matrix", "label": "Colour matrix", "type": "select", "default": "auto", "options": ["auto", "709", "470bg", "170m", "2020ncl"]},
    ],
    "code": TEXTURE_HELPER + "clip = _texture_transfer(clip, $ref, radius=$radius, passes=$passes, edge=$edge, "
                            "chroma=$chroma, matrix=$matrix)",
}
FILTERS["selur_deblockqed"] = {
    "name": "Deblock (Deblock_QED)",
    "desc": "Removes compression blocks: deblocks the block edges and the block interiors separately, then merges. Good "
            "for blocky MPEG-2/H.264 sources. Needs the deblock plugin and a DCTFilter (zsmooth)." + _SELUR_NOTE,
    "plugins": ["deblock", "zsmooth|oxidctf|dctf|neo_smo"], "pymod": "deblock",
    "params": [
        {"key": "quant1", "label": "Quant, block edges (higher = stronger)", "type": "int", "default": 24, "min": 0, "max": 60},
        {"key": "quant2", "label": "Quant, block interiors", "type": "int", "default": 26, "min": 0, "max": 60},
        {"key": "aoff1", "label": "Alpha offset 1", "type": "int", "default": 1, "min": -6, "max": 6},
        {"key": "boff1", "label": "Beta offset 1", "type": "int", "default": 2, "min": -6, "max": 6},
        {"key": "aoff2", "label": "Alpha offset 2", "type": "int", "default": 1, "min": -6, "max": 6},
        {"key": "boff2", "label": "Beta offset 2", "type": "int", "default": 2, "min": -6, "max": 6},
        {"key": "uv", "label": "Chroma (3 = process, 2 = copy, 1 = leave)", "type": "int", "default": 3, "min": 1, "max": 3},
    ],
    "code": SELUR_IMPORT + (
             "from deblock import Deblock_QED\n"
             "clip = Deblock_QED(clip, quant1=$quant1, quant2=$quant2, aOff1=$aoff1, bOff1=$boff1, aOff2=$aoff2, "
             "bOff2=$boff2, uv=$uv)"),
}
FILTERS["selur_autodeblock"] = {
    "name": "Deblock (AutoDeblock)",
    "desc": "Measures how blocky each frame is and picks a Deblock_QED strength per frame (stronger on blocky frames, "
            "nothing on clean ones)." + _SELUR_NOTE,
    "plugins": ["deblock", "zsmooth|oxidctf|dctf|neo_smo"], "pymod": "deblock",
    "params": [
        {"key": "edgevalue", "label": "Edge mask threshold", "type": "int", "default": 24, "min": 0, "max": 255},
        {"key": "deblocky", "label": "Deblock luma", "type": "bool", "default": True},
        {"key": "deblockuv", "label": "Deblock chroma", "type": "bool", "default": True},
        {"key": "fast", "label": "Fast (cheaper deblock)", "type": "bool", "default": False},
        {"key": "redfix", "label": "Red fix", "type": "bool", "default": False},
    ],
    "code": SELUR_IMPORT + (
             "from deblock import AutoDeblock\n"
             "clip = AutoDeblock(clip, edgevalue=$edgevalue, deblocky=$deblocky, deblockuv=$deblockuv, "
             "fastdeblock=$fast, redfix=$redfix)"),
}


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
def _load_image(path):
    # A still image: BestSource (FFmpeg underneath) decodes it as a clip; keep only the first frame.
    if not hasattr(core, "bs"):
        raise RuntimeError("Opening an image needs the BestSource plugin (Settings > Install: BestSource). "
                           "It was not found in this VapourSynth.")
    try:
        c = core.bs.VideoSource(source=path, cachemode=0)      # cachemode 0: no index file next to the picture
    except vs.Error as _e:
        if "cachemode" not in str(_e):
            raise
        c = core.bs.VideoSource(source=path)
    return c[0]

def _fpng():
    # vsfpng (pip install vsfpng): registers itself as core.fpng. Load it from the package folder if it did not.
    if hasattr(core, "fpng"):
        return core.fpng
    try:
        import vsfpng
        if not hasattr(core, "fpng"):
            import glob, importlib.util
            _d = os.path.dirname(importlib.util.find_spec("vsfpng").origin)
            for _f in glob.glob(os.path.join(_d, "**", "*fpng*.dll"), recursive=True) + glob.glob(os.path.join(_d, "**", "*fpng*.so"), recursive=True):
                try:
                    core.std.LoadPlugin(_f)
                    break
                except Exception:
                    pass
    except ImportError:
        pass
    if hasattr(core, "fpng"):
        return core.fpng
    raise RuntimeError("Writing an image needs the vsfpng plugin (Settings > Install: vsfpng PNG writer, or: pip install vsfpng "
                       "with the Python your VapourSynth uses; it needs Python 3.12+).")

def _idx_base(path):
    # One folder for every index (the app sets VSU_INDEX_DIR), one file name per source file AND its size / date, so an
    # edited file is indexed again and an unchanged one never is.
    d = os.environ.get("VSU_INDEX_DIR")
    if not d:
        return None
    try:
        import hashlib
        os.makedirs(d, exist_ok=True)
        st = os.stat(path)
        return os.path.join(d, hashlib.sha1(("%s|%d|%d" % (os.path.abspath(path), st.st_size, st.st_mtime_ns)).encode("utf-8")).hexdigest()[:20])
    except OSError:
        return None

def _open_bs(path):
    base = _idx_base(path)
    if base:
        try:
            return core.bs.VideoSource(source=path, cachemode=4, cachepath=base)    # 4: always read AND write <base>.<track>.bsindex
        except vs.Error as _e:
            _log("BestSource index cache not used (%s)" % str(_e).strip()[:160])
    return core.bs.VideoSource(source=path)

def _load(path, prefer):
    if os.path.splitext(path)[1].lower() in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff", ".jp2", ".jxl", ".gif"}:
        return _load_image(path)
    order = {"bestsource": ["bs", "lsmas", "ffms2"],
             "lsmas": ["lsmas", "bs", "ffms2"],
             "ffms2": ["ffms2", "bs", "lsmas"]}[prefer]
    base = _idx_base(path)
    for n in order:
        if n == "bs" and hasattr(core, "bs"):
            return _open_bs(path)
        if n == "lsmas" and hasattr(core, "lsmas"):
            return core.lsmas.LWLibavSource(path, cachefile=base + ".lwi") if base else core.lsmas.LWLibavSource(path)
        if n == "ffms2" and hasattr(core, "ffms2"):
            return core.ffms2.Source(path, cachefile=base + ".ffindex") if base else core.ffms2.Source(path)
    raise RuntimeError("No source plugin available (need bs, lsmas or ffms2)")

_SRC_PREFER = "bestsource"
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


_DTYPE_CACHE: dict = {}


def onnx_input_dtype(path: str) -> int | None:
    """ONNX element type of the first real graph input: 1 = float32, 10 = float16 (None = unknown).
    Layout: ValueInfoProto.type(2) -> TypeProto.tensor_type(1) -> Tensor.elem_type(1)."""
    import mmap
    try:
        key = (path, os.path.getmtime(path))
    except OSError:
        return None
    if key in _DTYPE_CACHE:
        return _DTYPE_CACHE[key]
    dt = None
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
                    name, et = b"", None
                    for f2, sp2 in _pb_blobs(buf, *span):
                        if f2 == 1:
                            name = bytes(buf[sp2[0]:sp2[1]])
                        elif f2 == 2:
                            for f3, sp3 in _pb_blobs(buf, *sp2):
                                if f3 == 1:
                                    et = next((v for f4, w4, v in _pb_fields(buf, *sp3) if f4 == 1 and w4 == 0), None)
                    if name not in inits and et is not None:
                        dt = et
                        break
    except (OSError, ValueError, IndexError):
        pass
    _DTYPE_CACHE[key] = dt
    return dt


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


_ONNX_DTYPES = {1: "fp32", 2: "uint8", 3: "int8", 4: "uint16", 5: "int16", 6: "int32", 7: "int64", 9: "bool", 10: "fp16",
                11: "fp64", 12: "uint32", 13: "uint64", 16: "bf16", 17: "fp8", 18: "fp8", 19: "fp8", 20: "fp8"}
_INFO_CACHE: dict = {}


def onnx_info(path: str) -> dict:
    """What the model file itself is, read straight from the protobuf (no onnx package):
      weights   dominant weight precision by element count: fp32 / fp16 / bf16 / int8 / "fp16 + fp32" (mixed)
      dtype_in / dtype_out   precision of the graph input / output tensors
      in_ch / out_ch         channels of the graph input / output (None when dynamic)
      unshuffle              pixel-unshuffle factor used inside the network (0 = none): a SpaceToDepth node, or a first
                             convolution that takes 3*f*f channels while the graph input has 3
    Layout: GraphProto.node(1){input(1) output(2) op_type(4) attribute(5){name(1) i(3)}}, initializer(5){dims(1)
    data_type(2) name(8)}, input(11) / output(12) = ValueInfoProto{name(1) type(2)} -> tensor_type(1){elem_type(1)
    shape(2)}."""
    import mmap
    try:
        key = (path, os.path.getsize(path), os.path.getmtime(path))
    except OSError:
        return {}
    if key in _INFO_CACHE:
        return _INFO_CACHE[key]
    info: dict = {}

    def varints(buf, span):                      # a repeated int64 field, packed or not
        out = []
        for f, w, v in _pb_fields(buf, *span):
            out.append(v)
        return out

    def value_info(buf, span):                   # -> (name, elem_type, shape list)
        name, et, shape = b"", None, None
        for f2, sp2 in _pb_blobs(buf, *span):
            if f2 == 1:
                name = bytes(buf[sp2[0]:sp2[1]])
            elif f2 == 2:
                for f3, sp3 in _pb_blobs(buf, *sp2):
                    if f3 != 1:
                        continue
                    for f4, w4, v4 in _pb_fields(buf, *sp3):
                        if f4 == 1 and w4 == 0:
                            et = v4
                        elif f4 == 2 and w4 == 2:
                            shape = []
                            for f5, sp5 in _pb_blobs(buf, *v4):
                                if f5 == 1:
                                    shape.append(next((x for f6, w6, x in _pb_fields(buf, *sp5) if f6 == 1 and w6 == 0), None))
        return name, et, shape

    try:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as buf:
            graph = next((span for fn, span in _pb_blobs(buf, 0, len(buf)) if fn == 7), None)
            if graph is None:
                return {}
            inits, counts = {}, {}
            nodes, ins, outs, space = [], [], [], 0
            for fn, span in _pb_blobs(buf, *graph):
                if fn == 5:
                    name, dt, dims = b"", None, []
                    for f2, w2, v2 in _pb_fields(buf, *span):
                        if f2 == 8 and w2 == 2:
                            name = bytes(buf[v2[0]:v2[1]])
                        elif f2 == 2 and w2 == 0:
                            dt = v2
                        elif f2 == 1:
                            if w2 == 0:
                                dims.append(v2)
                            else:                                   # packed repeated int64
                                j = v2[0]
                                while j < v2[1]:
                                    d, j = _pb_varint(buf, j)
                                    dims.append(d)
                    inits[name] = dims
                    n = 1
                    for d in dims:
                        n *= max(d, 1)
                    kind = _ONNX_DTYPES.get(dt)
                    if kind and kind not in ("int64", "int32", "bool", "uint8") and n >= 16:
                        counts[kind] = counts.get(kind, 0) + n
                    elif kind in ("uint8",) and n >= 16:
                        counts["int8"] = counts.get("int8", 0) + n
                elif fn == 1:
                    nodes.append(span)
                elif fn == 11:
                    ins.append(span)
                elif fn == 12:
                    outs.append(span)
            real_in = [value_info(buf, sp) for sp in ins]
            real_in = [v for v in real_in if v[0] not in inits]
            out_v = [value_info(buf, sp) for sp in outs]
            if real_in:
                info["dtype_in"] = _ONNX_DTYPES.get(real_in[0][1])
                shp = real_in[0][2]
                info["in_ch"] = shp[1] if shp and len(shp) == 4 else None
            if out_v:
                info["dtype_out"] = _ONNX_DTYPES.get(out_v[0][1])
                shp = out_v[0][2]
                info["out_ch"] = shp[1] if shp and len(shp) == 4 else None
            if counts:
                tot = sum(counts.values())
                top = sorted(counts.items(), key=lambda kv: -kv[1])
                info["weights"] = top[0][0] if len(top) == 1 or top[1][1] < 0.1 * tot else " + ".join(k for k, _ in top[:2])
            unshuffle, seen_conv = 0, False
            for span in nodes:
                op, node_in, block = "", [], 0
                for f2, w2, v2 in _pb_fields(buf, *span):
                    if f2 == 4 and w2 == 2:
                        op = bytes(buf[v2[0]:v2[1]]).decode("ascii", "replace")
                    elif f2 == 1 and w2 == 2:
                        node_in.append(bytes(buf[v2[0]:v2[1]]))
                    elif f2 == 5 and w2 == 2:                       # attribute
                        aname, ai = b"", 0
                        for f3, w3, v3 in _pb_fields(buf, *v2):
                            if f3 == 1 and w3 == 2:
                                aname = bytes(buf[v3[0]:v3[1]])
                            elif f3 == 3 and w3 == 0:
                                ai = v3
                        if aname == b"blocksize":
                            block = ai
                if op == "SpaceToDepth" and block > 1 and not unshuffle:
                    unshuffle = block
                if op == "Conv" and not seen_conv and len(node_in) > 1:
                    seen_conv = True
                    dims = inits.get(node_in[1])
                    cin = info.get("in_ch")
                    if dims and len(dims) == 4 and not unshuffle and cin and dims[1] > cin and dims[1] % cin == 0:
                        r = dims[1] // cin
                        f_ = int(round(r ** 0.5))
                        if f_ * f_ == r and f_ > 1:
                            unshuffle = f_
            info["unshuffle"] = unshuffle
    except (OSError, ValueError, IndexError):
        return {}
    _INFO_CACHE[key] = info
    return info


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


def build_script(cfg: dict, input_path: str, mode: str = "encode", frame: int = 0, stage: str | None = None,
                 count: int = 1) -> str:
    """
    mode:
      encode      - full pipeline, for encoding / benchmarking
      preview_out - full pipeline, single frame at `frame` (render with vspipe -s 0 -e 0)
      (both preview modes render `count` consecutive frames starting at `frame`; count 1 = one frame)
      preview_src - source (+ pre filters) only, single frame. With NO model chosen it is the untouched source, so the
                    comparison against preview_out shows what the filter chain does (otherwise both sides would
                    already carry the pre filters and look identical)
    stage (benchmarks only): stop the pipeline early to time one part of it - "decode" (source only), "pre" (+ pre
      filters), "model1" / "model2" ... (+ up to and including that model), None / "full" (everything).
    The script reads an optional `report` variable (vspipe -a report=<path>) and writes a JSON file with
    clip info so the runner knows frames/fps/matrix before it starts ffmpeg.
    """
    cfg = _merge_cfg(cfg)
    pre_f, steps, post_f, has_model = split_chain(cfg)
    partial = bool(stage) and stage != "full"
    if partial:
        post_f = []
        if stage == "decode":
            pre_f, steps = [], []
        elif stage == "pre":
            steps = []
        elif stage.startswith("model"):
            keep, seen = [], 0
            for kind, it in steps:
                if kind == "model":
                    seen += 1
                    if seen > int(stage[5:]):
                        break
                keep.append((kind, it))
            steps = keep
    o = cfg["output"]
    src = cfg["source"]
    bits = int(o.get("bits", 10))

    L: list[str] = [HEADER]
    L.append(f"sys.path.insert(0, {str(BASE / 'vsfuncs')!r})   # helper modules shipped with the UI (chromableeding.py)")
    if int(cfg.get("threads") or 0) > 0:
        L.append(f"core.num_threads = {int(cfg['threads'])}")
    if int(cfg.get("cache_mb") or 0) > 0:
        L.append(f"core.max_cache_size = {int(cfg['cache_mb'])}      # MB: VapourSynth's frame cache (memory use)")
    L += [SOURCE_LOADER, MATRIX_HELPER]
    L.append(f"_SRC_PREFER = {src.get('plugin', 'bestsource')!r}")
    L.append(f"clip = _load({input_path!r}, _SRC_PREFER)")
    L.append("original = clip      # the untouched source, for Custom code filters")
    L.append("_src_w, _src_h, _src_fps = clip.width, clip.height, (clip.fps_num, clip.fps_den)")
    L.append(f"_MX = _matrix(clip, {src.get('matrix', 'auto')!r})")
    L.append("")

    img = is_image(input_path)
    L.append("# ===== PRE filters =====")
    if mode == "preview_src" and not has_model:
        L.append("# (no model chosen: the source preview is shown untouched, so it can be compared with the filtered output)")
    else:
        _pre_codes = [c for c in (render_filter(item) for item in pre_f) if c]
        if img and _pre_codes:
            L.append("if clip.format.color_family == vs.RGB:      # a still image is RGB; the pre filters are written for video (YUV)")
            L.append("    clip = core.resize.Bicubic(clip, format=vs.YUV444P8 if clip.format.bits_per_sample <= 8 else vs.YUV444P16, "
                     "matrix_s=_MX, dither_type='error_diffusion')")
        L += _pre_codes
    L.append("_pre_w, _pre_h = clip.width, clip.height      # size entering the upscale model (Auto crop's automatic scale)")
    L.append("")

    def emit_model(m, first, n):
        L.append("# ===== Upscale model" + (f" {n}" if n > 1 else "") + " =====")
        if first:
            L.append("import vsmlrt")
            L.append(BACKEND_HELPER)
        L.append("_pre_w, _pre_h = clip.width, clip.height      # size entering this upscale model (Auto crop's automatic scale)")
        backend = BACKEND_BY_ID.get(m.get("backend"), BACKENDS[0])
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
        # The plugin wants the clip in the precision the ONNX input actually has: a model saved in FP16 needs RGBH
        # ("the onnx requires input to be of type fp16"), and an FP32 model run without the FP16 option needs RGBS.
        _dt = onnx_input_dtype(str(m["path"]))
        if _dt == 10 and rgb_fmt != "vs.RGBH":
            rgb_fmt = "vs.RGBH"
            L.append("# model input is FP16 (saved as an FP16 model): feeding it half-float RGB (RGBH)")
        elif _dt == 1 and rgb_fmt == "vs.RGBH" and kw.get("fp16") != "True":
            rgb_fmt = "vs.RGBS"
            L.append("# model input is FP32 and the backend FP16 option is off: feeding it single-float RGB (RGBS)")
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
            if first:
                L.append(MXR_HELPER)
            L.append(f"_drop_mxr({model_path!r}, {f'({tile}, {tile})' if tile > 0 else '(clip.width, clip.height)'}, _backend_obj)")
        tile_arg = f"overlap=({overlap}, {overlap}), tilesize=({tile}, {tile}), " if tile > 0 else ""
        call = f"vsmlrt.inference({src_arg}, {model_path!r}, {tile_arg}backend=@@B@@{in_arg})"
        if backend["id"] == "dml" and kw.get("fp16") == "True":
            # DirectML sometimes cannot build a model in FP16 ("DmlGraphFusionHelper ... 80070057 The parameter is
            # incorrect", seen with Gelu/LayerNorm/flow-warp video models). Try once more in FP32 before giving up.
            kw32 = dict(kw, fp16="False")
            kwargs32 = ", ".join(f"{k}={v}" for k, v in kw32.items())
            L.append("try:")
            L.append(f"    clip = {call.replace('@@B@@', '_backend_obj')}")
            L.append("except vs.Error as _dml_err:")
            L.append("    if 'Dml' not in str(_dml_err) and 'CreateSessionFromArray' not in str(_dml_err):")
            L.append("        raise")
            L.append("    _log('[vsgen] DirectML could not initialise the model in FP16 - retrying in FP32')")
            L.append(f"    _backend_obj = _backend({backend['cls']!r}, {kwargs32})")
            L.append(f"    clip = {call.replace('@@B@@', '_backend_obj')}")
        else:
            L.append(f"clip = {call.replace('@@B@@', '_backend_obj')}")
        L.append("")


    if mode != "preview_src":
        _k = 0
        for _kind, _it in steps:
            if _kind == "filter":
                _code = render_filter(_it)
                if _code:
                    L.append(_code)
            else:
                _k += 1
                emit_model(_it, _k == 1, _k)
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
    _post_codes = [c for c in (render_filter(item) for item in post_f) if c] if (mode != "preview_src" and not partial) else []
    # (a matrix may only be given for a YUV input: zimg rejects one on an RGB clip)
    _mi = "**({} if clip.format.color_family == vs.RGB else {'matrix_in_s': _MX})"
    _rgb24 = (f"clip = getattr(core.resize, {kernel!r})(clip, format=vs.RGB24, {_mi}, "
              "dither_type='error_diffusion'%s)")
    if img and not partial:
        # A still image goes out as an 8-bit RGB PNG (vsfpng). With no post filters it goes straight from the model's RGB
        # to RGB24 (no chroma subsampling); post filters are written for video, so they get YUV 4:4:4 first.
        if mode == "preview_src":
            L.append(_rgb24 % "")
        elif _post_codes:
            L.append(f"clip = getattr(core.resize, {kernel!r})(clip, format={'vs.YUV444P10' if bits == 10 else 'vs.YUV444P8'}, "
                     f"matrix_s=_MX, {_mi}, range_s='limited', dither_type='error_diffusion'{size_expr})")
        else:
            L.append(_rgb24 % size_expr)
    elif mode == "preview_src" or partial:
        L.append("pass  # no conversion (source preview / partial benchmark stage)")
    else:
        # Always convert to the chosen output format, even with no model selected (lets you test
        # a filter chain on its own). matrix_in_s is set too: Bifrost/DotKill-style filters leave _Matrix unspecified (2), and a YUV->YUV convert
        # with only matrix_s then fails with 'no path between colorspaces (2/2/2 => 5/2/2)'. It is ignored for RGB input.
        L.append(f"clip = getattr(core.resize, {kernel!r})(clip, format={yuv}, matrix_s=_MX, matrix_in_s=_MX, "
                 f"range_s='limited', dither_type='error_diffusion'{size_expr})")
    L.append("")

    if mode != "preview_src":
        L.append("# ===== POST filters =====")
        L += _post_codes
        if img and not partial and _post_codes:
            L.append(_rgb24 % "")
        L.append("")

    L.append("# @@TAIL@@")        # everything above is independent of the frame number: the warm preview worker keeps it loaded
    if mode in ("preview_out", "preview_src"):
        if int(count) > 1:
            L.append(f"_pv0 = min({int(frame)}, clip.num_frames - 1)")
            L.append(f"clip = clip[_pv0:_pv0 + {int(count)}]")
        else:
            L.append(f"clip = clip[min({int(frame)}, clip.num_frames - 1)]")
        L.append("")

    if img and not partial:
        L.append("# vspipe -a png_out=<file>: write the (one-frame) result as a PNG with vsfpng")
        L.append("_png = globals().get('png_out')")
        L.append("if _png:")
        L.append("    clip = _fpng().Write(clip, _png, overwrite=True, compression=1)")
    L.append('''\
_rep = globals().get("report")
if _rep:
    with open(_rep, "w", encoding="utf-8") as _f:
        json.dump({"frames": clip.num_frames, "fps_num": clip.fps_num, "fps_den": clip.fps_den,
                   "width": clip.width, "height": clip.height, "matrix": _MX,
                   "src_width": _src_w, "src_height": _src_h}, _f)
clip.set_output()''')
    return "\n".join(L) + "\n"


def build_warm_script(app_dir: str, idle_seconds: float, trace_path: str = "") -> str:
    """The script vspipe runs for the warm preview worker (warmd.py); it never renders a clip itself. The app passes
    `vspipe -a port=<n> -a token=<t>`: the worker connects back to that local port."""
    return ("import sys\n"
            f"sys.path.insert(0, {str(app_dir)!r})\n"
            "import vapoursynth as vs\n"
            "import warmd\n"
            f"warmd.main({str(app_dir)!r}, {float(idle_seconds)!r}, int(globals().get('port') or 0), "
            f"str(globals().get('token') or ''), {str(trace_path)!r})\n"
            "vs.core.std.BlankClip(length=1).set_output()\n")


def build_index_script(input_path: str, plugin: str = "bestsource") -> str:
    """A script that only opens the source (no model, no filters) so the source filter builds its index. Opening the
    file is what indexes it: BestSource decodes it once and writes the index to its cache path, printing
    "index progress N%" on stderr while it does. A clip still has to be the output node, but vspipe gets no output
    file, so no frame is rendered. An image needs no index at all."""
    if is_image(input_path):
        return HEADER + SOURCE_LOADER + "_no_index_needed = True   # a still image is one frame\n"
    return (HEADER + SOURCE_LOADER + f"_SRC_PREFER = {plugin!r}\n"
            f"clip = _load({input_path!r}, _SRC_PREFER)\n"
            "_log('source ready:', f'{clip.width}x{clip.height}', clip.num_frames, 'frames')\n"
            "clip.set_output()\n")


# --------------------------------------------------------------------------------------
# Conditional parameters: a param with "show" is only displayed in the UI while the other params it names have one of
# the listed values (all keys must match). {"gt": n} / {"ne": [...]} are also understood. Display only: the value is
# still saved and passed to the filter code.
# --------------------------------------------------------------------------------------
_SHOW = {
    "autocrop": {
        "scale": {"mode": ["Source size x scale"]},
        "box": {"mode": ["Size / box"]},
        "bw": {"mode": ["Size / box"], "box": ["custom"]},
        "bh": {"mode": ["Size / box"], "box": ["custom"]},
        "value": {"mode": ["Height only", "Width only", "Percent"]},
        "arw": {"mode": ["Aspect ratio"]},
        "arh": {"mode": ["Aspect ratio"]},
    },
    "resizefit": {
        "value": {"mode": ["Height", "Width", "Percent"]},
        "box": {"mode": ["Fit in box"]},
        "bw": {"mode": ["Fit in box"], "box": ["custom"]},
        "bh": {"mode": ["Fit in box"], "box": ["custom"]},
        "pad": {"mode": ["Fit in box"]},
    },
    "dotkill": {
        "iterations": {"mode": ["S (spatial)"]},
        "offset": {"mode": ["T (spatio-temporal)", "Z (pseudo-spatial)"]},
        "order": {"mode": ["T (spatio-temporal)", "Z (pseudo-spatial)"]},
        "dupthresh": {"mode": ["T (spatio-temporal)"]},
        "tratio": {"mode": ["T (spatio-temporal)"]},
        "show": {"mode": ["T (spatio-temporal)"]},
    },
    "colorselect": {"hue_c": {"target": ["Custom hue"]}},
    "selur_td2": {"postsigma": {"postfft": {"gt": 0}}},
    "temporalfix_model": {"num_streams": {"backend": ["tensorrt"]}},
}
for _fid, _rules in _SHOW.items():
    for _p in FILTERS.get(_fid, {}).get("params", []):
        if _p["key"] in _rules:
            _p["show"] = _rules[_p["key"]]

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


def live_output_args(path: str, matrix: str = "709", every: int = 1, width: int = 640) -> list[str]:
    """A second ffmpeg output: a small JPEG of every `every`-th frame, overwritten each time (-update 1), so the UI can show
    the frames as they come out of the pipeline. Goes AFTER the real output, so its options only apply to it."""
    m = SWS_MATRIX.get(matrix, "bt709")
    vf = ("select=not(mod(n\\,%d))," % every) if every > 1 else ""
    vf += (f"scale=min({int(width)}\\,iw):-2:flags=fast_bilinear:in_color_matrix={m}:in_range=tv:"
           f"out_color_matrix=bt601:out_range=pc,format=yuvj420p")      # JPEG is BT.601 full range
    return ["-map", "0:v:0", "-an", "-sn", "-dn", "-vf", vf, "-q:v", "6", "-f", "image2", "-update", "1", path]


def build_ffmpeg(cfg: dict, ffmpeg: str, source_file: str, out_file: str, matrix: str,
                 live: str | None = None, live_every: int = 2) -> list[str]:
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
    if live:
        cmd += live_output_args(live, matrix, live_every)
    return cmd


# A 4K preview is ~8 MP per layer. The compare box draws two of them on top of each other (clip-path in slider
# mode, visibility in click mode), and that much texture is enough to make a WebView2/GPU fall back to a black
# surface. Previews are therefore capped to this box - never upscaled, aspect kept - and the native size is still
# reported separately so labels and estimates keep using the real resolution.
PREVIEW_MAX_W, PREVIEW_MAX_H = 2560, 1440


def preview_size(w: int | None, h: int | None, max_w: int = PREVIEW_MAX_W, max_h: int = PREVIEW_MAX_H):
    """Largest even size that fits the preview box, or None when the frame already fits (no rescale needed)."""
    if not w or not h or w < 2 or h < 2:
        return None
    k = min(1.0, max_w / w, max_h / h)
    if k >= 1.0:
        return None
    return max(2, int(w * k) // 2 * 2), max(2, int(h * k) // 2 * 2)


def build_preview_video_ffmpeg(ffmpeg: str, out_mp4: str, matrix: str, size: tuple[int, int] | None = None,
                               live: str | None = None) -> list[str]:
    """Short, near-lossless H.264 clip for the in-browser player (8-bit 4:2:0, even size, frame rate from the y4m header)."""
    m = SWS_MATRIX.get(matrix, "bt709")
    scale = (f"scale={size[0]}:{size[1]}:flags=lanczos:" if size else "scale=trunc(iw/2)*2:trunc(ih/2)*2:")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "yuv4mpegpipe", "-i", "-",
           "-vf", scale + f"in_color_matrix={m}:in_range=tv:out_color_matrix={m}:out_range=tv,format=yuv420p",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "10", "-g", "12", "-pix_fmt", "yuv420p",
           "-colorspace", {"bt601": "smpte170m"}.get(m, m), "-an", "-movflags", "+faststart", out_mp4]
    if live:
        cmd += live_output_args(live, matrix, 1)
    return cmd


def build_preview_ffmpeg(ffmpeg: str, out_png: str, matrix: str, size: tuple[int, int] | None = None) -> list[str]:
    m = SWS_MATRIX.get(matrix, "bt709")
    scale = f"scale={size[0]}:{size[1]}:flags=lanczos:" if size else "scale="
    return [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-f", "yuv4mpegpipe", "-i", "-",
            "-frames:v", "1", "-vf", f"{scale}in_color_matrix={m}:in_range=tv,format=rgb24", out_png]


def browser_matrix(matrix: str) -> str:
    """Matrix for ffmpeg's preview scale filter. y4m carries no colour tags, so ffmpeg reads it as tv-range BT.601;
    a 2020 clip converted with 709 then looks far too dull in the compare box. Everything but 2020 is previewed as
    709 (SD clips are off by a little, HD ones are exact), and 2020 keeps BT.2020 nc."""
    return "2020ncl" if matrix == "2020ncl" else "709"


# --------------------------------------------------------------------------------------
# Environment probe script (run through vspipe -i)
# --------------------------------------------------------------------------------------
PROBE_SCRIPT = '''\
import os, sys, json, shutil, importlib.util, vapoursynth as vs
core = vs.core
for _p in filter(None, os.environ.get("VSU_PYPATH", "").split(os.pathsep)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
for _p in filter(None, os.environ.get("VSU_PYPATH", "").split(os.pathsep)):
    _d = os.path.join(_p, "selur_hybrid")
    if os.path.isdir(_d) and _d not in sys.path:
        sys.path.append(_d)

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
# Selur's modules are copied into vs-scripts/selur_hybrid: check that folder first, so an unrelated PyPI package that
# merely shares a name ("color", "edge", "denoise") cannot make a missing script look installed.
_selur_dirs = [os.path.join(_p, "selur_hybrid") for _p in os.environ.get("VSU_PYPATH", "").split(os.pathsep) if _p]
_SELUR_MODS = ("degrain", "dehalo", "dering", "deblock", "sharpen", "deband", "denoise", "antiAliasing",
               "artifacts", "color", "chromashift", "derainbow", "decrawl", "removeDirt", "DustDenoise",
               "RainbowSmooth", "chromaBleeding", "autoChromaFix", "addGrain", "proToon", "msmoosh",
               "hysteria", "linedarken", "edge", "gaussblur", "fromDoom9", "deblendS", "helpers", "misc")
res["pymods"].update({m: any(os.path.isfile(os.path.join(d, m + ".py")) for d in _selur_dirs) or
                       (not _selur_dirs and importlib.util.find_spec(m) is not None) for m in _SELUR_MODS})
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
