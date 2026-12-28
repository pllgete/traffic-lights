"""Main loop: Zendesk state -> look -> effects -> DMX, at a fixed frame rate."""

from __future__ import annotations

import argparse
import copy
import json
import logging
import signal
import sys
import time
from pathlib import Path

import yaml

from .colors import mix
from .dmx import Simulator, make_driver
from .effects import make_effect
from .fixtures import build_fixtures
from .states import STATES, Schedule, StateMachine
from .zendesk import ZendeskPoller

log = logging.getLogger("traffic_lights")

DEFAULT_LOOKS = {
    "idle": {"effect": "solid", "color": "green", "level": 0.6},
    "waiting": {"effect": "rain", "color": "yellow", "drops": 1.5, "speed": 14, "trail": 4},
    "queue": {"effect": "rain", "color": "red", "drops": 3, "speed": 20, "trail": 5, "background": 0.2},
    "critical": {"effect": "blink", "color": "red", "period": 0.8, "duty": 0.5},
    "closed": {"effect": "off"},
    "error": {"effect": "blink", "color": "purple", "period": 3, "duty": 0.15},
}


def load_config(path: str | None) -> dict:
    cfg: dict = {}
    if path:
        with open(path) as f:
            cfg = yaml.safe_load(f) or {}
    looks = copy.deepcopy(DEFAULT_LOOKS)
    looks.update(cfg.get("looks") or {})
    cfg["looks"] = looks
    cfg.setdefault("dmx", {})
    cfg.setdefault("fixtures", [{"name": "Tube 1", "address": 1, "mode": "hsi16"}])
    return cfg


class Renderer:
    """Keeps one effect per fixture and crossfades when the look changes."""

    def __init__(self, fixtures, looks: dict, fade_seconds: float = 0.6):
        self.fixtures = fixtures
        self.looks = looks
        self.fade = max(0.01, fade_seconds)
        self.look_name: str | None = None
        self.current = None
        self.previous = None
        self.changed_at = 0.0
        self._seed = 0

    def _effects_for(self, name: str):
        look = self.looks.get(name) or {"effect": "off"}
        self._seed += 1
        return [make_effect(look, fx.mode.pixels, seed=self._seed * 97 + i) for i, fx in enumerate(self.fixtures)]

    def set_look(self, name: str, t: float) -> None:
        if name == self.look_name:
            return
        self.previous = self.current
        self.current = self._effects_for(name)
        self.look_name = name
        self.changed_at = t

    def render(self, t: float, dt: float):
        k = min(1.0, (t - self.changed_at) / self.fade)
        frames = []
        for i in range(len(self.fixtures)):
            new = self.current[i].render(t, dt)
            if self.previous is not None and k < 1.0:
                old = self.previous[i].render(t, dt)
                new = [mix(a, b, k) for a, b in zip(old, new)]
            frames.append(new)
        if k >= 1.0:
            self.previous = None
        return frames


def seconds_without_data(snap, started: float, now: float) -> float:
    """How long the lights have gone without a good Zendesk answer."""
    return now - (snap.fetched_at if snap else started)


