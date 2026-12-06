#!/usr/bin/env python3

"""
Render a CSS conic-gradient(in oklch ...) to a PNG.

Example:

python conic_gradient.py \
  --css "conic-gradient(in oklch from 0deg,
        oklch(0.73 0.16 0) 0%,
        oklch(0.72 0.16 30) 14%,
        oklch(0.72 0.16 60) 29%,
        oklch(0.71 0.16 90) 43%,
        oklch(0.70 0.16 120) 57%,
        oklch(0.69 0.16 150) 71%,
        oklch(0.73 0.16 330) 86%,
        oklch(0.73 0.16 0) 100%)" \
  --width 1024 \
  --height 1024 \
  --output gradient.png
"""

import argparse
import math
import re
import numpy as np
from PIL import Image
from functools import lru_cache


# ------------------------------------------------------------
# CSS parsing
# ------------------------------------------------------------

HEADER_RE = re.compile(
    r"^conic-gradient\s*\(\s*in\s+oklch\s+from\s+([-+]?\d*\.?\d+)deg\s*,",
    re.IGNORECASE | re.DOTALL,
)

STOP_RE = re.compile(
    r"""
    oklch
    \s*\(
        \s*([-+]?\d*\.?\d+)
        \s+([-+]?\d*\.?\d+)
        \s+([-+]?\d*\.?\d+)
        (?:deg)?
    \s*\)
    \s+
    ([-+]?\d*\.?\d+)%
    """,
    re.IGNORECASE | re.VERBOSE,
)


def parse_conic_gradient(css):
    css = " ".join(css.strip().split())

    m = HEADER_RE.match(css)

    if not m:
        raise ValueError(
            "Expected: conic-gradient(in oklch from <angle>deg, ...)"
        )

    rotation = float(m.group(1))

    stops = []

    for match in STOP_RE.finditer(css):
        l = float(match.group(1))
        c = float(match.group(2))
        h = float(match.group(3))
        percent = float(match.group(4))

        angle = percent * 3.6

        stops.append((angle, (l, c, h)))

    if len(stops) < 2:
        raise ValueError("At least two color stops are required")

    stops.sort(key=lambda s: s[0])

    first_angle, first_color = stops[0]
    stops.append((first_angle + 360.0, first_color))

    return rotation, stops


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

# ------------------------------------------------------------
# Main
# ------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Render CSS conic-gradient(in oklch ...) to PNG."
    )

    parser.add_argument(
        "--css",
        required=True,
        help="Full CSS conic-gradient expression",
    )

    parser.add_argument(
        "--width",
        type=int,
        default=1024,
        help="Output width",
    )

    parser.add_argument(
        "--height",
        type=int,
        default=1024,
        help="Output height",
    )

    parser.add_argument(
        "--output",
        required=True,
        help="Output PNG filename",
    )

    args = parser.parse_args()

    if args.width <= 0 or args.height <= 0:
        raise ValueError("Width and height must be positive")

    rotation, stops = parse_conic_gradient(args.css)
    print("rotation:", rotation)

    for angle, color in stops:
        print(angle, color)

    image = render_conic_gradient(
        args.width,
        args.height,
        rotation,
        stops,
    )

    image.save(args.output)

    print(f"Saved {args.output}")

if __name__ == "__main__":
    main()