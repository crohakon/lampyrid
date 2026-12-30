"""Gap 1: a command sent after startup wins over a resumed fade-off."""
import asyncio
import json
import time
from datetime import datetime, timedelta

from tests.conftest import configure, freeze_clock, make_profile, run, server, write_profiles
from tests.test_fade_off import set_state


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)


def fast(monkeypatch):
    real = asyncio.sleep

    async def fake(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fake)
    return real


def test_command_after_startup_wins_over_resumed_off(ctrl, fake, monkeypatch):
    fast(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 1)
    ctrl._save_state()
    freeze_clock(monkeypatch, dt(ctrl, 12, 10, 0))
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps(
        {"office": dt(ctrl, 12, 9, 0).isoformat()}))      # off due, ended 60 s ago

    c2 = configure()
    fake.clear()
    fake.install(c2)

    async def go():
        await c2.command("office", "on")                 # newer command after startup
        fake.clear()
        await c2.resume_fades()
        assert ("off", 1, None) not in fake.actions(), \
            f"resumed off overrode a newer command: {fake.calls}"
        assert c2.state["office"]["on"] is True
        assert "office" not in json.loads((server.CONF_DIR / "fade_state.json").read_text())
    run(go())


def test_command_after_startup_wins_over_resumed_fade(ctrl, fake, monkeypatch):
    fast(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 50)
    ctrl._save_state()
    ctrl.saved_brightness["office"] = 90
    ctrl._save_saved_brightness()
    freeze_clock(monkeypatch, dt(ctrl, 12, 0, 0))
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps(
        {"office": dt(ctrl, 12, 0, 10).isoformat()}))     # 10 s left

    c2 = configure()
    fake.clear()
    fake.install(c2)

    async def go():
        await c2.command("office", "temp", 30)           # newer command after startup
        fake.clear()
        await c2.resume_fades()
        assert not c2.ramps, "resume started a fade although a newer command ran"
        assert ("off", 1, None) not in fake.actions()
    run(go())


def test_recheck_happens_just_before_acting_on_each_bulb(ctrl, fake, monkeypatch):
    fast(monkeypatch)
    write_profiles([make_profile("joe")])
    for b in ("office", "hallway"):
        set_state(ctrl, b, True, 1)
    ctrl._save_state()
    freeze_clock(monkeypatch, dt(ctrl, 12, 10, 0))
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps({
        "office": dt(ctrl, 12, 9, 0).isoformat(),
        "hallway": dt(ctrl, 12, 9, 0).isoformat(),
    }))

    c2 = configure()
    fake.clear()
    fake.install(c2)
    orig_send = c2._send

    async def spy(bulb, action, value, **kwargs):
        if bulb == "office" and action == "off":
            # a command for hallway arrives while resume is working on office
            c2._last_change["hallway"] = (time.monotonic() + 1000.0, "manual")
        return await orig_send(bulb, action, value, **kwargs)

    c2._send = spy

    async def go():
        await c2.resume_fades()
    run(go())
    assert ("off", 1, None) in fake.actions(), "office off was not sent"
    assert ("off", 2, None) not in fake.actions(), \
        "hallway was still acted on after a newer command mid-resume"
    assert "hallway" not in json.loads((server.CONF_DIR / "fade_state.json").read_text())
