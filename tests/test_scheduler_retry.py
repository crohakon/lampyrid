from datetime import datetime

from tests.conftest import (freeze_clock, fired_key, make_profile, make_schedule,
                            run, write_groups, write_profiles, write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)   # a Monday


def spy_execute(ctrl):
    attempts = []
    orig = ctrl.execute_schedule

    async def spy(sc, **kwargs):
        attempts.append(sc["id"])
        return await orig(sc, **kwargs)

    ctrl.execute_schedule = spy
    return attempts


"""Item 1.2: a failed schedule must not be lost."""
# ---- 1.2 failed schedules are lost -----------------------------------------
def test_failed_schedule_retries_on_next_tick(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s1", target="office", action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    fake.fail_next = 2                 # both send attempts in _send fail

    async def go():
        await ctrl.scheduler_tick()
        assert fake.calls == [], "command unexpectedly succeeded"
        assert fired_key(ctrl, "s1") is None, "failed schedule was marked as fired"
        await ctrl.scheduler_tick()
        assert ("off", 1, None) in fake.actions(), "schedule was not retried on the next tick"
        assert fired_key(ctrl, "s1") is not None, "successful retry was not recorded as fired"
    run(go())


def test_schedule_with_missing_preset_not_retried(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(
        sid="s1", action={"kind": "preset", "owner": "joe", "preset_id": "gone"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    attempts = spy_execute(ctrl)

    async def go():
        await ctrl.scheduler_tick()
        await ctrl.scheduler_tick()
        assert fake.calls == []
        assert attempts == ["s1"], f"missing-preset schedule was retried: {attempts}"
    run(go())


def test_schedule_with_empty_group_not_retried(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_groups({"groups": [{"id": "g1", "name": "Empty", "bulbs": []}],
                  "ungrouped": ["office", "hallway"]})
    write_schedules([make_schedule(sid="s1", target="group:g1", action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    attempts = spy_execute(ctrl)

    async def go():
        await ctrl.scheduler_tick()
        await ctrl.scheduler_tick()
        assert fake.calls == []
        assert attempts == ["s1"], f"empty-group schedule was retried: {attempts}"
    run(go())


