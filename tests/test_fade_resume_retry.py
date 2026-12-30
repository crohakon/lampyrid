"""Gap 2: a failed resumed off is retried; any newer command deletes the saved fade."""
import asyncio
import json
from datetime import datetime

from tests.conftest import configure, freeze_clock, make_profile, run, server, write_profiles
from tests.test_fade_off import set_state


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)


class RetryGate:
    def __init__(self, real):
        self.real = real
        self.event = asyncio.Event()
        self.retry_waits = 0

    async def sleep(self, delay):
        if delay >= 4.0:
            self.retry_waits += 1
            await self.event.wait()
            self.event.clear()
        else:
            await self.real(0)


def test_failed_resumed_off_is_retried(ctrl, fake, monkeypatch):
    real = asyncio.sleep
    gate = RetryGate(real)
    monkeypatch.setattr(asyncio, "sleep", gate.sleep)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 1)
    ctrl.saved_brightness["office"] = 80
    ctrl._save_saved_brightness()
    ctrl._save_state()
    freeze_clock(monkeypatch, dt(ctrl, 12, 10, 0))
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps(
        {"office": dt(ctrl, 12, 9, 0).isoformat()}))      # ended 60 s ago

    c2 = configure()
    fake.clear()
    fake.install(c2)
    fake.fail_actions = {"off"}

    async def go():
        task = asyncio.create_task(c2.resume_fades())
        for _ in range(2000):
            if gate.retry_waits:
                break
            await real(0.001)
        assert gate.retry_waits, "failed resumed off was not retried"
        assert c2.state["office"]["on"] is True
        fake.fail_actions = set()
        gate.event.set()
        await asyncio.wait_for(task, timeout=2)
        assert c2.state["office"]["on"] is False
        assert c2.state["office"]["brightness"] == 80
        assert "office" not in json.loads((server.CONF_DIR / "fade_state.json").read_text())
    run(go())


def test_newer_command_deletes_saved_fade_without_running_fade(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps(
        {"office": dt(ctrl, 12, 9, 0).isoformat()}))
    c2 = configure()
    fake.install(c2)
    assert "office" in c2._fade_ends

    async def go():
        await c2.command("office", "on")
    run(go())
    assert "office" not in c2._fade_ends
    assert "office" not in json.loads((server.CONF_DIR / "fade_state.json").read_text()), \
        "newer command did not delete the saved fade when no fade was running"


def test_all_command_deletes_saved_fades_for_touched_bulbs(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps({
        "office": dt(ctrl, 12, 9, 0).isoformat(),
        "hallway": dt(ctrl, 12, 9, 0).isoformat(),
    }))
    c2 = configure()
    fake.install(c2)

    async def go():
        await c2.command("all", "on")
    run(go())
    assert "office" not in c2._fade_ends and "hallway" not in c2._fade_ends
    assert json.loads((server.CONF_DIR / "fade_state.json").read_text()) == {}
