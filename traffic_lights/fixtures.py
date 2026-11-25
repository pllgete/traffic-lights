"""DMX channel layouts for the amaran PT series (PT1c / PT2c / PT4c).

Source: amaran PT DMX Profile Specification V1.0. Select the matching profile
on each tube under MENU > DMX Settings.

  mode name   amaran profile                         pixels  channels
  ---------   ------------------------------------   ------  --------
  hsi16       Mode 14  HSI, 16 light engines          16      48   (PT4c only)  <- recommended
  hsi8        Mode 13  HSI, 8 light engines            8      24   (PT2c, PT4c)
  hsi4        Mode 12  HSI, 4 light engines            4      12
  rgb16       Mode 10  CCT&RGB, 16 light engines      16     112   (PT4c only)
  rgb8        Mode  9  CCT&RGB, 8 light engines        8      56
  rgb         Mode  4  RGB, whole tube one colour      1       7
  cct_rgb     Mode  1  CCT&RGB, whole tube (default)   1      10
"""

from __future__ import annotations

from dataclasses import dataclass

from .colors import RGB, to_dmx, to_hsv

GM_NEUTRAL = 132  # G/M channel: 120-145 = neutral


def _hsi_pixel(c: RGB, brightness: float) -> list[int]:
    h, s, v = to_hsv(c)
    return [to_dmx(v * brightness), to_dmx(h), to_dmx(s)]


def _rgb_split(c: RGB, brightness: float) -> tuple[int, int, int, int]:
    """Put brightness on the intensity channel and keep RGB at full resolution."""
    peak = max(c)
    if peak <= 0:
        return 0, 0, 0, 0
    return (
        to_dmx(peak * brightness),
        to_dmx(c[0] / peak),
        to_dmx(c[1] / peak),
        to_dmx(c[2] / peak),
    )


def _cct_rgb_pixel(c: RGB, brightness: float) -> list[int]:
    # Intensity, CCT, G/M, CCT<->RGB crossfade (255 = pure RGB), R, G, B
    i, r, g, b = _rgb_split(c, brightness)
    return [i, 0, GM_NEUTRAL, 255, r, g, b]


@dataclass(frozen=True)
class Mode:
    name: str
    pixels: int
    channels: int
    kind: str  # "hsi" | "cct_rgb" | "rgb" | "cct_rgb_single"

    def encode(self, pixels: list[RGB], brightness: float) -> list[int]:
        assert len(pixels) == self.pixels, (len(pixels), self.pixels)
        out: list[int] = []
        if self.kind == "hsi":
            for p in pixels:
                out += _hsi_pixel(p, brightness)
        elif self.kind == "cct_rgb":
            for p in pixels:
                out += _cct_rgb_pixel(p, brightness)
        elif self.kind == "rgb":  # Mode 4: Int, R, G, B, res, res, strobe
            i, r, g, b = _rgb_split(pixels[0], brightness)
            out = [i, r, g, b, 0, 0, 0]
        elif self.kind == "cct_rgb_single":  # Mode 1: + res, res, strobe
            out = _cct_rgb_pixel(pixels[0], brightness) + [0, 0, 0]
        assert len(out) == self.channels
        return out


MODES: dict[str, Mode] = {
    "hsi16": Mode("hsi16", 16, 48, "hsi"),
    "hsi8": Mode("hsi8", 8, 24, "hsi"),
    "hsi4": Mode("hsi4", 4, 12, "hsi"),
    "rgb16": Mode("rgb16", 16, 112, "cct_rgb"),
    "rgb8": Mode("rgb8", 8, 56, "cct_rgb"),
    "rgb4": Mode("rgb4", 4, 28, "cct_rgb"),
    "rgb": Mode("rgb", 1, 7, "rgb"),
    "cct_rgb": Mode("cct_rgb", 1, 10, "cct_rgb_single"),
}


@dataclass
class Fixture:
    name: str
    address: int  # 1-based DMX start address, as set on the tube
    mode: Mode
    reverse: bool = False  # flip if drops run the wrong way

    def write(self, universe: bytearray, pixels: list[RGB], brightness: float) -> None:
        if self.reverse:
            pixels = list(reversed(pixels))
        data = self.mode.encode(pixels, brightness)
        start = self.address - 1
        universe[start : start + len(data)] = bytes(data)

    @property
    def last_channel(self) -> int:
        return self.address + self.mode.channels - 1


def build_fixtures(cfg_list: list[dict]) -> list[Fixture]:
    fixtures: list[Fixture] = []
    for i, f in enumerate(cfg_list):
        mode_name = f.get("mode", "hsi16")
        if mode_name not in MODES:
            raise ValueError(f"Fixture {i + 1}: unknown mode {mode_name!r}; choose from {sorted(MODES)}")
        fx = Fixture(
            name=f.get("name", f"Tube {i + 1}"),
            address=int(f["address"]),
            mode=MODES[mode_name],
            reverse=bool(f.get("reverse", False)),
        )
        if not 1 <= fx.address or fx.last_channel > 512:
            raise ValueError(f"{fx.name}: channels {fx.address}-{fx.last_channel} don't fit in 1-512")
        fixtures.append(fx)
    # Overlap check
    spans = sorted((f.address, f.last_channel, f.name) for f in fixtures)
    for (a1, e1, n1), (a2, _e2, n2) in zip(spans, spans[1:]):
        if a2 <= e1:
            raise ValueError(f"{n1} (ch {a1}-{e1}) overlaps {n2} (starts at {a2})")
    return fixtures
