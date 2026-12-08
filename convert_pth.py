"""Convert a PyTorch super-resolution checkpoint (.pth / .pt / .ckpt / .safetensors) to ONNX for vs-mlrt.

Run with the portable VapourSynth Python (the web UI does this for you):
    python convert_pth.py MODEL.pth OUTPUT.onnx [--opset 17] [--size 64] [--fixed]

The architecture is detected by spandrel. The export uses dynamic batch/height/width axes, so the tile size and
full-frame settings of the UI keep working; --fixed bakes in --size x --size instead (rarely needed).
Progress is printed as one JSON object per line: {"msg": ...}, finally {"ok": true, ...} or {"error": ...}.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys


def say(**kw):
    print(json.dumps(kw), flush=True)


def fail(msg):
    say(error=msg)
    sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--opset", type=int, default=17)
    ap.add_argument("--size", type=int, default=64, help="size of the dummy input used for tracing")
    ap.add_argument("--fixed", action="store_true", help="export a fixed input size instead of dynamic axes")
    a = ap.parse_args()

    say(msg="Loading PyTorch ...")
    try:
        import torch
    except Exception as e:
        fail(f"PyTorch is not installed in this Python ({e}). Install \"Model conversion (.pth, spandrel + PyTorch)\" "
             "in Settings > Plugins & filters.")
    try:
        from spandrel import ModelLoader
    except Exception as e:
        fail(f"spandrel is not installed in this Python ({e}). Install \"Model conversion (.pth, spandrel + PyTorch)\" "
             "in Settings > Plugins & filters.")

    say(msg=f"Reading {os.path.basename(a.src)} ...")
    try:
        desc = ModelLoader().load_from_file(a.src)
    except Exception as e:
        fail(f"spandrel could not load this file: {e}. It may be a training checkpoint, a model type spandrel does "
             "not support, or not a super-resolution model.")

    arch = getattr(getattr(desc, "architecture", None), "name", None) or type(desc.model).__name__
    scale = int(getattr(desc, "scale", 0) or 0)
    cin = int(getattr(desc, "input_channels", 3) or 3)
    cout = int(getattr(desc, "output_channels", 3) or 3)
    say(msg=f"Architecture: {arch}, scale {scale}x, {cin} -> {cout} channels", arch=arch, scale=scale)
    if getattr(desc, "purpose", "SR") not in ("SR", "Restoration", None) and "SR" not in str(getattr(desc, "purpose", "SR")):
        say(msg=f"Note: spandrel reports this as a '{desc.purpose}' model.")
    if cin != 3 or cout != 3:
        fail(f"Only 3-channel (RGB) models can be used: this one is {cin} -> {cout} channels.")

    # input size: respect the architecture's minimum / multiple (e.g. window-based transformers)
    size = max(8, a.size)
    req = getattr(desc, "size_requirements", None)
    if req is not None:
        mn = int(getattr(req, "minimum", 0) or 0)
        mul = int(getattr(req, "multiple_of", 1) or 1)
        size = max(size, mn)
        if mul > 1:
            size = int(math.ceil(size / mul) * mul)
    model = desc.model.eval().float().cpu()
    x = torch.rand(1, 3, size, size)

    with torch.no_grad():
        try:
            ref = model(x)
        except Exception as e:
            fail(f"The model failed on a {size}x{size} test input: {e}")
    if tuple(ref.shape[-2:]) != (size * scale, size * scale) and scale:
        say(msg=f"Note: output was {tuple(ref.shape[-2:])} for a {size}x{size} input (expected scale {scale}x).")
    real_scale = int(round(ref.shape[-1] / size))

    kw = dict(input_names=["input"], output_names=["output"], opset_version=a.opset, do_constant_folding=True)
    if not a.fixed:
        kw["dynamic_axes"] = {"input": {0: "batch", 2: "height", 3: "width"}, "output": {0: "batch", 2: "height", 3: "width"}}
    say(msg=f"Exporting to ONNX (opset {a.opset}, {'fixed %dx%d' % (size, size) if a.fixed else 'dynamic shapes'}) ...")
    try:
        with torch.no_grad():
            try:
                torch.onnx.export(model, x, a.dst, dynamo=False, **kw)    # classic exporter: no onnxscript needed
            except TypeError:                                              # torch < 2.5 has no `dynamo` argument
                torch.onnx.export(model, x, a.dst, **kw)
    except Exception as e:
        try:
            os.remove(a.dst)
        except OSError:
            pass
        hint = ""
        if not a.fixed:
            hint = " Transformer models often cannot be exported with dynamic shapes; try again with a fixed size."
        fail(f"ONNX export failed: {str(e).splitlines()[0] if str(e) else type(e).__name__}.{hint}")

    mb = round(os.path.getsize(a.dst) / 1048576, 1)
    try:
        import onnx
        onnx.checker.check_model(a.dst)
        say(msg="ONNX file checked.")
    except ImportError:
        pass
    except Exception as e:
        say(msg=f"Warning: the ONNX checker complained: {str(e).splitlines()[0]}")
    say(ok=True, path=a.dst, arch=arch, scale=real_scale, size_mb=mb, fixed=a.fixed, msg=f"Done: {mb} MB, {real_scale}x.")


if __name__ == "__main__":
    main()
