# VS Upscale WebUI

A local web UI that builds a VapourSynth script from a filter chain + an ONNX upscale model (via
[vs-mlrt](https://github.com/AmusementClub/vs-mlrt)), runs it with `vspipe`, and pipes it to `ffmpeg`.
You pick the **backend** (MIGraphX / DirectML / NCNN-Vulkan / …) per run, so you can compare them directly.

```
source -> [pre filters] -> RGB -> vsmlrt.inference(model, backend, tiles) -> YUV -> [post filters] -> vspipe | ffmpeg
```

## Setup (Windows)

1. **Python 3.10+**, then double-click `run.bat`. It creates a venv, installs the UI's dependencies (Flask, py7zr)
   and opens http://127.0.0.1:8787.
2. Open **Settings > Components** and press **Install missing**. The UI downloads and sets up, into the `tools\`
   folder next to `app.py` (nothing is installed system-wide):

   | Component | What you get |
   | --- | --- |
   | VapourSynth (portable) | `VSPipe.exe` + embedded Python, via VapourSynth's own portable install script |
   | ffmpeg | BtbN `win64-gpl` build (x264/x265/SVT-AV1/AMF/FFV1) |
   | vsmlrt.py | the vs-mlrt Python wrapper |
   | BestSource | the `bs` source filter |
   | DirectML / ONNX Runtime (pip wheel) | `vapoursynth-mlrt-ort` from PyPI (any DX12 GPU, plus CPU) |
   | NCNN Vulkan (pip wheel) | `vapoursynth-mlrt-ncnn` from PyPI (any Vulkan GPU) |
   | BM3D denoise, GPU / Vulkan (pip wheel) | `vapoursynth-bm3dvk2` from PyPI (any Vulkan GPU, Python 3.12+) |
   | BM3D denoise (pip wheel) | `vapoursynth-bm3d` from PyPI (plugin API 4, CPU only) plus `libfftw3f-3.dll` from fftw.org, placed in the portable root |
   | vs_temporalfix (pip) | `vs-temporalfix` from PyPI, then an `import vs_temporalfix` check whose result is shown in the log |
   | MIGraphX (pip wheel) | `vapoursynth-mlrt-migx` from PyPI. **Linux only**: PyPI has no Windows wheel, so the UI greys this out (and the server refuses it) on any other OS |

   The vs-mlrt backends are installed only as pip wheels, into the portable Python. The UI no longer downloads the
   vs-mlrt plugin DLL archives (`vsmigx`, `vsort`, `vsncnn`, HIP runtime). If an older install left one of those
   DLLs in `vs-plugins`, installing the matching wheel moves it aside (`.disabled`) so the plugin isn't loaded twice.
   Versions are looked up at install time, so *Install / update selected* also updates a wheel. The GitHub API allows ~60 unauthenticated requests per hour; if you hit
   that, set a `GITHUB_TOKEN` environment variable before starting the UI. Tools in `tools\` are used automatically
   unless you set an explicit full path in Settings. To use your own VapourSynth instead, set the vspipe path and
   install the plugins yourself. To reinstall VapourSynth, delete `tools\vapoursynth-portable` first.
3. **Not downloaded: the AMD graphics driver.** Radeon GPU backends need a current Adrenalin driver from amd.com;
   that is a system component the UI cannot and should not install for you.
4. Put `.onnx` upscaling models in `models\` (or any folder listed in Settings), or use *Upload .onnx* in the UI.

NVIDIA users: the CUDA/TensorRT packages are multi-gigabyte split archives and are not part of the automatic setup;
install them manually from the vs-mlrt releases into `tools\vapoursynth-portable\vs-plugins`.

Check **Settings** after installing: the *Re-detect* button shows what VapourSynth sees (plugins, vsmlrt backends,
`migraphx-driver`). Backends that are not detected get a red dot.

## Using it

1. Add one or more input videos (paste paths or *Browse*). Each path becomes its own encode job.
2. Add **pre filters** (denoise, crop, deinterlace…), pick the **model** and **backend**, set the **tile size**, add
   **post filters** (deband, sharpen, grain…), then choose the output size and encoder.
3. **Render preview** renders one frame through the whole chain (with a before/after slider).
   **Benchmark** pushes N frames through the chain without encoding and reports fps and start-up time.
   Run it once per backend to compare them.
4. **Add to queue** to encode. The generated `.vpy` is shown live in the *Generated script* panel.

Everything you set can be saved as a preset.

### MIGraphX tips (RX 9060 XT 8 GB)

- MIGraphX compiles the model to an `.mxr` program for **one fixed tile shape** and caches it. The first run per
  (model, tile size, fp16) combination is slow; later runs start quickly. Changing the tile size recompiles.
- If compilation fails on a newer GPU generation (RDNA 4 / gfx1200), the HIP runtime in your MIGraphX build is the
  likely cause; compare against DirectML / NCNN, which don't depend on ROCm.
- On 8 GB, start with a tile of 256-512 with ~16 px overlap and 1 stream, then raise it while it stays stable.
- Use *Extra PATH entries* / *Extra environment variables* in Settings to point at your HIP / MIGraphX runtime
  (e.g. `ROCM_PATH=...`) without touching system settings.
- The MIGX wrapper in vs-mlrt v15.3 always uses device 0.

## FFV1 (lossless) export

Pick **FFV1 (lossless, CPU)** as the encoder. It is intra-only with per-slice CRCs and always goes into Matroska
(MP4 can't hold it, so the container switches to MKV automatically). The *Preset* menu chooses the coder:
`archival` (range coder, smaller files) or `fast` (Golomb-Rice, much quicker, larger). There is no quality setting;
8- and 10-bit 4:2:0 are available. Expect files many times larger than an x265 encode. Add your own ffmpeg flags in
*Extra ffmpeg args* (later flags override, e.g. `-slices 16`).

## Denoising and temporal-stability filters

Add these from the filter list (the UI warns if the plugin/module is missing):

| Filter | Needs | Notes |
| --- | --- | --- |
| Denoise (BM3D, GPU / Vulkan) | `vapoursynth-bm3dvk2` (set up by the UI; Python 3.12+) | works on AMD / NVIDIA / Intel; needs a Vulkan 1.4 driver with subgroup support; best as a **pre** filter |
| Denoise (BM3D, CPU) | `vapoursynth-bm3d` + `libfftw3f-3.dll` (set up by the UI; Python 3.12+) | CPU only (not GPU accelerated); best as a **pre** filter; V-BM3D via *Temporal radius* |
| Temporal fix (AI model) | `vs-temporalfix` (set up by the UI) | **post** filter; DirectML backend works on AMD (Windows). The `cuda`/`cpu` backends also need PyTorch and `tensorrt` needs `vs_temporalfix[tensorrt]` from the NVIDIA index; the UI does not install those |
| Temporal fix (classic, CPU) | `vs-temporalfix` (set up by the UI) | **post** filter; mainly for 2D animation |

*Settings > Set up components > Install missing* installs all of these. To do it by hand, use the portable VapourSynth's
own Python, e.g. `tools\vapoursynth-portable\python.exe -m pip install vapoursynth-bm3dvk2 vapoursynth-bm3d vs-temporalfix`.
The BM3D filter converts to 32-bit float and back for you; on YUV video only the luma plane is denoised and
chroma is passed through. Presets that used the old BM3D (HIP/CUDA/CPU) filters will have those entries dropped; add *Denoise (BM3D, GPU / Vulkan)* or *(CPU)* instead. *Temporal fix (AI model)* needs RGBH and converts automatically using the
clip's colour matrix.

## Adding your own filters

Create `custom_filters.json` next to `app.py` (restart the server). Same shape as the built-ins in `vsgen.py`:

```json
{
  "my_unsharp": {
    "name": "Unsharp (std.Convolution)",
    "desc": "Simple 3x3 sharpen.",
    "params": [
      {"key": "amount", "label": "Amount", "type": "float", "default": 0.5, "min": 0, "step": 0.1}
    ],
    "code": "clip = core.std.Convolution(clip, matrix=[0,-$amount,0,-$amount,1+4*$amount,-$amount,0,-$amount,0])"
  }
}
```

`$name` placeholders are replaced with the parameter values. Types: `int`, `float`, `bool`, `select` (with
`options`), `text` (inserted as a quoted string), `code` (inserted raw). Optional `plugin` / `pymod` keys show a
"missing" badge when the plugin or Python module is not detected. For one-offs use the built-in
*Custom VapourSynth code* filter.

New backends are one entry in `BACKENDS` in `vsgen.py` (`cls` is the attribute name on `vsmlrt.Backend`).
Parameters the installed `vsmlrt.py` doesn't know are dropped automatically and logged.

## Notes

- The server binds to `127.0.0.1` only. It can read your disk and run processes; don't expose it to a network.
- Output is written to `<name> [upscaled].mkv` next to the source (or your output folder) via a `.partial` file,
  which is renamed on success and deleted on failure/cancel.
- Audio, subtitles, attachments (fonts) and chapters are copied from the source by default.
- Logs and the generated scripts per job are in `data\jobs\<id>\`.
