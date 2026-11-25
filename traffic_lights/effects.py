"""Pixel effects. Each effect instance drives one fixture (n pixels).

render(t, dt) returns a list of n (r, g, b) tuples, pixel 0 = the "top" of
the tube (where raindrops start). Effects are deliberately simple and
stateless except for rain, which tracks its falling drops.
"""

from __future__ import annotations

import math
import random

from .colors import BLACK, RGB, add, parse_color, scale


class Effect:
    def __init__(self, n_pixels: int, params: dict, seed: int = 0):
        self.n = n_pixels
        self.params = params
        self.color: RGB = parse_color(params.get("color", "white"))

    def render(self, t: float, dt: float) -> list[RGB]:  # pragma: no cover - interface
        raise NotImplementedError


class Off(Effect):
    def render(self, t, dt):
        return [BLACK] * self.n


class Solid(Effect):
    def render(self, t, dt):
        level = float(self.params.get("level", 1.0))
        return [scale(self.color, level)] * self.n


class Pulse(Effect):
    """Smooth breathing between `min` and 1.0 every `period` seconds."""

    def render(self, t, dt):
        period = float(self.params.get("period", 2.0))
        lo = float(self.params.get("min", 0.15))
        phase = (math.sin(2 * math.pi * t / period) + 1) / 2
        return [scale(self.color, lo + (1 - lo) * phase)] * self.n


class Blink(Effect):
    """Hard on/off. `period` seconds per cycle, `duty` = fraction of time on."""

    def render(self, t, dt):
        period = float(self.params.get("period", 1.0))
        duty = float(self.params.get("duty", 0.5))
        on = (t % period) / period < duty
        return [self.color if on else BLACK] * self.n


class Rain(Effect):
    """Raindrops falling along the tube over a dim background of the same colour.

    params:
      color       drop colour
      background  background level 0..1 (default 0.12)
      drops       new drops per second per tube (default 1.5)
      speed       pixels per second a drop falls (default 14)
      trail       length of the fading tail in pixels (default 4)
    """

    def __init__(self, n_pixels, params, seed=0):
        super().__init__(n_pixels, params, seed)
        self.rng = random.Random(seed)
        self.drops: list[float] = []  # head positions, in pixels
        self.background = float(params.get("background", 0.12))
        self.rate = float(params.get("drops", 1.5))
        self.speed = float(params.get("speed", 14.0))
        self.trail = max(1.0, float(params.get("trail", 4.0)))
        # Desynchronise tubes so they don't all drop at once.
        self.drops.append(self.rng.uniform(-self.n, 0))

    def render(self, t, dt):
        # Spawn drops as a Poisson process.
        if self.rng.random() < self.rate * dt:
            self.drops.append(-self.rng.uniform(0, 1.5))
        self.drops = [d + self.speed * dt for d in self.drops if d - self.trail < self.n]

        levels = [self.background] * self.n
        for head in self.drops:
            for i in range(self.n):
                dist = head - i  # 0 at head, positive behind it
                if -1 < dist <= self.trail:
                    if dist < 0:  # leading edge, anti-aliased
                        lvl = 1 + dist
                    else:
                        lvl = (1 - dist / self.trail) ** 1.6
                    levels[i] = max(levels[i], lvl)
        return [scale(self.color, lvl) for lvl in levels]


class Chase(Effect):
    """A block of light running along the tube; `speed` in pixels/sec."""

    def render(self, t, dt):
        speed = float(self.params.get("speed", 10.0))
        width = float(self.params.get("width", 4.0))
        bg = float(self.params.get("background", 0.05))
        head = (t * speed) % (self.n + width)
        out = []
        for i in range(self.n):
            d = head - i
            lvl = 1 - d / width if 0 <= d < width else 0.0
            out.append(add(scale(self.color, bg), scale(self.color, lvl)))
        return out


EFFECTS: dict[str, type[Effect]] = {
    "off": Off,
    "solid": Solid,
    "pulse": Pulse,
    "blink": Blink,
    "rain": Rain,
    "chase": Chase,
}


def make_effect(look: dict, n_pixels: int, seed: int = 0) -> Effect:
    name = look.get("effect", "solid")
    if name is False or name is None:  # YAML reads a bare `off` as false
        name = "off"
    if name not in EFFECTS:
        raise ValueError(f"Unknown effect {name!r}; choose from {sorted(EFFECTS)}")
    return EFFECTS[name](n_pixels, look, seed)
