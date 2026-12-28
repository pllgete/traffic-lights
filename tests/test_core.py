from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from traffic_lights import app
from traffic_lights.app import DEFAULT_LOOKS, Renderer, seconds_without_data
from traffic_lights.dmx import ArtNet, EnttecPro
from traffic_lights.effects import Rain
from traffic_lights.fixtures import MODES, build_fixtures
from traffic_lights.states import Schedule, StateMachine
from traffic_lights.zendesk import QueueSnapshot

MNL = ZoneInfo("Asia/Manila")


def snap(**kw):
    kw.setdefault("fetched_at", 100.0)
    return QueueSnapshot(**kw)


def machine(**cfg):
    cfg.setdefault("looks", DEFAULT_LOOKS)
    return StateMachine(cfg, Schedule(cfg.get("schedule")))


def test_nl_rules():
    m = machine()
    A = dict(agents_online=4)
    assert m.evaluate(snap(**A), 101) == "idle"                                              # steady green
    assert m.evaluate(snap(calls_waiting=1, longest_wait_time=5, **A), 101) == "waiting"      # yellow rain
    assert m.evaluate(snap(calls_waiting=1, longest_wait_time=30, **A), 101) == "waiting"     # 30 s is not > 30
    assert m.evaluate(snap(calls_waiting=1, longest_wait_time=31, **A), 101) == "queue"       # red rain: wait > 30
    assert m.evaluate(snap(calls_waiting=2, longest_wait_time=3, **A), 101) == "queue"        # red rain: 2+ waiting
    assert m.evaluate(snap(calls_waiting=1, longest_wait_time=90, **A), 101) == "queue"       # 90 s is not > 90
    assert m.evaluate(snap(calls_waiting=1, longest_wait_time=91, **A), 101) == "critical"    # flashing red
    assert m.evaluate(snap(calls_waiting=5, longest_wait_time=120, **A), 101) == "critical"
    assert m.evaluate(snap(agents_online=0), 101) == "critical"                               # no agents
    assert m.evaluate(snap(callbacks_waiting=2, **A), 101) == "idle"  # callbacks ignored by default


def test_error_beats_everything():
    m = machine()
    assert m.evaluate(None, 100) == "error"
    assert m.evaluate(snap(calls_waiting=9, longest_wait_time=500), 200) == "error"  # stale data


def test_no_agents_switch_and_closed_hours():
    m = machine(thresholds={"critical_when_no_agents": False})
    assert m.evaluate(snap(agents_online=0), 101) == "idle"
    closed = machine(schedule={"enabled": True, "open": "17:00", "close": "14:00"})
    at_15 = datetime(2026, 11, 11, 15, 0, tzinfo=MNL)
    assert closed.evaluate(snap(agents_online=0), 101, now=at_15) == "closed"          # nobody expected online
    assert closed.evaluate(snap(calls_waiting=1, agents_online=0), 101, now=at_15) == "critical"


def test_overnight_schedule():
    s = Schedule({"enabled": True, "open": "17:00", "close": "14:00", "timezone": "Asia/Manila"})
    assert s.is_open(datetime(2026, 11, 11, 18, 0, tzinfo=MNL))
    assert s.is_open(datetime(2026, 11, 11, 3, 0, tzinfo=MNL))
    assert s.is_open(datetime(2026, 11, 11, 13, 59, tzinfo=MNL))
    assert not s.is_open(datetime(2026, 11, 11, 15, 0, tzinfo=MNL))
    weekdays = Schedule({"enabled": True, "open": "17:00", "close": "02:00", "days": [0, 1, 2, 3, 4]})
    # Saturday 01:00 belongs to Friday's shift -> open; Sunday 01:00 belongs to Saturday -> closed
    assert weekdays.is_open(datetime(2026, 11, 14, 1, 0, tzinfo=MNL))
    assert not weekdays.is_open(datetime(2026, 11, 15, 1, 0, tzinfo=MNL))


def test_calls_override_closed_hours():
    m = machine(schedule={"enabled": True, "open": "17:00", "close": "14:00"})
    at_15 = datetime(2026, 11, 11, 15, 0, tzinfo=MNL)
    assert m.evaluate(snap(calls_waiting=1, agents_online=2), 101, now=at_15) == "waiting"
    assert m.evaluate(snap(agents_online=2), 101, now=at_15) == "closed"


