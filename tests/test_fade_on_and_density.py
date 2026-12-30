"""Fade-on must not flash at full power; one-minute fades must step smoothly."""
import asyncio

from tests.conftest import make_profile, make_schedule, run, write_profiles, write_schedules


def setup(monkeypatch):
    real = asyncio.sleep
    sleeps = []

    async def recorded(delay):
        sleeps.append(delay)
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", recorded)
    write_profiles([make_profile("joe")])
    return sleeps


def test_schedule_fade_on_starts_at_1_percent_without_power_on(ctrl, fake, monkeypatch):
    sleeps = setup(monkeypatch)
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=1,
                                   action={"kind": "on", "brightness": 80, "temp": 40,
                                           "mode": "white"})])
    ctrl.state["office"].update({"on": False, "brightness": 50})

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        tasks = list(ctrl.ramps.values())
        if tasks:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=5)
        acts = fake.actions()
        assert ("on", 1, None) not in acts, f"fade-on still sends full power first: {acts[:5]}"
        assert acts[0] == ("bright", 1, 1), f"fade-on does not start at 1%: {acts[:5]}"
        assert acts[1] == ("temp", 1, 40), f"colour/white not set right after 1%: {acts[:5]}"
        brights = [a[2] for a in acts if a[0] == "bright" and a[1] == 1]
        assert brights[-1] == 80 and ctrl.state["office"]["brightness"] == 80
        assert ctrl.state["office"]["on"] is True
        assert min(brights) == 1
    run(go())


def test_whole_house_fade_on_starts_at_1_percent_without_power_on(ctrl, fake, monkeypatch):
    setup(monkeypatch)
    write_schedules([make_schedule(sid="s", target="all", ramp_minutes=1,
                                   action={"kind": "on", "brightness": 70, "temp": 50,
                                           "mode": "white"})])
    ctrl.state["office"].update({"on": False, "brightness": 50})
    ctrl.state["hallway"].update({"on": False, "brightness": 50})

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        tasks = list(ctrl.ramps.values())
        if tasks:
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=5)
        acts = fake.actions()
        assert ("on", 0xFFFF, None) not in acts, f"broadcast fade-on sends full power: {acts[:5]}"
        assert acts[0] == ("bright", 0xFFFF, 1), f"broadcast fade-on does not start at 1%: {acts[:5]}"
        brights = [a[2] for a in acts if a[0] == "bright"]
        assert brights[-1] == 70
        assert ctrl.state["office"]["brightness"] == 70
        assert ctrl.state["hallway"]["brightness"] == 70
    run(go())


def test_one_minute_fade_on_is_smooth(ctrl, fake, monkeypatch):
    sleeps = setup(monkeypatch)

    async def go():
        ctrl.state["office"].update({"on": True, "brightness": 1})
        ctrl.start_ramp("office", 1, 100, 1.0)
        await asyncio.wait_for(ctrl.ramps["office"], timeout=5)
    run(go())

    brights = [a[2] for a in fake.actions() if a[0] == "bright"]
    assert len(brights) >= 45, f"one-minute fade only has {len(brights)} steps"
    assert brights[-1] == 100
    diffs = [abs(brights[i + 1] - brights[i]) for i in range(len(brights) - 1)]
    assert max(diffs) <= 3, f"brightness steps are too large: max {max(diffs)} ({brights[:12]})"
    assert all(brights[i] <= brights[i + 1] for i in range(len(brights) - 1))
    step_sleeps = [d for d in sleeps if d > 0.3]
    assert step_sleeps and max(step_sleeps) <= 1.0, \
        f"fade waits too long between steps: max {max(step_sleeps) if step_sleeps else None}"


def test_one_minute_fade_off_is_smooth(ctrl, fake, monkeypatch):
    sleeps = setup(monkeypatch)

    async def go():
        ctrl.state["office"].update({"on": True, "brightness": 80})
        ctrl.start_ramp("office", 80, 1, 1.0, then_off=True)
        await asyncio.wait_for(ctrl.ramps["office"], timeout=5)
    run(go())

    acts = fake.actions()
    brights = [a[2] for a in acts if a[0] == "bright"]
    assert len(brights) >= 45, f"one-minute fade-off only has {len(brights)} steps"
    assert brights[-1] == 1
    assert ("off", 1, None) in acts
    diffs = [abs(brights[i + 1] - brights[i]) for i in range(len(brights) - 1)]
    assert max(diffs) <= 3, f"fade-off steps are too large: max {max(diffs)}"
    assert all(brights[i] >= brights[i + 1] for i in range(len(brights) - 1))
    step_sleeps = [d for d in sleeps if d > 0.3]
    assert step_sleeps and max(step_sleeps) <= 1.0
