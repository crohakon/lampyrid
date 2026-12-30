"""Gap 3: a failed final off of a fade is retried (up to 5 min), stops on newer commands."""
import asyncio

from tests.conftest import make_profile, make_schedule, run, write_profiles, write_schedules


class RetryGate:
    """Let step sleeps and _send sleeps pass; hold the off-retry sleep."""

    def __init__(self, real_sleep):
        self.real = real_sleep
        self.event = asyncio.Event()
        self.retry_waits = 0
        self.hold = True

    async def sleep(self, delay):
        if delay >= 4.0 and self.hold:
            self.retry_waits += 1
            await self.event.wait()
            self.event.clear()
        else:
            await self.real(0)


def setup_fade(ctrl, target="office"):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target=target, ramp_minutes=0.1,
                                   action={"kind": "off"})])


async def wait_for_retry(gate, real_sleep):
    for _ in range(2000):
        if gate.retry_waits:
            return True
        await real_sleep(0.001)
    return False


def test_failed_final_off_is_retried_and_state_shows_real_level(ctrl, fake, monkeypatch):
    real = asyncio.sleep
    gate = RetryGate(real)
    monkeypatch.setattr(asyncio, "sleep", gate.sleep)
    setup_fade(ctrl)
    ctrl.state["office"].update({"on": True, "brightness": 80})
    fake.fail_actions = {"off"}

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        assert await wait_for_retry(gate, real), "failed final off was not retried"
        # while the off has not succeeded yet, state must show the bulb's real level
        assert ctrl.state["office"]["on"] is True
        assert ctrl.state["office"]["brightness"] == 1, \
            f"state showed restored brightness while bulb was still on: {ctrl.state['office']}"

        fake.fail_actions = set()
        gate.hold = False
        gate.event.set()
        await asyncio.wait_for(asyncio.gather(*list(ctrl.ramps.values())), timeout=2)
        assert ctrl.state["office"]["on"] is False
        assert ctrl.state["office"]["brightness"] == 80, \
            "brightness not restored once the retried off succeeded"
    run(go())


def test_off_retry_stops_for_bulb_changed_by_newer_command(ctrl, fake, monkeypatch):
    real = asyncio.sleep
    gate = RetryGate(real)
    monkeypatch.setattr(asyncio, "sleep", gate.sleep)
    setup_fade(ctrl)
    attempts = []
    orig = fake.set_power

    async def spy(target, on):
        attempts.append((target, on))
        return await orig(target, on)

    fake.set_power = spy
    ctrl.state["office"].update({"on": True, "brightness": 80})
    fake.fail_actions = {"off"}

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        assert await wait_for_retry(gate, real)
        await ctrl.command("office", "on")          # newer manual command
        before = len(attempts)
        gate.hold = False
        gate.event.set()
        await asyncio.wait_for(asyncio.gather(*list(ctrl.ramps.values())), timeout=2)
        assert len(attempts) == before, "off was retried after a newer manual command"
        assert ctrl.state["office"]["on"] is True
    run(go())


def test_failed_final_off_gives_up_after_bounded_time(ctrl, fake, monkeypatch):
    real = asyncio.sleep

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    setup_fade(ctrl)
    attempts = []
    orig = fake.set_power

    async def spy(target, on):
        attempts.append((target, on))
        return await orig(target, on)

    fake.set_power = spy
    ctrl.state["office"].update({"on": True, "brightness": 80})
    fake.fail_actions = {"off"}

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        await asyncio.wait_for(asyncio.gather(*list(ctrl.ramps.values())), timeout=5)
        assert ctrl.state["office"]["on"] is True
        assert ctrl.state["office"]["brightness"] == 1, \
            "state showed restored brightness although the bulb stayed on"
        assert 2 < len(attempts) <= 130, f"retry attempts not bounded: {len(attempts)}"
    run(go())
