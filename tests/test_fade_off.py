"""Item 2.3: fade-off on a light that is already off."""
import asyncio

from tests.conftest import make_profile, make_schedule, run, write_profiles, write_schedules


def fast_sleep(monkeypatch):
    real = asyncio.sleep

    async def fake(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fake)
    return real


def set_state(ctrl, bulb, on, brightness):
    ctrl.state[bulb].update({"on": on, "brightness": brightness})


async def finish_ramps(ctrl):
    tasks = list(ctrl.ramps.values())
    if tasks:
        await asyncio.gather(*tasks)


def test_fade_off_on_bulb_already_off_sends_only_off(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    set_state(ctrl, "office", False, 40)

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        await finish_ramps(ctrl)
        assert fake.actions() == [("off", 1, None)], \
            f"fade sent brightness to an already-off bulb: {fake.calls}"
        assert ctrl.state["office"]["brightness"] == 40, \
            "saved brightness for an already-off bulb was changed"
        assert ctrl.state["office"]["on"] is False
    run(go())


def test_fade_off_all_only_fades_bulbs_that_are_on(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="all", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    set_state(ctrl, "office", True, 80)
    set_state(ctrl, "hallway", False, 60)

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        await finish_ramps(ctrl)
        bright_targets = {c["target"] for c in fake.calls if c["action"] == "bright"}
        assert bright_targets == {1}, \
            f"fade-off sent brightness to bulbs that are off: {fake.calls}"
        assert ("off", 2, None) in fake.actions(), "off bulb did not get a plain off"
        assert ("off", 1, None) in fake.actions(), "faded bulb did not get its final off"
        assert ctrl.state["hallway"]["brightness"] == 60
    run(go())


def test_fade_off_remembers_brightness_and_restores_on_turn_on(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    set_state(ctrl, "office", True, 80)

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        await finish_ramps(ctrl)
        assert ctrl.state["office"]["on"] is False
        assert ctrl.state["office"]["brightness"] == 80, \
            "fade-off left the saved brightness at 1%"
        fake.clear()
        await ctrl.command("office", "on")
        assert ("bright", 1, 80) in fake.actions(), \
            f"brightness was not restored when turning the bulb on: {fake.calls}"
        assert ctrl.state["office"]["brightness"] == 80
        assert ctrl.state["office"]["on"] is True
    run(go())
