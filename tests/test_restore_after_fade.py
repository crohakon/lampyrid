"""Gap 1: colour/white-temp after a fade-off restores remembered brightness."""
from tests.conftest import (make_profile, make_schedule, run, write_groups,
                            write_profiles, write_schedules)
from tests.test_fade_off import fast_sleep, finish_ramps, set_state


async def fade_off(ctrl, target):
    write_schedules([make_schedule(sid="s", target=target, ramp_minutes=0.1,
                                   action={"kind": "off"})])
    await ctrl.execute_schedule(ctrl.schedules[0])
    await finish_ramps(ctrl)


def test_temp_restores_brightness_single_bulb(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 80)

    async def go():
        await fade_off(ctrl, "office")
        fake.clear()
        await ctrl.command("office", "temp", 30)
        assert ("temp", 1, 30) in fake.actions()
        assert ("bright", 1, 80) in fake.actions(), \
            f"white temp did not restore remembered brightness: {fake.calls}"
        assert ctrl.state["office"]["brightness"] == 80
        assert ctrl.state["office"]["on"] is True
    run(go())


def test_rgb_restores_brightness_single_bulb(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 60)

    async def go():
        await fade_off(ctrl, "office")
        fake.clear()
        await ctrl.command("office", "rgb", [255, 0, 0])
        assert ("rgb", 1, [255, 0, 0]) in fake.actions()
        assert ("bright", 1, 60) in fake.actions(), \
            f"colour did not restore remembered brightness: {fake.calls}"
        assert ctrl.state["office"]["brightness"] == 60
    run(go())


def test_temp_restores_brightness_group(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    write_groups({"groups": [{"id": "g1", "name": "Living", "bulbs": ["office", "hallway"]}],
                  "ungrouped": []})
    set_state(ctrl, "office", True, 80)
    set_state(ctrl, "hallway", True, 40)

    async def go():
        await fade_off(ctrl, "group:g1")
        fake.clear()
        await ctrl.command("group:g1", "temp", 25)
        assert ("bright", 1, 80) in fake.actions(), \
            f"group temp did not restore office brightness: {fake.calls}"
        assert ("bright", 2, 40) in fake.actions(), \
            f"group temp did not restore hallway brightness: {fake.calls}"
        assert ctrl.state["office"]["brightness"] == 80
        assert ctrl.state["hallway"]["brightness"] == 40
    run(go())


def test_temp_restores_brightness_all(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 80)
    set_state(ctrl, "hallway", True, 40)

    async def go():
        await fade_off(ctrl, "all")
        fake.clear()
        await ctrl.command("all", "temp", 50)
        assert ("bright", 1, 80) in fake.actions(), \
            f"'all' temp did not restore office brightness: {fake.calls}"
        assert ("bright", 2, 40) in fake.actions(), \
            f"'all' temp did not restore hallway brightness: {fake.calls}"
        assert ctrl.state["office"]["brightness"] == 80
        assert ctrl.state["hallway"]["brightness"] == 40
    run(go())


def test_explicit_brightness_replaces_remembered_value(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 80)

    async def go():
        await fade_off(ctrl, "office")
        fake.clear()
        await ctrl.command("office", "bright", 20)
        assert ("bright", 1, 20) in fake.actions()
        fake.clear()
        await ctrl.command("office", "temp", 30)
        assert ("bright", 1, 80) not in fake.actions(), \
            "explicit brightness did not replace the remembered value"
        assert ctrl.state["office"]["brightness"] == 20
    run(go())
