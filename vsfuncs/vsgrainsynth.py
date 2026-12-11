"""Fitted film-grain synthesis for VapourSynth - numpy port, no torch / CUDA needed.

Port of vs_grainsynth (the VapourKit "Grain Synth" filter). A model is only ~500 numbers:
a luma-indexed amplitude curve per YCbCr channel, three small shaping kernels (they set the grain
size / correlation) and a clumping pyramid (makes the grain patchy like real film). The maths is
the same as the original network, so the supplied models (mega_v1, real_v5) look the same; the
random numbers differ, so the exact grain pattern does not.

    import vsgrainsynth
    clip = vsgrainsynth.grain(clip, model="mega_v1", strength=1.0, seed=0, output_format=vs.YUV444P16)

* Noise is seeded per frame (seed + frame number): re-requested frames get the same grain, so previews,
  seeking and re-renders are reproducible, while neighbouring frames stay independent.
* Grain size is in pixels. The supplied models were fitted at 1440x1080; apply after upscaling.
* Output 4:4:4 if you can: the model makes real chroma grain, 4:2:0 throws most of it away.
* Models are read from <ui folder>/models/grain/*.npz or *.pth (a .pth is read without torch).
"""
from __future__ import annotations

import collections
import pickle
import zipfile
from pathlib import Path

import numpy as np

_KR, _KG, _KB = 0.2126, 0.7152, 0.0722          # BT.709, as the model was fitted
_CACHE: dict = {}


def models_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "models" / "grain"


def available_models() -> list[str]:
    d = models_dir()
    if not d.is_dir():
        return []
    return sorted({p.stem for p in list(d.glob("*.npz")) + list(d.glob("*.pth"))})


# ------------------------------------------------------------------ reading weights (no torch)
class _Unpickler(pickle.Unpickler):
    def find_class(self, module, name):
        if name == "_rebuild_tensor_v2":
            return lambda storage, offset, size, stride, *a: ("T", storage, offset, tuple(size))
        if name == "OrderedDict":
            return collections.OrderedDict
        if module.startswith("torch") or module.startswith("argparse"):
            return lambda *a, **k: (name, a, k)
        return super().find_class(module, name)

    def persistent_load(self, pid):
        return ("S", pid[1], pid[2])             # storage type, key


def _read_pth(path: Path) -> dict:
    z = zipfile.ZipFile(path)
    pk = next(n for n in z.namelist() if n.endswith("data.pkl"))
    pre = pk[:-len("data.pkl")]
    obj = _Unpickler(z.open(pk)).load()
    sd = obj["state_dict"] if "state_dict" in obj else obj
    out = {}
    for k, t in sd.items():
        _, st, off, size = t
        tname = st[1] if isinstance(st[1], str) else getattr(st[1], "__name__", "")
        dt = np.float64 if "Double" in str(tname) else np.float32
        raw = np.frombuffer(z.read(pre + "data/" + st[2]), dtype=dt)
        n = int(np.prod(size)) if size else 1
        out[k] = raw[off:off + n].reshape(size).astype(np.float32)
    return out


def _find(model: str) -> Path:
    p = Path(model)
    if p.is_file():
        return p
    for ext in (".npz", ".pth"):
        c = models_dir() / (model + ext)
        if c.is_file():
            return c
    have = available_models()
    raise FileNotFoundError(f"vsgrainsynth: model {model!r} not found in {models_dir()}. "
                            f"Available: {', '.join(have) if have else '(none)'}")


def load_model(model: str) -> dict:
    p = _find(model)
    key = str(p)
    if key in _CACHE:
        return _CACHE[key]
    if p.suffix.lower() == ".npz":
        with np.load(p) as z:
            sd = {k.replace("__", "."): z[k] for k in z.files}
    else:
        sd = _read_pth(p)
    m = {
        "lut": _softplus(sd["sigma_lut.raw"].astype(np.float32)),          # (3, K)
        "k_luma": _unit(sd["k_luma.weight"].astype(np.float32))[0, 0],       # (kh, kw)
        "k_chroma": _unit(sd["k_chroma.weight"].astype(np.float32))[:, 0],   # (2, kh, kw)
        "mix": _rows(sd["chroma_mix"].astype(np.float32)),
        "clump": ("clump_amount" in sd) and ("clump_blur.weights" in sd),
    }
    if m["clump"]:
        m["a"] = sd["clump_amount"].astype(np.float32).reshape(3, 1, 1)
        m["w"] = sd["clump_blur.weights"].astype(np.float32).reshape(-1)
    _CACHE[key] = m
    return m


def _softplus(x):
    return np.where(x > 20, x, np.log1p(np.exp(np.minimum(x, 20)))).astype(np.float32)


def _unit(k):
    n = np.sqrt((k.reshape(k.shape[0], -1) ** 2).sum(1)).clip(1e-8).reshape(-1, 1, 1, 1)
    return k / n


def _rows(m):
    return m / np.sqrt((m ** 2).sum(1, keepdims=True)).clip(1e-8)


