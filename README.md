# VS Upscale WebUI

A local web UI that builds a VapourSynth script from a filter chain + an ONNX upscale model (via
[vs-mlrt](https://github.com/AmusementClub/vs-mlrt)), runs it with `vspipe`, and pipes it to `ffmpeg`.
You pick the **backend** (MIGraphX / DirectML / NCNN-Vulkan / …) per run, so you can compare them directly.

```
source -> [pre filters] -> RGB -> vsmlrt.inference(model, backend, tiles) -> YUV -> [post filters] -> vspipe | ffmpeg
```

## Desktop window instead of a browser tab (optional)

Double-click **`run_desktop.bat`** instead of `run.bat`. It opens the same UI in its own native window (Microsoft Edge
WebView2, which Windows 10/11 already has) with its own taskbar icon and no console. Compared with a tab:

- **Open video** uses the normal Windows file dialog.
- Closing the window while an encode, queue or setup is running **asks first**; quitting stops `vspipe`/ffmpeg properly.
- Settings and window state persist (`data\webview`). Output of the windowless run is in `data\desktop.log`.
- If the app is already running, the window attaches to it instead of starting a second copy.
- If `pywebview` can't start, it opens your browser instead.

It needs `pywebview` (installed by the launcher), which depends on `pythonnet`; if pip fails, use Python 3.12 or 3.13.
`run.bat` (browser) keeps working exactly as before.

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
   | MIGraphX (pip wheel) | `vapoursynth-mlrt-migx` from PyPI. **Linux only**: PyPI has no Windows wheel, so the UI greys this out (and the server refuses it) on any other OS |


### Plugins & filters tab

**Settings > Plugins & filters** has the optional filter plugins, so the Settings tab stays short (VapourSynth, ffmpeg,
vsmlrt.py, BestSource and the three backends). They install with pip into the portable Python, the same way:

   | Component | What you get |
   | --- | --- |
   | Bifrost derainbow (pip wheel) | `vapoursynth-bifrost` from PyPI (Python 3.12+) |
   | BM3D denoise, GPU / Vulkan (pip wheel) | `vapoursynth-bm3dvk2` from PyPI (any Vulkan GPU, Python 3.12+) |
   | BM3D denoise (pip wheel) | `vapoursynth-bm3d` from PyPI (plugin API 4, CPU only) plus `libfftw3f-3.dll` from fftw.org, placed in the portable root |
   | vs_temporalfix (pip) | `vs-temporalfix` from PyPI, then an `import vs_temporalfix` check whose result is shown in the log |
   | KNLMeansCL denoise (pip wheel) | `vapoursynth-knlmeanscl` from PyPI (OpenCL; used by the *Denoise (KNLMeansCL)* filter) |
   | MVTools (pip wheel) | `vapoursynth-mvtools` from PyPI (`core.mv`; used by the *Denoise (MVTools MDegrain)* filter, or from *Custom VapourSynth code*) |
   | DotKill (pip wheel) | `vapoursynth-dotkill` from PyPI (`core.dotkill`: DotKillS / DotKillT / DotKillZ; used by the *Dot crawl removal (DotKill)* filter) |

Below that, **Find more on PyPI** is a package search. PyPI has no keyword-search API, so it works like this: the
UI downloads PyPI's list of project names once (about 10 MB, cached in `tools\_cache`, refreshed daily), matches your
text against the *names*, and then asks PyPI's JSON API for the summary, version and file list of the matches. By default only
VapourSynth-related names are shown (`vapoursynth-*`, `vs*`, `*vsfunc`, checked against the package's own metadata);
tick *Search all of PyPI* to drop that filter, or leave the box empty to browse every `vapoursynth-*` package. Each result
shows whether it has a prebuilt Windows wheel, and *Install* runs `pip install` for it in the portable Python
(`--only-binary`, so source builds are never attempted). An optional *extra index URL* (a PEP 503 "simple" index, for
wheels hosted outside PyPI) is searched together with PyPI and used when you install one of its results. Packages
installed from the search are listed under the box; to remove one, run
`tools\vapoursynth-portable\python.exe -m pip uninstall <name>`.
Clicking the red *missing* badge on a filter opens this tab.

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

**PyTorch models (.pth / .pt / .ckpt / .safetensors).** vs-mlrt only runs ONNX, so these are converted once. Install
*Model conversion for .pth / .pt / .safetensors (spandrel + PyTorch)* in *Settings > Plugins & filters* (pip installs
spandrel and the CPU PyTorch build, several hundred MB, needed only for converting), then press **Convert .pth...** in the
Upscale model section. spandrel detects the architecture; the result is saved as `<name>.onnx` in the first models
folder and selected. It is exported with dynamic shapes so tiling works. CNN models (ESRGAN, RealESRGAN, Compact, SPAN,
AnimeJaNai...) convert well; transformer models (SwinIR, DAT, HAT) may fail or need *Fixed input size* under
*Conversion options*, and the NCNN backend rejects some of them. Only 3-channel RGB models are supported. You can also run
`python convert_pth.py MODEL.pth OUT.onnx` with any Python that has spandrel and torch (set `VSU_CONVERT_PYTHON` to make
the UI use it).

**Model info.** Under the backend description, the selected model's file is inspected and summarised: weight precision
(fp32 / fp16 / bf16 / int8, or a mix), input/output precision, whether it contains a pixel-unshuffle (a SpaceToDepth
node, or a first convolution taking 3x4 or 3x16 channels), and multi-frame video models. The generated script then feeds the clip in the matching precision automatically (an fp16 model gets half-float RGB / RGBH; an
fp32 model gets single-float RGB / RGBS unless the backend's FP16 option is on).

**Resize within source.** A pre/post filter that shrinks the frame it receives while keeping its aspect ratio and never
making it larger (unless *Allow making the frame larger* is on), e.g. 768x576 -> 720x540 with *Height* 540. Modes: *Height*,
*Width*, *Percent*, or *Fit in box* (the largest size inside a box such as 768x576, 640x512 or 1472x1088 -- the box list
holds common SD / static-model sizes, or use a custom box; *Pad* adds black bars to reach the exact box size). Sizes are
rounded to a multiple of 2/4/8/16/32 (8 or 16 suit static-shape ONNX models).

**Source timeline.** Above the preview is a timeline of the first input video. Hover it for a thumbnail (up to 400 px
wide) with the frame number and timecode; click or drag to set the *Frame #* the preview uses; ‹ › step one frame.
Yellow dots mark frames you already previewed. Thumbnails are made by ffmpeg on demand and cached in `data/thumbs`
(the cache is trimmed automatically). Duration and frame rate are read with `ffmpeg -i`, so ffprobe isn't needed; for
variable-frame-rate files the frame number is an approximation of the time position.

**Frame-range preview (play and compare a clip).** Set *Frames* next to *Frame #* to more than 1 (e.g. 48 = 2 s at 24 fps, max 480) and
*Render preview* renders that many consecutive frames, starting at *Frame #*, through the whole chain. The source and the result
each become a short near-lossless H.264 clip (`src.mp4`, `out.mp4`, plus a PNG of the first frame) that plays in the browser, locked
together: *Slider*, *A/B click* and *Side by side* then compare moving video. The bar under the picture has first / previous / next
frame, play-pause, a frame scrubber, speed (0.1x-2x) and loop; `Space` plays, the arrow keys step one frame. Zoom sync and Diff show the
first frame of the clip. Several models (*Compare several models...*) work with ranges too: each model becomes its own clip, pick any
two as A and B. Clips live in the job folder, so they disappear when the job is cleared or the app restarts. The browser must play
H.264 (Chrome, Edge and Firefox do).

**Saving frames.** *Save A*, *Save B* and *Save both* (next to *Clear*, above the picture) download the frame you are looking at as a PNG
named after the source or model and the frame number (e.g. `source_frame13.png`). For a still preview you get the exact PNG the server
rendered; for a playing clip you get the frame on screen, taken from the preview clip (near-lossless H.264). For a perfectly lossless PNG of
one frame of a clip, set *Frames* to 1, *Frame #* to that frame and render again.

**Preview comparison.** *Settings > Preview comparison*: *Slider* (drag a divider between A and B) or *Click to switch*
(click the image, or press Space/Enter while it is focused, to flip between A and B; the label shows which one you see).

**Layout.** Presets, the backend dropdown and *Add to queue* live in the top bar. The slim bar on the left has three
pop-out panels: *Input*, *Filters & model* (pre filters, then the model, then post filters, top to bottom) and *Output*.
A panel opens when you hover its icon and closes when you move away or click elsewhere (it stays open while you type
in it). *Pin* keeps one panel docked open; pinning another replaces it. The preview (16:9) is the main area with the
benchmark under it, and the queue and log are on the right.

1. Choose the input video (paste its path or press *Browse*, which opens your system's normal file dialog; if Python was installed without tkinter it falls back to a built-in browser). Choosing another file replaces the current one; press *Add to queue* once per file to queue several.
2. Add **pre filters** (denoise, crop, deinterlace…), pick the **model** and **backend**, set the **tile size**, add
   **post filters** (temporal fix…), then choose the output size and encoder.
   **Auto crop** centre-crops the frame and only ever removes pixels (it never pads or resizes). Modes: *Source size x
   scale* (default; scale 0 = automatic, the scale the pipeline actually applied), *Original size* (back to the source's
   width and height, e.g. to undo padding), *Size / box* (a wanted width x height from the list or custom), *Height only*,
   *Width only*, *Percent* and *Aspect ratio* (e.g. 4:3 or 16:9, as large as possible). A dimension that is already small
   enough is left alone, and on 4:2:0 video an odd leftover pixel can remain to keep the chroma aligned.
   **Selur's filters** (Temporal degrain = TemporalDegrain2, Dehalo = FineDehalo / DeHalo_alpha, Dering = HQDeringmod /
   mdering, Deblock = Deblock_QED / AutoDeblock) come from
   [Selur/VapoursynthScriptsInHybrid](https://github.com/Selur/VapoursynthScriptsInHybrid). Install **Selur's Hybrid
   scripts** in *Settings > Plugins & filters*: it downloads the scripts from GitHub into `vs-scripts/selur_hybrid`
   and also installs the plugins they use (MVTools, zsmooth, deblock, vszip, vsfeel, fmtconv). The repository states no licence,
   so the scripts are fetched onto your computer rather than bundled here. They work on integer YUV (8-16 bit) and are
   best used as pre filters.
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

## Still images

You can add a picture (PNG, JPEG, WebP, BMP, TIFF, JPEG 2000, JPEG XL, GIF) instead of a video.

* **Reading:** the picture is opened with **BestSource** (`core.bs`, which decodes it through FFmpeg as a one-frame clip), so
  BestSource must be installed (Settings > Install). Nothing else decodes pictures here.
* **Writing:** the result is written as an 8-bit RGB **PNG** with **vsfpng** (`core.fpng`, installed from PyPI by *vsfpng PNG writer*
  in Settings > Install; it needs Python 3.12+, which the portable VapourSynth has). The file is named `<picture>_<model>.png`, next to
  the picture or in the output folder, like a video.
* **Previews** of a picture are written the same way, straight from VapourSynth as lossless RGB PNGs (no video pipe, no ffmpeg), so
  the source and result compare exactly. The *Frames* box is switched off (a picture has one frame) and the timeline shows
  "still image".
* **Colour:** with no post filters the picture goes from the model's RGB straight to RGB24 (no chroma subsampling). Pre/post filters
  are written for video, so they get a YUV 4:4:4 copy; it is converted back to RGB24 at the end. 16-bit pictures are written as 8-bit.
* The codec, container, bit depth and frame-rate settings do not apply to pictures. The output *Resize* setting does.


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
| Derainbow (Bifrost) | `vapoursynth-bifrost` (set up by the UI) | **pre** filter for composite rainbows / dot crawl; 8-16 bit YUV. Run it right after the source (before inverse telecine) with *Interlaced* on, or after IVTC with it off |
| Fix chroma bleeding | nothing (bundled in `vsfuncs/chromableeding.py`) | **pre** filter; integer YUV only; `Tweak` is a built-in stand-in because the original `color`/`adjust` module was not included |
| Chroma shift | nothing | **pre** filter; moves only U/V by a sub-pixel X/Y amount (luma pixels, + = right/down); YUV only, other formats pass through |
| Chroma snap to luma edges | nothing (built-in functions only) | **pre** filter; guided filter that pulls soft/smeared colour onto the luma edges (radius, edge sensitivity, strength); `Preview` U/V shows one colour plane; YUV only |
| Colour: grade | nothing (built-in functions only) | whole-picture correction in float: brightness, contrast, gamma, saturation, hue, temperature, tint, input/output levels; RGB or YUV; usually a **post** filter; **eyedropper**: *Pick neutral grey* sets temperature / tint from a clicked grey or white spot |
| Colour: selective | nothing (built-in functions only) | change one colour only: pick a hue (or custom), limit it by colourfulness and brightness (e.g. greener greens, dark greens untouched), then shift hue / saturation / brightness; Softness, Feather and `Show mask` (white = changed); add several for several colours; **eyedropper**: *Pick colour* (click it in the preview, sets the target hue) and *Pick colour + range* (also limits brightness / colourfulness around the clicked pixel) |
| Denoise (KNLMeansCL) | `vapoursynth-knlmeanscl` (Plugins & filters tab) | OpenCL non-local means; shares the GPU with the model |
| Denoise (BM3D, GPU / Vulkan) | `vapoursynth-bm3dvk2` (set up by the UI; Python 3.12+) | works on AMD / NVIDIA / Intel; needs a Vulkan 1.4 driver with subgroup support; best as a **pre** filter |
| Denoise (BM3D, CPU) | `vapoursynth-bm3d` + `libfftw3f-3.dll` (set up by the UI; Python 3.12+) | CPU only (not GPU accelerated); best as a **pre** filter; V-BM3D via *Temporal radius* |
| Temporal fix (AI model) | `vs-temporalfix` (set up by the UI) | **post** filter; DirectML backend works on AMD (Windows). The `cuda`/`cpu` backends also need PyTorch and `tensorrt` needs `vs_temporalfix[tensorrt]` from the NVIDIA index; the UI does not install those |
| Temporal fix (classic, CPU) | `vs-temporalfix` (set up by the UI) | **post** filter; mainly for 2D animation; pads the picture to a multiple of 128 (option "Pad picture to a multiple of", 0 = off) and crops it back, which avoids "Resize error 1027: image dimensions must be divisible by subsampling factor" |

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
- Output is written to `<name>_<model name>.mkv` (e.g. `Episode 01_4x-AnimeSharp.mkv`; `_filtered` when no model is used) next to the source (or your output folder) via a `.partial` file,
  which is renamed on success and deleted on failure/cancel.
- Audio, subtitles, attachments (fonts) and chapters are copied from the source by default.
- Logs and the generated scripts per job are in `data\jobs\<id>\`.

## Refreshed UI (pro-editor layout)

- **Preview-first stage** with a compare toolbar: *Slider*, *A/B click*, *Side by side* and *Zoom sync* (shared wheel-zoom and drag-pan on both frames, Fit and 1:1 buttons). Shortcuts when no field has focus: `1`-`4` switch compare mode, `Space` flips A/B in A/B click mode, arrow keys step the preview frame.
- **Pipeline strip** along the bottom: `Source → filters → model → filters → model … → Output`. Click a node to edit it in the *Node* tab on the right, drag nodes to reorder, use **+** to insert a filter or another upscale model. Filters before the first model run on the source, filters between models receive the previous model's RGB output, filters after the last model run after the output conversion. Configs are saved as `chain`; older presets (pre / model / post) are converted when loaded. Several models: the file name gets all model names joined with `+`.
- **Bottom dock**: Console (all logs: upscaling, converter, installs), Job log, Benchmark, Script.
- **Queue cards** with a thumbnail, progress ring, ETA and an fps sparkline.
- **Toasts** replace the red banner and alert boxes (job finished/failed, conversion finished, installs, missing components).

Filter parameters can be conditional: a param with a `"show"` rule in `vsgen.py` (`_SHOW`) is only displayed while the option it depends on has a matching value (e.g. Resize within source: *Fit in box* shows the box, custom size and padding options; *Height* shows only the pixel value).

## Queue, estimates and library

- **Pause and reorder**: the queue has a global *Pause queue* button (the running encode keeps going; nothing new starts until you resume, previews still run). A running job can be paused/resumed (the vspipe/ffmpeg processes are suspended, not killed). Waiting jobs have ⤒ ↑ ↓ ⤓ buttons.
- **Speed check** (Benchmark tab): times each stage separately (decode, every model, filters, encode) on a few frames and shows where the time goes. This is the only speed measure: nothing is remembered between runs, so a changed pipeline or model cannot show yesterday's numbers.
- **Estimate** under the pipeline: output size (codec/quality/resolution table) and free space on the output drive; a toast warns before starting if the disk looks too small. Run time comes from the speed check, not from history.
- **Model library** (Models button): search, tags, favourites (shown first in the picker), notes, last-used. Stored in `data\model_meta.json`.
- **Metrics**: the compare view shows PSNR / SSIM / mean difference between the two frames, and a *Diff* mode with a heatmap.
- **Dock**: drag the top edge of the bottom dock to resize it (remembered).

## Settings backup and diagnostics

Settings → *Export* writes settings, presets and the model library to one JSON file; *Import* restores it (foreign files are rejected). *Diagnostics* downloads a zip with versions, plugin/backends status, the console log and recent job logs for bug reports.

## Project layout

- `app.py` Flask server and job worker; `vsgen.py` script generator; `qutil.py` queue ordering; `estimate.py` size estimate; `sysmon.py` the CPU / GPU / VRAM meters; `consolelog.py` unified log.
- `static/index.html` markup only, `static/css/app.css`, `static/js/NNN-*.js` classic scripts loaded in numeric order (they share one global scope).
- `tests/` run `python -m unittest discover -s tests` (no VapourSynth, ffmpeg or GPU needed).

## Frame cache limit

*Frame cache limit (MB)* next to *VS threads* caps VapourSynth's frame cache (`core.max_cache_size`; 0 = VapourSynth's default). 4K float frames are ~100 MB each, so the default cache plus one frame per thread can use many GB. For less RAM: lower the cache limit and the thread count, use FP16, and run temporal filters before the model (on the smaller frames).

## Live preview

While a preview range is running, its newest frames can be watched as they come out of the pipeline. ffmpeg writes a small JPEG (640 px wide) as a second output, and the preview shows itself over the compare box (with *Hide* to dismiss it). Switch it off in *Settings > Output > Live frames while a preview renders* if you want ffmpeg to do nothing extra. It never changes the real output file, and the JPEG is deleted when the job ends. A full render does not write frames: the result is shown as soon as it finishes.

A render or preview started while another preview of the same frames is still queued or running cancels the old one first: the preview always shows what you asked for last, and the GPU is not shared between two runs of the same thing.

## Warm previews and the index cache

**Model stays loaded.** It is on by default (10 minutes). The first preview starts a background worker (a vspipe running `warmd.py`). It builds the part of the
script that does not depend on the frame number (source, filters, model, convert) once and keeps it, so the next preview of
the same pipeline only picks the new frame(s): no re-opening of the source, no model load. Change a filter or the model and
that pipeline is built again; the last few pipelines are kept (source side + a few result sides). The worker leaves by
itself after *Settings > Tools > Keep model loaded* minutes without a preview (0 = off: every preview starts fresh like
before), is unloaded when a render or benchmark starts (they need the GPU memory) or the settings are saved, and can be
unloaded by hand with *Unload now*. It holds GPU/RAM while it is loaded. The worker connects back to the app over a local
port (`vspipe -a port=...`), prints a heartbeat to the job log while it loads, and writes `data/warm/warmd.log` step by step.
If it cannot start (or does not connect within 30 s) the job log says why, that preview runs the normal way, and it is not
tried again until you press *Unload now* or save the settings.

**Index cache.** Source indexes are now written to `data/index/` with one file per source file, size and date (BestSource
`cachemode=4`, L-SMASH `.lwi`, FFMS2 `.ffindex`), instead of wherever the plugin's default put them. An unchanged file is
never indexed twice, previews and renders share the same index, and an edited file is indexed again. Existing indexes in the
old places are not reused (one more indexing pass per file).

## Live frames while a preview renders

A frame-range preview shows its newest frames in the preview box as they come out of the pipeline (a small JPEG that
ffmpeg refreshes every frame). It shows by itself and **Hide** turns it off for that preview; *Settings -> Live frames
while a preview renders* stops ffmpeg from writing the JPEG at all. Renders do not write it: there is nothing to watch
that the finished file and the queue card's progress do not already say.

## Colour restore from a reference

*Colour restore from a reference (old source)* uses an older copy of the same video to bring the colours back. The reference is
opened separately, cropped (optional), scaled to the current size, converted to the clip's colour matrix and lined up frame by
frame (by time if the frame rates differ; *Frame offset* shifts it). **Chroma from reference** replaces the colour planes and keeps
your own picture (damaged / bleeding / washed-out colour; *Soften* hides misalignment). **Match colours to reference** moves the mean
and spread of each frame's colour (optionally brightness) towards the reference (colour casts, fades). A single image also works
as a reference. Use it as a PRE filter. Built-in VapourSynth functions only.

## Film grain (Grain Synth)
"Film grain (Grain Synth, fitted models)" is the VapourKit Grain Synth filter rewritten in numpy (`vsfuncs/vsgrainsynth.py`): no torch, no CUDA, nothing to install. A model is about 500 numbers (a brightness-to-amplitude curve per channel, shaping kernels for grain size, a clumping pyramid), shipped as `models/grain/mega_v1.npz` (stronger, harsher) and `real_v5.npz` (softer).
- Use it as a **post** filter (after the upscale); the models were fitted at 1440x1080 and the grain size is in pixels. Keep the output at 4:4:4 (default YUV444P16) to keep the colour grain.
- Grain is seeded by seed + frame number, so previews, seeking and re-renders give identical grain. The random numbers are not torch's, so the exact pattern differs from VapourKit's, the look does not.
- Cost: roughly 0.5 s per 1080p frame per thread (CPU only).
- Own models: drop a `.npz` or a Grain Synth `.pth` into `models/grain/` (a `.pth` is read without torch), or pick the file in the filter.

## Film grain (cinegrain2: 35mm / 16mm)
"Film grain (cinegrain2: 35mm / 16mm)" is a numpy port (`vsfuncs/vscinegrain.py`) of the mpv shader cinegrain2 by mr-berndt, same model and order: white noise, Gaussian blur for the grain size (scaled by picture height, calibrated for 2160p; red 1.2x, blue 0.8x), independent R/G/B grain, a colour-grain mix, then `rgb *= exp(level * weight(luma) * grain * amp)` with the five-zone equalizer (Black 0, Shadow .13, Mid .30, High .60, White 1, smoothstep between them). Presets 35mm / 35mm heavy / 16mm / 16mm heavy / 8mm (amplitude 1.0, grain size 0.37 / 0.72 / 1.16 / 1.68 / 2.66, equalizer 0 / +0.65 / 0 / -0.65 / -2) plus "35mm high" and "16mm low" carry the official numbers; "Custom" shows all sliders. Use it as a **post** filter. Seeded by frame number, about 0.2 s per 1080p frame, nothing to install. The shader's "soften grain" ring sampling is approximated by a Gaussian.
