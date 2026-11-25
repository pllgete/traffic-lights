"""Turns a Zendesk queue snapshot into one named light state.

Rules (same as the NL traffic-light system):
  idle      Steady green      Everything under control
  waiting   Yellow raindrops  Someone is waiting (attention needed soon)
  queue     Red raindrops     2+ callers waiting, or longest wait > 30 s (jump in if you can)
  critical  Flashing red      Longest wait > 90 s, or no agents available (should never happen)
Extra Manila states:
  closed    Off               Outside opening hours and nobody waiting
  error     Purple blink      No fresh data from Zendesk - the lights can't be trusted
"""

from __future__ import annotations

import time
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

from .zendesk import QueueSnapshot

# Every state the controller can show, highest priority first.
STATES = ["error", "critical", "queue", "waiting", "closed", "idle"]


def _parse_hhmm(s: str) -> dtime:
    h, m = s.split(":")
    return dtime(int(h), int(m))


class Schedule:
    """Opening hours. Wraps past midnight if close < open (e.g. 17:00 -> 14:00)."""

    def __init__(self, cfg: dict | None):
        cfg = cfg or {}
        self.enabled = bool(cfg.get("enabled", False))
        self.tz = ZoneInfo(cfg.get("timezone", "Asia/Manila"))
        self.open = _parse_hhmm(cfg.get("open", "00:00"))
        self.close = _parse_hhmm(cfg.get("close", "00:00"))
        self.days = set(cfg.get("days", [0, 1, 2, 3, 4, 5, 6]))  # 0 = Monday

    def is_open(self, now: datetime | None = None) -> bool:
        if not self.enabled:
            return True
        now = (now or datetime.now(self.tz)).astimezone(self.tz)
        t = now.time()
        if self.open == self.close:
            in_window = True
        elif self.open < self.close:
            in_window = self.open <= t < self.close
        else:  # overnight
            in_window = t >= self.open or t < self.close
        # The day the shift *started* decides the weekday for overnight shifts.
        day = now.weekday()
        if self.open > self.close and t < self.close:
            day = (day - 1) % 7
        return in_window and day in self.days


class StateMachine:
    def __init__(self, cfg: dict, schedule: Schedule):
        th = cfg.get("thresholds", {})
        self.queue_calls = int(th.get("queue_calls", 2))
        self.queue_wait = float(th.get("queue_wait_seconds", 30))
        self.critical_wait = float(th.get("critical_wait_seconds", 90))
        self.critical_no_agents = bool(th.get("critical_when_no_agents", True))
        self.stale_after = float(th.get("stale_after_seconds", 30))
        self.include_callbacks = bool(cfg.get("zendesk", {}).get("include_callbacks", False))
        self.schedule = schedule

    def evaluate(self, snap: QueueSnapshot | None, now_mono: float | None = None,
                 now: datetime | None = None) -> str:
        now_mono = time.monotonic() if now_mono is None else now_mono
        if snap is None or now_mono - snap.fetched_at > self.stale_after:
            return "error"
        waiting = snap.calls_waiting + (snap.callbacks_waiting if self.include_callbacks else 0)
        is_open = self.schedule.is_open(now)

        # Critical: someone has waited > 90 s, or nobody is online to take calls
        # (during opening hours, or at any time if a caller is waiting).
        if waiting > 0 and snap.longest_wait_time > self.critical_wait:
            return "critical"
        if self.critical_no_agents and snap.agents_online == 0 and (is_open or waiting > 0):
            return "critical"
        if waiting > 0:
            if waiting >= self.queue_calls or snap.longest_wait_time > self.queue_wait:
                return "queue"
            return "waiting"
        if not is_open:
            return "closed"
        return "idle"
