"""Colour helpers. Internally every pixel is an (r, g, b) tuple of floats 0..1."""

from __future__ import annotations

import colorsys

RGB = tuple[float, float, float]

BLACK: RGB = (0.0, 0.0, 0.0)

NAMED: dict[str, RGB] = {
    "off": BLACK,
    "black": BLACK,
    "white": (1.0, 1.0, 1.0),
    "warmwhite": (1.0, 0.75, 0.45),
    "green": (0.0, 1.0, 0.0),
    "orange": (1.0, 0.40, 0.0),
    "amber": (1.0, 0.55, 0.0),
    "yellow": (1.0, 0.72, 0.0),  # a touch warm: pure yellow looks greenish on LEDs
    "red": (1.0, 0.0, 0.0),
    "blue": (0.0, 0.15, 1.0),
    "cyan": (0.0, 0.8, 1.0),
    "purple": (0.55, 0.0, 1.0),
    "magenta": (1.0, 0.0, 0.6),
}


def parse_color(value) -> RGB:
    """Accept a name ("orange"), hex ("#ff6600") or [r, g, b] list (0-255)."""
    if value is False or value is None:  # YAML `off`
        return BLACK
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return tuple(max(0.0, min(1.0, float(c) / 255.0)) for c in value)  # type: ignore[return-value]
    if isinstance(value, str):
        v = value.strip().lower()
        if v in NAMED:
            return NAMED[v]
        if v.startswith("#") and len(v) == 7:
            return tuple(int(v[i : i + 2], 16) / 255.0 for i in (1, 3, 5))  # type: ignore[return-value]
    raise ValueError(f"Unknown colour: {value!r} (use a name, #rrggbb or [r, g, b])")


def scale(c: RGB, k: float) -> RGB:
    return (c[0] * k, c[1] * k, c[2] * k)


def mix(a: RGB, b: RGB, t: float) -> RGB:
    """Linear blend from a (t=0) to b (t=1)."""
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def add(a: RGB, b: RGB) -> RGB:
    return (min(1.0, a[0] + b[0]), min(1.0, a[1] + b[1]), min(1.0, a[2] + b[2]))


def clamp(c: RGB) -> RGB:
    return tuple(max(0.0, min(1.0, x)) for x in c)  # type: ignore[return-value]


def to_hsv(c: RGB) -> tuple[float, float, float]:
    return colorsys.rgb_to_hsv(*clamp(c))


def to_dmx(x: float) -> int:
    return max(0, min(255, int(round(x * 255))))
