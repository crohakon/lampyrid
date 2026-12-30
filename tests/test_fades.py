"""Item 1.1: fades must be cancelled by presets and schedules."""
import asyncio

from tests.conftest import make_profile, run, write_profiles, write_schedules, make_schedule


def start_fake_fade(ctrl, fake, bulb, value=80):
    """Register a running fade task on `bulb` that keeps sending brightness."""
    async def fade():
        try:
            while True:
                await asyncio.sleep(0.02)
                await fake.set_brightness(ctrl._target(bulb), value)
        except asyncio.CancelledError:
            raise

    task = asyncio.get_running_loop().create_task(fade())
    ctrl.ramps[bulb] = task
    return task


def test_preset_cancels_running_fade(ctrl, fake):
    async def go():
        task = start_fake_fade(ctrl, fake, "office")
        await asyncio.sleep(0.05)                       # let the fade send at least once
        await ctrl.apply_bulb_states({"office": {"on": False, "brightness": 100,
                                                 "temp": 50, "mode": "white", "rgb": None}})
        await asyncio.sleep(0.08)                       # would let a surviving fade tick again
        assert task.cancelled(), "preset did not cancel the running fade"
        assert "office" not in ctrl.ramps
        after = [c for c in fake.calls if c["action"] == "bright"]
        assert fake.calls[-1]["action"] == "off", f"fade overrode the preset: {fake.calls}"
        n = len(after)
        await asyncio.sleep(0.06)
        assert len([c for c in fake.calls if c["action"] == "bright"]) == n, "fade kept running"
    run(go())


def test_schedule_off_cancels_running_fade(ctrl, fake):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s1", target="office", action={"kind": "off"})])

    async def go():
        task = start_fake_fade(ctrl, fake, "office")
        await asyncio.sleep(0.05)
        await ctrl.execute_schedule(ctrl.schedules[0])
        await asyncio.sleep(0.08)
        assert task.cancelled(), "scheduled off did not cancel the running fade"
        assert "office" not in ctrl.ramps
        assert fake.calls[-1]["action"] == "off", f"fade overrode the schedule: {fake.calls}"
    run(go())


def test_preset_with_unknown_bulb_does_not_cancel_fade(ctrl, fake):
    async def go():
        task = start_fake_fade(ctrl, fake, "hallway")
        await ctrl.apply_bulb_states({"ghost": {"on": False}, "office": {"on": True,
                                           "brightness": 50, "temp": 50, "mode": "white"}})
        assert not task.cancelled(), "unknown bulb in a preset cancelled an unrelated fade"
        assert ctrl.ramps.get("hallway") is task
        task.cancel()
        await asyncio.sleep(0)
    run(go())
