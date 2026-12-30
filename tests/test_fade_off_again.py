"""Gap 8: a new fade-off started during a fade keeps the original remembered brightness."""
import asyncio

from tests.conftest import make_profile, make_schedule, run, write_profiles, write_schedules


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


def test_new_fade_off_during_fade_keeps_original_brightness(ctrl, fake, monkeypatch):
    real = asyncio.sleep
    gate = StepGate(real)
    monkeypatch.setattr(asyncio, "sleep", gate.sleep)
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    ctrl.state["office"].update({"on": True, "brightness": 100})

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        gate.event.set()                                   # let step 1 run
        for _ in range(500):
            if ctrl.state["office"]["brightness"] < 100:
                break
            await real(0.001)
        assert 1 < ctrl.state["office"]["brightness"] < 100, ctrl.state["office"]
        assert ctrl.saved_brightness["office"] == 100

        # a second fade-off starts while the first is still running
        await ctrl.execute_schedule(ctrl.schedules[0])
        gate.hold = False
        gate.event.set()
        await asyncio.wait_for(asyncio.gather(*list(ctrl.ramps.values())), timeout=2)

        assert ctrl.saved_brightness.get("office") == 100, \
            f"new fade-off overwrote remembered brightness: {ctrl.saved_brightness}"
        assert ctrl.state["office"]["on"] is False
        assert ctrl.state["office"]["brightness"] == 100
    run(go())
