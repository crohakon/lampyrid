"""Gap B: fade-offs in progress are saved and resumed after a restart."""
import asyncio
import json
import logging
from datetime import datetime

from tests.conftest import (configure, freeze_clock, make_profile, make_schedule,
                            run, server, write_profiles, write_schedules)
from tests.test_fade_off import set_state


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)


class StepGate:
    def __init__(self, real):
        self.real = real
        self.event = asyncio.Event()
        self.hold = True

    async def sleep(self, delay):
        if delay >= 0.5 and self.hold:
            await self.event.wait()
            self.event.clear()
        else:
            await self.real(0)


def fade_file():
    return json.loads((server.CONF_DIR / "fade_state.json").read_text())


def start_fade_gated(ctrl, fake, monkeypatch):
    real = asyncio.sleep
    gate = StepGate(real)
    monkeypatch.setattr(asyncio, "sleep", gate.sleep)
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    set_state(ctrl, "office", True, 100)

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        gate.event.set()                                  # let step 1 run
        for _ in range(500):
            if ctrl.state["office"]["brightness"] < 100:
                break
            await real(0.001)
        assert 1 < ctrl.state["office"]["brightness"] < 100
    run(go())
    return gate, real


def test_restart_continues_fade_with_time_remaining(ctrl, fake, monkeypatch):
    freeze_clock(monkeypatch, dt(ctrl, 12, 0, 0))
    gate, real = start_fade_gated(ctrl, fake, monkeypatch)
    saved = fade_file()
    assert "office" in saved, f"fade-off in progress was not saved: {saved}"
    assert datetime.fromisoformat(saved["office"]) == dt(ctrl, 12, 0, 6)   # 0.1 min end

    freeze_clock(monkeypatch, dt(ctrl, 12, 0, 2))          # 4 s left
    gate.hold = False

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    c2 = configure()
    fake.clear()
    fake.install(c2)

    async def go2():
        await c2.resume_fades()
        await asyncio.wait_for(asyncio.gather(*list(c2.ramps.values())), timeout=2)
    run(go2())
    assert ("off", 1, None) in fake.actions(), \
        f"resumed fade did not finish with off: {fake.calls}"
    assert c2.state["office"]["on"] is False
    assert c2.state["office"]["brightness"] == 100
    assert "office" not in fade_file()


def test_restart_within_five_minutes_after_end_sends_off(ctrl, fake, monkeypatch):
    real = asyncio.sleep
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 1)
    ctrl.saved_brightness["office"] = 80
    ctrl._save_saved_brightness()
    ctrl._save_state()
    freeze_clock(monkeypatch, dt(ctrl, 12, 10, 0))
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps(
        {"office": dt(ctrl, 12, 9, 0).isoformat()}))       # ended 60 s ago

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    c2 = configure()
    fake.clear()
    fake.install(c2)

    async def go():
        await c2.resume_fades()
    run(go())
    assert ("off", 1, None) in fake.actions()
    assert c2.state["office"]["on"] is False
    assert c2.state["office"]["brightness"] == 80
    assert "office" not in fade_file()


def test_restart_long_after_end_leaves_light_alone(ctrl, fake, monkeypatch, caplog):
    real = asyncio.sleep
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 1)
    ctrl._save_state()
    freeze_clock(monkeypatch, dt(ctrl, 12, 10, 0))
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps(
        {"office": dt(ctrl, 12, 0, 0).isoformat()}))       # ended 10 minutes ago

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    caplog.set_level(logging.WARNING, logger="lampyrid")
    c2 = configure()
    fake.clear()
    fake.install(c2)

    async def go():
        await c2.resume_fades()
    run(go())
    assert fake.calls == [], f"stale fade-off touched the light: {fake.calls}"
    assert c2.state["office"]["on"] is True
    assert "office" not in fade_file()
    assert any("fade-off" in r.getMessage() for r in caplog.records), \
        "stale fade-off was not logged"


def test_newer_command_cancels_saved_fade(ctrl, fake, monkeypatch):
    real = asyncio.sleep
    gate = StepGate(real)
    monkeypatch.setattr(asyncio, "sleep", gate.sleep)
    freeze_clock(monkeypatch, dt(ctrl, 12, 0, 0))
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    set_state(ctrl, "office", True, 100)

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        gate.event.set()
        for _ in range(500):
            if ctrl.state["office"]["brightness"] < 100:
                break
            await real(0.001)
        assert 1 < ctrl.state["office"]["brightness"] < 100
        assert "office" in fade_file()
        gate.hold = False
        gate.event.set()
        await asyncio.wait_for(ctrl.command("office", "on"), timeout=2)
    run(go())
    assert "office" not in fade_file(), "a newer command did not cancel the saved fade"

