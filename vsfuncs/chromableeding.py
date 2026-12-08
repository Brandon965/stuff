"""FixChromaBleedingMod (from old havsfunc), bundled with vs-upscale-webui.

Changes from the supplied script:
  * `from color import Tweak` pointed at a module that was not included, so a small `Tweak` (saturation only, which is
    all this function uses) is defined here instead. It scales around the neutral value and clamps to the bit depth.
  * The mask expression used the 8-bit neutral value 128; it is now derived from the clip's bit depth, so 10/16-bit
    video works the same as 8-bit.
"""
import vapoursynth as vs
from vapoursynth import core

from typing import Sequence


def Tweak(clip: vs.VideoNode, sat: float = 1.0) -> vs.VideoNode:
    """Saturation-only stand-in for adjust.Tweak: chroma planes are scaled around neutral by `sat`. A single-plane
    (GRAY) clip is treated as a chroma plane, which is how FixChromaBleedingMod uses it on the V plane."""
    bits = clip.format.bits_per_sample
    mid, top = 1 << (bits - 1), (1 << bits) - 1
    expr = f"x {mid} - {float(sat)} * {mid} + 0 max {top} min"
    if clip.format.num_planes == 1:
        return core.std.Expr(clip, expr)
    return core.std.Expr(clip, ["", expr, expr])


def FixChromaBleedingMod(input: vs.VideoNode, cx: int = 4, cy: int = 4, thr: float = 4.0, strength: float = 0.8, blur: bool = False) -> vs.VideoNode:
    if not isinstance(input, vs.VideoNode):
        raise vs.Error('FixChromaBleedingMod: input must be a clip')

    if input.format.color_family != vs.YUV or input.format.sample_type != vs.INTEGER:
        raise vs.Error('FixChromaBleedingMod: only YUV format with integer sample type is supported')

    mid = 1 << (input.format.bits_per_sample - 1)

    # Extract V plane and apply initial tweak
    v_plane = plane(input, 2)
    v_tweaked = Tweak(v_plane, sat=thr)

    if blur:
        mask_area = v_tweaked.std.Convolution(matrix=[1, 2, 1, 2, 4, 2, 1, 2, 1])
    else:
        mask_area = v_tweaked

    EXPR = core.llvmexpr.Expr if hasattr(core, 'llvmexpr') else (core.akarin.Expr if hasattr(core, 'akarin') else core.std.Expr)
    # Apply basic mask processing (ensure dynamic level scaling)
    mask = EXPR(mask_area, [f'x {mid} - abs 2 *'])
    mask = mask.std.Inflate()

    # Chroma shifting and strength adjustment
    shifted_chroma = Tweak(input.resize.Spline16(src_left=cx, src_top=cy), sat=strength)

    # Masked merging for U and V planes
    u_result = core.std.MaskedMerge(plane(input, 1), plane(shifted_chroma, 1), mask)
    v_result = core.std.MaskedMerge(plane(input, 2), plane(shifted_chroma, 2), mask)

    return join([plane(input, 0), u_result, v_result])


# Helpers

# from vsutil
def plane(clip: vs.VideoNode, planeno: int, /) -> vs.VideoNode:
    """Extracts the plane with the given index from the input clip (no-op for a one-plane clip and planeno=0)."""
    if clip.format.num_planes == 1 and planeno == 0:
        return clip
    return core.std.ShufflePlanes(clip, planeno, vs.GRAY)


# from vsutil
def join(planes: Sequence[vs.VideoNode], family: vs.ColorFamily = vs.YUV) -> vs.VideoNode:
    """Joins the supplied one-plane clips into a single clip (YUV by default)."""
    return planes[0] if len(planes) == 1 and family == vs.GRAY \
        else core.std.ShufflePlanes(planes, [0, 0, 0], family)
