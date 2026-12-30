"""Gap A: setting a bulb off must not erase its remembered brightness."""
import pytest

from tests.conftest import make_profile, make_schedule, run, write_profiles, write_schedules
from tests.test_fade_off import fast_sleep, finish_ramps, set_state


async def fade_off(ctrl):
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    await ctrl.execute_schedule(ctrl.schedules[0])
    await finish_ramps(ctrl)


OFF_STATE = {"on": False, "brightness": 50, "temp": 50, "mode": "white", "rgb": None}
ON_40 = {"on": True, "brightness": 40, "temp": 50, "mode": "white", "rgb": None}


def test_preset_setting_off_keeps_remembered_brightness(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 80)

    async def go():
        await fade_off(ctrl)
        assert ctrl.saved_brightness.get("office") == 80
        fake.clear()
        await ctrl.apply_bulb_states({"office": OFF_STATE})
        assert ctrl.saved_brightness.get("office") == 80, \
            "preset setting the bulb off erased the remembered brightness"
        await ctrl.command("office", "on")
        assert ("bright", 1, 80) in fake.actions(), \
            f"remembered brightness not restored on later on: {fake.calls}"
    run(go())


def test_preset_setting_on_with_brightness_forgets_old_value(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 80)

    async def go():
        await fade_off(ctrl)
        assert ctrl.saved_brightness.get("office") == 80
        await ctrl.apply_bulb_states({"office": ON_40})
        assert "office" not in ctrl.saved_brightness, \
            "new brightness sent successfully did not replace the remembered value"
        assert ctrl.state["office"]["brightness"] == 40
    run(go())


def test_failed_brightness_send_keeps_remembered_brightness(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 80)

    async def go():
        await fade_off(ctrl)
        fake.fail_actions = {"bright"}

        with pytest.raises(Exception):
            await ctrl.apply_bulb_states({"office": ON_40})
        assert ctrl.saved_brightness.get("office") == 80, \
            "remembered brightness was forgotten although no brightness was sent"
    run(go())
