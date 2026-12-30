"""Gap B: cancelling one bulb's fade must not strand the rest of an all-bulb fade."""
import asyncio

import pytest

from tests.conftest import run


class StepGate:
    """Gate only the ramp's long step sleeps, let _send's small sleeps pass."""

    def __init__(self, real_sleep):
        self.real_sleep = real_sleep
        self.event = asyncio.Event()
        self.gated_calls = 0

    async def sleep(self, delay):
        if delay >= 1.5:
            self.gated_calls += 1
            await self.event.wait()
            self.event.clear()
        else:
            await self.real_sleep(0)


def test_cancelling_one_bulb_does_not_strand_rest_of_all_fade(ctrl, fake, monkeypatch):
    real_sleep = asyncio.sleep
    gate = StepGate(real_sleep)

    async def go():
        monkeypatch.setattr(asyncio, "sleep", gate.sleep)
        ctrl.start_ramp("all", 1, 100, 0.1, then_off=True)   # 2 steps + final off
        task = ctrl.ramps["all"]

        gate.event.set()                                    # let step 1 run
        for _ in range(200):
            if fake.calls:
                break
            await real_sleep(0.001)
        assert fake.calls, "ramp did not send its first step"

        ctrl.cancel_ramps("office")                         # manual/bulb-specific cancel
        gate.event.set()                                    # let the rest run
        try:
            await asyncio.wait_for(asyncio.shield(task), timeout=2)
        except asyncio.CancelledError:
            pytest.fail("cancelling one bulb cancelled the whole-house fade")
        except asyncio.TimeoutError:
            pytest.fail("all-bulb fade stalled after cancelling one bulb")

        assert fake.actions() == [
            ("bright", 0xFFFF, 50),                         # step 1: whole house
            ("bright", 2, 100),                             # step 2: hallway only
            ("off", 2, None),                               # final off: hallway only
        ], f"remaining bulbs were stranded: {fake.calls}"
    run(go())
