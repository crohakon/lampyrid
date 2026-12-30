"""Gap 2: remembered brightness survives a restart."""
from tests.conftest import configure, make_profile, make_schedule, run, server, write_profiles, write_schedules
from tests.test_fade_off import fast_sleep, finish_ramps, set_state


def test_remembered_brightness_survives_restart(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    set_state(ctrl, "office", True, 80)

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        await finish_ramps(ctrl)
    run(go())
    assert ctrl.saved_brightness.get("office") == 80

    c2 = configure()                      # simulate restart
    assert c2.saved_brightness.get("office") == 80, \
        f"remembered brightness was not persisted: {c2.saved_brightness}"
    fake.install(c2)

    async def go2():
        await c2.command("office", "on")
        assert ("bright", 1, 80) in fake.actions(), \
            f"restored brightness lost after restart: {fake.calls}"
    run(go2())
