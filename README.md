# VS Upscale WebUI

A local web UI that builds a VapourSynth script from a filter chain + an ONNX upscale model (via
[vs-mlrt](https://github.com/AmusementClub/vs-mlrt)), runs it with `vspipe`, and pipes it to `ffmpeg`.
You pick the **backend** (MIGraphX / DirectML / NCNN-Vulkan / …) per run, so you can compare them directly.

```
source -> [pre filters] -> RGB -> vsmlrt.inference(model, backend, tiles) -> YUV -> [post filters] -> vspipe | ffmpeg
```

## Setup (Windows)

1. **Python 3.10+** and the dependencies of this UI: just double-click `run.bat` (creates a venv, installs Flask,
   opens http://127.0.0.1:8787).
2. **VapourSynth** (portable or installer), with `vspipe.exe` reachable. If it is not on `PATH`, set its full path in
   *Settings*.
3. **vs-mlrt**: download an archive from <https://github.com/AmusementClub/vs-mlrt/releases> and extract it into your
   VapourSynth `plugins` folder (and put `vsmlrt.py` where Python can import it, e.g. `Lib\site-packages`, or the
   portable `vs-scripts` folder).
   - AMD / MIGraphX: the `vsmlrt-windows-x64-migraphx` archive (v15.3 introduced experimental Windows support).
   - DirectML / NCNN-Vulkan: included in that archive, or in `vsmlrt-windows-x64-generic-gpu`.
4. A source filter: **BestSource** (`bs`) recommended; L-SMASH-Works / FFMS2 also work.
5. **ffmpeg** on `PATH` (or set its path in Settings). `hevc_amf` / `av1_amf` need a build with AMF (the gyan.dev / BtbN
   "full"/gpl builds have it).
6. Put `.onnx` upscaling models in `models\` (or any folder listed in Settings), or use *Upload .onnx* in the UI.

Open **Settings** first: the *Re-detect* button shows what VapourSynth sees (plugins, vsmlrt backends,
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
- On 8 GB, start with a tile of 256-512 with ~16 px overlap and 1 stream, then raise it while it stays stable.
- Use *Extra PATH entries* / *Extra environment variables* in Settings to point at your HIP / MIGraphX runtime
  (e.g. `ROCM_PATH=...`) without touching system settings.
- The MIGX wrapper in vs-mlrt v15.3 always uses device 0.
- Compatibility of the bundled HIP runtime with RDNA 4 (gfx1200) depends on the vs-mlrt build. The v15.3 notes list
  HIP 6.1.2; AMD added RDNA 4 compute support in ROCm 6.4.1. If compile or first inference fails, check the newest
  vs-mlrt release for a newer HIP runtime, and compare against DirectML / NCNN, which don't depend on ROCm.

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