def test_hsi16_encoding_and_address():
    [fx] = build_fixtures([{"address": 49, "mode": "hsi16"}])
    uni = bytearray(512)
    fx.write(uni, [(0.0, 1.0, 0.0)] * 16, brightness=1.0)  # green
    assert uni[:48] == bytes(48)
    i, h, s = uni[48:51]
    assert (i, s) == (255, 255) and h == round(255 / 3)
    assert fx.last_channel == 96


def test_rgb16_puts_level_on_intensity():
    [fx] = build_fixtures([{"address": 1, "mode": "rgb16"}])
    uni = bytearray(512)
    fx.write(uni, [(0.5, 0.2, 0.0)] * 16, brightness=1.0)
    assert list(uni[:7]) == [128, 0, 132, 255, 255, 102, 0]


def test_overlap_rejected():
    with pytest.raises(ValueError, match="overlaps"):
        build_fixtures([{"address": 1, "mode": "hsi16"}, {"address": 40, "mode": "hsi16"}])
    with pytest.raises(ValueError):
        build_fixtures([{"address": 480, "mode": "hsi16"}])


def test_rain_moves_down():
    r = Rain(16, {"color": "orange", "drops": 0, "speed": 10, "trail": 3}, seed=1)
    r.drops = [0.0]
    a = r.render(0, 0.1)
    b = r.render(0.5, 0.5)
    brightest = lambda f: max(range(16), key=lambda i: f[i][0])
    assert brightest(b) > brightest(a)
    assert all(0 <= c <= 1 for px in b for c in px)


def test_crossfade():
    fixtures = build_fixtures([{"address": 1, "mode": "hsi4"}])
    r = Renderer(fixtures, {"a": {"effect": "solid", "color": "red"}, "b": {"effect": "solid", "color": "blue"}}, 1.0)
    r.set_look("a", 0)
    r.render(0, 0)
    r.set_look("b", 10)
    mid = r.render(10.5, 0.5)[0][0]
    assert 0.4 < mid[0] < 0.6 and mid[2] > 0.1
    assert r.render(11.5, 1)[0][0][0] == 0


def test_enttec_frame():
    f = EnttecPro.frame(bytes(512))
    assert f[:4] == b"\x7e\x06\x01\x02" and f[-1] == 0xE7 and len(f) == 518


def test_artnet_packet():
    a = ArtNet("127.0.0.1", universe=1)
    p = a.packet(bytes(range(256)) * 2)
    assert p[:8] == b"Art-Net\x00" and p[8:10] == b"\x00\x50"
    assert p[14:16] == b"\x01\x00" and p[16:18] == b"\x02\x00" and len(p) == 18 + 512


def test_all_modes_encode():
    for m in MODES.values():
        assert len(m.encode([(1, 0.4, 0)] * m.pixels, 0.8)) == m.channels


def test_example_config_loads_every_look():
    from traffic_lights.app import load_config
    from traffic_lights.effects import make_effect

    cfg = load_config("config.example.yaml")
    build_fixtures(cfg["fixtures"])
    for name, look in cfg["looks"].items():
        make_effect(look, 16).render(0, 0.03)
    assert make_effect({"effect": False}, 4).render(0, 0) == [(0.0, 0.0, 0.0)] * 4


def test_snapshot_parsing():
    s = QueueSnapshot.from_api(
        {"current_queue_activity": {"calls_waiting": 2, "longest_wait_time": 33, "agents_online": None}}, 5
    )
    assert (s.calls_waiting, s.longest_wait_time, s.agents_online) == (2, 33, 0)


def test_seconds_without_data_counts_from_start_until_first_answer():
    assert seconds_without_data(None, started=100.0, now=450.0) == 350.0


def test_seconds_without_data_counts_from_last_good_answer():
    snap = QueueSnapshot(fetched_at=400.0)
    assert seconds_without_data(snap, started=100.0, now=450.0) == 50.0


def test_failed_dmx_send_exits_so_systemd_restarts(monkeypatch):
    class DeadDongle:
        sends = 0
        closed = False

        def send(self, universe):
            self.sends += 1
            raise OSError("device disconnected")

        def close(self):
            self.closed = True

    dongle = DeadDongle()
    monkeypatch.setattr(app, "make_driver", lambda *_: dongle)
    monkeypatch.setattr(app.signal, "signal", lambda *_: None)

    assert app.main(["-c", "config.example.yaml", "--look", "idle"]) == 1
    assert dongle.sends == 2  # one frame, then the blackout attempt
    assert dongle.closed