def run(args) -> int:
    cfg = load_config(args.config)
    if args.simulate:
        cfg["dmx"]["driver"] = "simulator"
    if cfg["dmx"].get("driver", "simulator") == "simulator" and not args.verbose:
        logging.getLogger().setLevel(logging.WARNING)  # keep the drawing clean
    fixtures = build_fixtures(cfg["fixtures"])
    driver = make_driver(cfg["dmx"], fixtures)
    fps = float(cfg["dmx"].get("fps", 30))
    brightness = float(cfg.get("brightness", 1.0))
    renderer = Renderer(fixtures, cfg["looks"], float(cfg.get("fade_seconds", 0.6)))
    machine = StateMachine(cfg, Schedule(cfg.get("schedule")))

    # Self-heal: if Zendesk data stays missing this long, exit so systemd restarts the
    # service (Restart=always). A restart clears stuck connections; 0 turns this off.
    restart_after = float(cfg.get("thresholds", {}).get("restart_after_seconds", 300))

    poller = None
    if not (args.demo or args.look or args.identify):
        poller = ZendeskPoller(cfg["zendesk"])
        poller.start()

    stop = False

    def _stop(*_):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    for fx in fixtures:
        log.info("%s: address %d-%d, mode %s", fx.name, fx.address, fx.last_channel, fx.mode.name)

    universe = bytearray(512)
    t0 = time.monotonic()
    last = t0
    state = None
    try:
        while not stop:
            now = time.monotonic()
            t, dt = now - t0, now - last
            last = now

            snap = poller.latest if poller else None
            if args.look:
                new_state = args.look
            elif args.demo:
                new_state = STATES[int(t // args.demo_seconds) % len(STATES)]
            elif args.identify:
                new_state = "identify"
            else:
                new_state = machine.evaluate(snap, now)
                gap = seconds_without_data(snap, t0, now)
                if restart_after > 0 and gap > restart_after:
                    log.error(
                        "No good Zendesk data for %.0fs (last error: %s) - exiting so systemd "
                        "restarts the service", gap, poller.last_error or "none recorded")
                    return 1

            if new_state != state:
                log.info(
                    "State -> %s%s",
                    new_state,
                    f" (waiting={snap.calls_waiting}, longest={snap.longest_wait_time}s, "
                    f"agents={snap.agents_online})" if snap else "",
                )
                state = new_state
            if args.identify:
                frames = []
                which = int(t // 2) % len(fixtures)
                for i, fx in enumerate(fixtures):
                    on = (1.0, 1.0, 1.0) if i == which else (0.0, 0.0, 0.0)
                    frames.append([on] * fx.mode.pixels)
                status = f"identify: lighting {fixtures[which].name} (address {fixtures[which].address})"
            else:
                renderer.set_look(state, t)
                frames = renderer.render(t, dt)
                status = f"state: {state}"
                if snap:
                    status += f" | waiting {snap.calls_waiting} | longest {snap.longest_wait_time}s | agents {snap.agents_online}"
                if poller and poller.last_error:
                    status += f" | {poller.last_error[:40]}"

            for fx, px in zip(fixtures, frames):
                fx.write(universe, px, brightness)
            if isinstance(driver, Simulator):
                driver.set_status(status)
            try:
                driver.send(bytes(universe))
            except Exception as e:
                # The open port can't recover once the dongle has dropped. Exit so systemd
                # restarts the service, or reboots the Pi if the dongle stays gone.
                log.error("DMX send failed: %s - exiting so systemd restarts the service", e)
                return 1

            time.sleep(max(0.0, 1 / fps - (time.monotonic() - now)))
    finally:
        if poller:
            poller.stop()
        try:
            driver.send(bytes(512))  # blackout on exit
        except Exception as e:
            log.warning("Could not black out the tubes on exit: %s", e)
        finally:
            driver.close()
    return 0


def check_zendesk(args) -> int:
    cfg = load_config(args.config)
    poller = ZendeskPoller(cfg["zendesk"])
    print(f"Auth: {poller.auth_mode}")
    print(f"GET {poller.url}")
    from .zendesk import AuthError

    try:
        r = poller.get()
    except AuthError as e:
        print(e)
        print("Check zendesk.client_id in config.yaml and ZENDESK_CLIENT_SECRET in "
              "/etc/traffic-lights/zendesk.env. The OAuth client must be 'Confidential'.")
        return 1
    except Exception as e:
        print(f"Could not reach Zendesk: {type(e).__name__}: {e}")
        print("Check the Pi's internet connection, DNS and the subdomain in config.yaml.")
        return 1
    print(f"HTTP {r.status_code}")
    if r.status_code == 401:
        print("Unauthorised: the credentials were rejected - recheck the client id / secret.")
    elif r.status_code == 403:
        print("Forbidden: the OAuth client needs the 'read' scope, its creator needs Talk access, "
              "and Talk must be active on the account.")
    try:
        body = r.json()
        print(json.dumps(body, indent=2))
    except ValueError:
        print(r.text[:500])
        return 1
    if r.ok:
        from .zendesk import QueueSnapshot

        snap = QueueSnapshot.from_api(body, time.monotonic())
        state = StateMachine(cfg, Schedule(cfg.get("schedule"))).evaluate(snap)
        print(f"\nLights would show: {state}")
    return 0 if r.ok else 1


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="traffic-lights", description=__doc__)
    p.add_argument("-c", "--config", default=None, help="YAML config file")
    p.add_argument("--simulate", action="store_true", help="draw tubes in the terminal instead of DMX")
    p.add_argument("--demo", action="store_true", help="cycle through every state (no Zendesk)")
    p.add_argument("--demo-seconds", type=float, default=6)
    p.add_argument("--look", choices=STATES, help="hold one state (no Zendesk)")
    p.add_argument("--identify", action="store_true", help="light each tube in turn to check addresses")
    p.add_argument("--check-zendesk", action="store_true", help="call the Zendesk API once and print it")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    if args.config and not Path(args.config).exists():
        p.error(f"config file not found: {args.config}")
    if args.check_zendesk:
        return check_zendesk(args)
    return run(args)
