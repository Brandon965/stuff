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
