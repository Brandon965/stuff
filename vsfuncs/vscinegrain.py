"""cinegrain2 film grain for VapourSynth (numpy port of the mpv shader by mr-berndt).

https://github.com/mr-berndt/cinegrain2 - same model, same order of operations as the shader:
  1. white noise (sum of four uniform draws, the shader's Irwin-Hall N=4)
  2. a separable 7-tap Gaussian that sets the grain size; sigma scales with the picture height
     (calibrated for 2160p) and is 1.20x for red, 1.00x for green, 0.80x for blue
  3. the three channels are read at large shifts, so they are independent grain
  4. CHROMA mixes between grey (luma) grain and full colour grain
  5. applied multiplicatively, as film density works: rgb *= exp(LEVEL * weight(luma) * grain * amp)
     where weight(luma) is the five-zone equalizer (Black 0, Shadow .13, Mid .30, High .60, White 1)
     blended with smoothstep.
Grain is seeded with seed + frame number: previews, seeking and re-renders give identical grain.
Needs numpy only (OpenCV is used for the blur when it is installed, it is not required).

    import vscinegrain
    clip = vscinegrain.grain(clip, preset="16mm-low", seed=0)
"""
from __future__ import annotations

import numpy as np

PRESETS = {
    # official cinegrain2 presets: level, gains (black, shadow, mid, high, white), grain size, chroma
    "35mm-high": dict(level=0.075, gains=(-0.90, -0.59, -0.04, 0.0, -0.95), size=0.75, chroma=0.05),
    "35mm-standard": dict(level=0.114, gains=(-0.81, -0.26, 0.00, -0.76, -1), size=0.4, chroma=0.05),
    "16mm-low": dict(level=0.106, gains=(0.0, -0.01, -0.12, -0.82, -1.0), size=1.5, chroma=0.05),
    "16mm-standard": dict(level=0.102, gains=(-0.78, -0.34, 0.00, -0.58, -1.0), size=1.25, chroma=0.05),
}
# film-stock levels: same equalizer for all, only the grain size changes (chroma is not part of the table: shader default)
for _n, _sz in (("35mm", 0.37), ("35mm-heavy", 0.72), ("16mm", 1.16), ("16mm-heavy", 1.68), ("8mm", 2.66)):
    PRESETS[_n] = dict(level=1.0, gains=(0.0, 0.65, 0.0, -0.65, -2.0), size=_sz, chroma=0.05)

_ZONES = (0.0, 0.13, 0.30, 0.60, 1.0)
_AMP = np.array([1.15, 1.00, 0.88], np.float32).reshape(3, 1, 1)
_GRAIN_SCALE = 0.702
_KR, _KG, _KB = 0.2126, 0.7152, 0.0722
_REF_HEIGHT = 2160.0
_MAX_R = 3


def weight_lut(gains, n=2048) -> np.ndarray:
    """luma_weight() of the shader sampled on n points: max(0, 1 + smoothstep-blended zone gain)."""
    l = np.linspace(0.0, 1.0, n)
    g = np.zeros_like(l)
    for i in range(4):
        lo, hi = _ZONES[i], _ZONES[i + 1]
        sel = (l >= lo) & (l <= hi) if i == 3 else (l >= lo) & (l < hi)
        t = (l[sel] - lo) / (hi - lo)
        t = t * t * (3 - 2 * t)
        g[sel] = gains[i] + (gains[i + 1] - gains[i]) * t
    return np.maximum(0.0, 1.0 + g).astype(np.float32)


def _taps(sigma: float, k: float):
    s = max(sigma * k, 0.001)
    w = np.exp(-(np.arange(-_MAX_R, _MAX_R + 1, dtype=np.float64) ** 2) / (2 * s * s))
    return w.astype(np.float32), float(w.sum()), float((w * w).sum())