# ------------------------------------------------------------------ the maths
def _xcorr(img: np.ndarray, k: np.ndarray) -> np.ndarray:
    """Same-size cross-correlation with mirrored borders (torch: reflect pad + conv2d)."""
    try:
        import cv2
        return cv2.filter2D(img, -1, k, borderType=cv2.BORDER_REFLECT_101)
    except Exception:
        pass
    ph, pw = k.shape[0] // 2, k.shape[1] // 2
    p = np.pad(img, ((ph, ph), (pw, pw)), mode="reflect")
    H, W = img.shape
    sh = (H + 2 * ph, W + 2 * pw)
    F = np.fft.rfft2(p)
    kk = np.zeros(sh, np.float32)
    kk[:k.shape[0], :k.shape[1]] = k
    G = np.fft.rfft2(kk)
    full = np.fft.irfft2(F * np.conj(G), s=sh)
    return full[:H, :W].astype(np.float32)


def _pool_ceil(u: np.ndarray, s: int) -> np.ndarray:
    """avg_pool2d(kernel=s, stride=s, ceil_mode=True): edge windows average only the pixels that exist."""
    H, W = u.shape
    ph, pw = -H % s, -W % s
    a = np.pad(u, ((0, ph), (0, pw)))
    c = np.pad(np.ones_like(u), ((0, ph), (0, pw)))
    hh, ww = (H + ph) // s, (W + pw) // s
    sa = a.reshape(hh, s, ww, s).sum((1, 3))
    sc = c.reshape(hh, s, ww, s).sum((1, 3))
    return sa / sc


def _resize_bilinear(a: np.ndarray, h: int, w: int) -> np.ndarray:
    """F.interpolate(mode='bilinear', align_corners=False)."""
    def axis(n_in, n_out):
        src = ((np.arange(n_out, dtype=np.float32) + 0.5) * (n_in / n_out) - 0.5).clip(0)
        i0 = np.minimum(np.floor(src).astype(np.int64), n_in - 1)
        i1 = np.minimum(i0 + 1, n_in - 1)
        return i0, i1, (src - i0).astype(np.float32)
    y0, y1, fy = axis(a.shape[0], h)
    x0, x1, fx = axis(a.shape[1], w)
    top = a[y0][:, x0] * (1 - fx) + a[y0][:, x1] * fx
    bot = a[y1][:, x0] * (1 - fx) + a[y1][:, x1] * fx
    return (top * (1 - fy)[:, None] + bot * fy[:, None]).astype(np.float32)


def _clump_field(u: np.ndarray, weights: np.ndarray) -> np.ndarray:
    h, w = u.shape
    out = np.zeros_like(u)
    for k, wk in enumerate(weights):
        if k == 0:
            lv = u
        else:
            s = 2 ** k
            lv = _resize_bilinear(_pool_ceil(u, s), h, w) * s
        out += wk * lv
    return out / max(float(out.std()), 1e-6)


def grain_planes(rgb: np.ndarray, m: dict, strength: float, rng: np.random.Generator) -> np.ndarray:
    """rgb: (3, H, W) float32 in 0..1 -> grained (3, H, W), clamped."""
    _, h, w = rgb.shape
    z = rng.standard_normal((4, h, w), dtype=np.float32)
    luma = (_KR * rgb[0] + _KG * rgb[1] + _KB * rgb[2]).clip(0, 1)
    knots = np.linspace(0, 1, m["lut"].shape[1], dtype=np.float32)
    sigma = np.stack([np.interp(luma, knots, m["lut"][c]) for c in range(3)]).astype(np.float32)
    nl = _xcorr(z[0], m["k_luma"])
    nc = np.stack([_xcorr(z[1], m["k_chroma"][0]), _xcorr(z[2], m["k_chroma"][1])])
    nc = np.einsum("ij,jhw->ihw", m["mix"], nc).astype(np.float32)
    n = np.concatenate([nl[None], nc])
    if m["clump"]:
        g = _clump_field(z[3], m["w"])
        a = m["a"]
        n = n * np.exp(a * g[None] - a * a)
    gy, gcb, gcr = sigma * n
    d = np.stack([gy + gcr, gy - (_KR * gcr + _KB * gcb) / _KG, gy + gcb])
    return (rgb + strength * d).clip(0.0, 1.0).astype(np.float32)


# ------------------------------------------------------------------ VapourSynth glue
def grain(clip, model="mega_v1", strength=1.0, seed=0, matrix_s="709", output_format=None):
    import vapoursynth as vs
    core = vs.core
    if clip.format is None or clip.width == 0:
        raise ValueError("vsgrainsynth: clip must have a constant format and size")
    m = load_model(model)
    src_id = clip.format.id
    out_id = src_id if output_format is None else output_format
    if clip.format.color_family == vs.RGB:
        rgb = core.resize.Bilinear(clip, format=vs.RGBS)
    else:
        rgb = core.resize.Bilinear(clip, format=vs.RGBS, matrix_in_s=matrix_s)
    seed = int(seed)

    def _apply(n, f):
        fout = f.copy()
        x = np.stack([np.asarray(f[p], dtype=np.float32) for p in range(3)])
        rng = np.random.default_rng((seed + n) & 0x7FFFFFFF)
        y = grain_planes(x, m, float(strength), rng)
        for p in range(3):
            np.copyto(np.asarray(fout[p]), y[p])
        return fout

    out = core.std.ModifyFrame(clip=rgb, clips=[rgb], selector=_apply)
    if out_id == vs.RGBS:
        return out
    fmt = core.get_video_format(out_id)
    if fmt.color_family == vs.RGB:
        return core.resize.Bilinear(out, format=out_id)
    return core.resize.Bilinear(out, format=out_id, matrix_s=matrix_s, dither_type="error_diffusion")
