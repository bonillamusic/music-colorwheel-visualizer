#!/usr/bin/env python3

"""Render OKLCH stops as a conic-gradient image."""

import math
import numpy as np
from PIL import Image
from functools import lru_cache

# ------------------------------------------------------------
# OKLCH -> OKLab
# ------------------------------------------------------------

def oklch_to_oklab(l, c, h):
    hr = math.radians(h)

    a = c * math.cos(hr)
    b = c * math.sin(hr)

    return l, a, b


# ------------------------------------------------------------
# OKLab -> Linear sRGB
# ------------------------------------------------------------

def oklab_to_linear_srgb(L, a, b):
    l_ = L + 0.3963377774 * a + 0.2158037573 * b
    m_ = L - 0.1055613458 * a - 0.0638541728 * b
    s_ = L - 0.0894841775 * a - 1.2914855480 * b

    l = l_ ** 3
    m = m_ ** 3
    s = s_ ** 3

    r = (
        4.0767416621 * l
        - 3.3077115913 * m
        + 0.2309699292 * s
    )

    g = (
        -1.2684380046 * l
        + 2.6097574011 * m
        -0.3413193965 * s
    )

    b = (
        -0.0041960863 * l
        -0.7034186147 * m
        +1.7076147010 * s
    )

    return r, g, b


# ------------------------------------------------------------
# Linear RGB -> sRGB
# ------------------------------------------------------------

def linear_to_srgb(x):
    if x <= 0:
        return 0.0

    if x < 0.0031308:
        return 12.92 * x

    return 1.055 * (x ** (1 / 2.4)) - 0.055


def oklch_to_rgb(l, c, h):
    L, a, b = oklch_to_oklab(l, c, h)

    r, g, b = oklab_to_linear_srgb(L, a, b)

    r = linear_to_srgb(r)
    g = linear_to_srgb(g)
    b = linear_to_srgb(b)

    r = max(0, min(255, round(r * 255)))
    g = max(0, min(255, round(g * 255)))
    b = max(0, min(255, round(b * 255)))

    return (r, g, b)


# ------------------------------------------------------------
# OKLCH interpolation
# ------------------------------------------------------------

def interpolate_hue(h1, h2, t):
    """
    CSS Color 4 increasing-hue interpolation.
    Always moves clockwise around the hue wheel.
    """

    delta = (h2 - h1) % 360.0

    return (h1 + delta * t) % 360.0


def interpolate_oklch(color1, color2, t):
    l1, c1, h1 = color1
    l2, c2, h2 = color2

    l = l1 + (l2 - l1) * t
    c = c1 + (c2 - c1) * t
    h = interpolate_hue(h1, h2, t)

    return (l, c, h)


@lru_cache(maxsize=16)
def build_angle_indices(
    width: int,
    height: int,
    rotation: float,
    lut_size: int,
):
    """
    Build and cache the angle→LUT-index map.

    This depends only on geometry,
    not on the harmonic content.
    """

    cx = width / 2.0
    cy = height / 2.0

    x = np.arange(width, dtype=np.float32) - cx
    y = np.arange(height, dtype=np.float32) - cy

    xx, yy = np.meshgrid(x, y)

    angles = np.degrees(
        np.arctan2(yy, xx)
    )

    angles = (
        angles + 360.0 - rotation
    ) % 360.0

    lut_scale = lut_size / 360.0

    return np.minimum(
        (angles * lut_scale).astype(np.uint16),
        lut_size - 1
    )

# ------------------------------------------------------------
# Rendering
# ------------------------------------------------------------

def render_conic_gradient(
    width,
    height,
    rotation,
    stops,
):
    LUT_SIZE = 4096

    lut = np.empty(
        (LUT_SIZE, 3),
        dtype=np.uint8,
    )

    stop_idx = 0

    for i in range(LUT_SIZE):

        angle = i * 360.0 / LUT_SIZE

        while (
            stop_idx < len(stops) - 2
            and angle > stops[stop_idx + 1][0]
        ):
            stop_idx += 1

        a1, c1 = stops[stop_idx]
        a2, c2 = stops[stop_idx + 1]

        if a2 == a1:
            lut[i] = oklch_to_rgb(*c2)
            continue

        t = (angle - a1) / (a2 - a1)

        color = interpolate_oklch(
            c1,
            c2,
            t,
        )

        lut[i] = oklch_to_rgb(*color)

    indices = build_angle_indices(
        width,
        height,
        rotation,
        LUT_SIZE,
    )

    image_array = lut[indices]

    return Image.fromarray(
        image_array,
        "RGB",
    )
