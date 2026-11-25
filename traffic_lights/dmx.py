"""DMX output drivers.

  enttec_pro  Enttec DMX USB Pro and compatibles (DMXking ultraDMX, etc.)
  open_dmx    Enttec Open DMX / generic FTDI USB-RS485 cable (no microcontroller)
  uart        Pi's own serial port (GPIO 14) + an RS485 module, e.g. MAX485 - see README
  artnet      Art-Net node over Ethernet / Wi-Fi (UDP 6454)
  simulator   Coloured bars in the terminal - no hardware needed
"""

from __future__ import annotations

import logging
import socket
import sys
import time

log = logging.getLogger(__name__)


class Driver:
    def send(self, universe: bytes) -> None:  # 512 bytes, channel 1 = index 0
        raise NotImplementedError

    def close(self) -> None:
        pass


class EnttecPro(Driver):
    """Enttec "Output Only Send DMX Packet Request" (label 6)."""

    def __init__(self, port: str):
        import serial  # pyserial

        self.ser = serial.Serial(port, baudrate=57600, timeout=1)
        log.info("Enttec DMX USB Pro on %s", port)

    @staticmethod
    def frame(universe: bytes) -> bytes:
        payload = b"\x00" + bytes(universe)  # start code 0 + 512 slots
        n = len(payload)
        return b"\x7e\x06" + bytes([n & 0xFF, n >> 8]) + payload + b"\xe7"

    def send(self, universe):
        self.ser.write(self.frame(universe))

    def close(self):
        self.ser.close()


class OpenDmx(Driver):
    """Bit-level DMX over an FTDI cable: BREAK, MAB, then 513 bytes at 250 kbaud 8N2."""

    def __init__(self, port: str):
        import serial

        self.ser = serial.Serial(
            port, baudrate=250000, bytesize=8, parity="N", stopbits=2, timeout=1
        )
        log.info("Open DMX (FTDI) on %s", port)

    def send(self, universe):
        self.ser.break_condition = True
        time.sleep(0.000176)
        self.ser.break_condition = False
        time.sleep(0.000012)
        self.ser.write(b"\x00" + bytes(universe))
        self.ser.flush()

    def close(self):
        self.ser.close()


class ArtNet(Driver):
    def __init__(self, host: str, universe: int = 0, port: int = 6454):
        self.addr = (host, port)
        self.universe = universe
        self.seq = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if host.endswith(".255"):
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        log.info("Art-Net to %s universe %d", host, universe)

    def packet(self, universe: bytes) -> bytes:
        self.seq = self.seq % 255 + 1
        data = bytes(universe)
        if len(data) % 2:
            data += b"\x00"
        return (
            b"Art-Net\x00"
            + (0x5000).to_bytes(2, "little")  # OpDmx
            + (14).to_bytes(2, "big")  # protocol version
            + bytes([self.seq, 0])  # sequence, physical
            + self.universe.to_bytes(2, "little")  # SubUni + Net
            + len(data).to_bytes(2, "big")
            + data
        )

    def send(self, universe):
        self.sock.sendto(self.packet(universe), self.addr)

    def close(self):
        self.sock.close()


class Simulator(Driver):
    """Draws each fixture as a row of coloured blocks. Needs a truecolour terminal."""

    def __init__(self, fixtures, fps: float = 12):
        self.fixtures = fixtures
        self.min_dt = 1 / fps
        self.last = 0.0
        self.status = ""
        self.lines = 0

    def set_status(self, text: str) -> None:
        self.status = text

    def _pixels(self, fx, universe):
        start = fx.address - 1
        raw = universe[start : start + fx.mode.channels]
        import colorsys

        px = []
        if fx.mode.kind == "hsi":
            for i in range(0, len(raw), 3):
                v, h, s = raw[i] / 255, raw[i + 1] / 255, raw[i + 2] / 255
                px.append(colorsys.hsv_to_rgb(h, s, v))
        elif fx.mode.kind == "cct_rgb":
            for i in range(0, len(raw), 7):
                k = raw[i] / 255
                px.append(tuple(raw[i + j] / 255 * k for j in (4, 5, 6)))
        else:
            k = raw[0] / 255
            off = 1 if fx.mode.kind == "rgb" else 4
            px.append(tuple(raw[off + j] / 255 * k for j in range(3)))
        if fx.reverse:
            px.reverse()
        return px

    def send(self, universe):
        now = time.monotonic()
        if now - self.last < self.min_dt:
            return
        self.last = now
        rows = []
        for fx in self.fixtures:
            cells = []
            for r, g, b in self._pixels(fx, universe):
                R, G, B = (int(min(1, x) ** 0.6 * 255) for x in (r, g, b))  # gamma-ish for screens
                cells.append(f"\x1b[48;2;{R};{G};{B}m   \x1b[0m")
            rows.append(f"{fx.name:>10} " + "".join(cells))
        rows.append(self.status.ljust(70))
        out = ""
        if self.lines:
            out += f"\x1b[{self.lines}F"
        out += "\n".join(rows) + "\n"
        self.lines = len(rows)
        sys.stdout.write(out)
        sys.stdout.flush()


def make_driver(cfg: dict, fixtures) -> Driver:
    kind = cfg.get("driver", "simulator")
    if kind == "enttec_pro":
        return EnttecPro(cfg.get("port", "/dev/ttyUSB0"))
    if kind == "open_dmx":
        return OpenDmx(cfg.get("port", "/dev/ttyUSB0"))
    if kind == "uart":  # same signalling, on the Pi's PL011 UART
        return OpenDmx(cfg.get("port", "/dev/ttyAMA0"))
    if kind == "artnet":
        return ArtNet(cfg["artnet_host"], int(cfg.get("universe", 0)))
    if kind == "simulator":
        return Simulator(fixtures)
    raise ValueError(f"Unknown dmx.driver {kind!r}")