def grain_field(h: int, w: int, size: float, rng: np.random.Generator) -> np.ndarray:
    """(3, h, w) grain, zero mean, one noise field blurred with three sigmas then decorrelated by shifts."""
    p = _MAX_R
    noise = rng.random((4, h + 2 * p, w + 2 * p), dtype=np.float32).sum(0) - 2.0      # Irwin-Hall N=4
    sigma = max(size * h / _REF_HEIGHT, 0.001)
    if sigma * 1.2 < 0.5:                                                              # shader's early exit: no blur
        base = noise[p:p + h, p:p + w]
        f = np.stack([base, base, base])
    else:
        f = np.empty((3, h, w), np.float32)
        for c, k in enumerate((1.20, 1.00, 0.80)):
            wt, wsum, wsq = _taps(sigma, k)
            # horizontal pass over rows -p..h+p (valid columns), no energy compensation (as in the shader)
            hp = sum(wt[i] * noise[:, i:i + w] for i in range(2 * p + 1)) / wsum        # (h+2p, w)
            # vertical pass with edge clamping and the variance compensation wsum^2/wsq
            vp = sum(wt[i] * hp[i:i + h] for i in range(2 * p + 1))
            f[c] = vp * (wsum / wsq)
    # independent channels: read R and B at large wrapped shifts (shader: (137,-73) and (-82,235))
    f[0] = np.roll(f[0], (73, -137), axis=(0, 1))
    f[2] = np.roll(f[2], (-235, 82), axis=(0, 1))
    return f


def _soft(f: np.ndarray, radius: float) -> np.ndarray:
    """SOFTBLUR: the shader averages 8 taps on a ring of this radius and blends by radius/10; a Gaussian is used here."""
    s = max(radius * 0.5, 0.01)
    t = min(radius / 10.0, 1.0)
    try:
        import cv2
        g = np.stack([cv2.GaussianBlur(c, (0, 0), s, borderType=cv2.BORDER_WRAP if hasattr(cv2, "BORDER_WRAP") else cv2.BORDER_REFLECT_101) for c in f])
    except Exception:
        from scipy.ndimage import gaussian_filter
        g = np.stack([gaussian_filter(c, s, mode="wrap") for c in f])
    return f + t * (g - f)


def apply(rgb: np.ndarray, rng: np.random.Generator, level: float, lut: np.ndarray, size: float,
          chroma: float, softblur: float = 0.0) -> np.ndarray:
    """rgb (3,H,W) float32 0..1 -> grained (3,H,W) float32 0..1."""
    _, h, w = rgb.shape
    g = grain_field(h, w, size, rng)
    if softblur > 0.01:
        g = _soft(g, softblur)
    gy = _KR * g[0] + _KG * g[1] + _KB * g[2]
    g = gy[None] + chroma * (g - gy[None])
    g = g * _GRAIN_SCALE
    luma = (_KR * rgb[0] + _KG * rgb[1] + _KB * rgb[2]).clip(0, 1)
    wt = np.interp(luma, np.linspace(0, 1, len(lut), dtype=np.float32), lut).astype(np.float32)
    out = rgb * np.exp(level * wt[None] * g * _AMP)
    return np.clip(out, 0.0, 1.0).astype(np.float32)


def resolve(preset: str, level, gains, size, chroma):
    p = PRESETS.get(str(preset).lower().replace(" ", "-"))
    if p:
        return p["level"], p["gains"], p["size"], p["chroma"]
    return float(level), tuple(float(g) for g in gains), float(size), float(chroma)


def grain(clip, preset="16mm-low", level=0.106, gains=(0.0, -0.01, -0.12, -0.82, -1.0), size=1.5, chroma=0.05,
          softblur=0.0, seed=0, matrix_s="709", output_format=None):
    """preset: '35mm-high', '16mm-low' or 'custom' (then level/gains/size/chroma are used)."""
    import vapoursynth as vs
    core = vs.core
    if clip.format is None or clip.width == 0:
        raise ValueError("vscinegrain: clip must have a constant format and size")
    lv, gn, sz, ch = resolve(preset, level, gains, size, chroma)
    lut = weight_lut(gn)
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
        y = apply(x, np.random.default_rng((seed + n) & 0x7FFFFFFF), lv, lut, sz, ch, float(softblur))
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
