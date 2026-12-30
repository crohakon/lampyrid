from datetime import datetime

from tests.conftest import (freeze_clock, fired_key, make_profile, make_schedule,
                            run, write_groups, write_profiles, write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)   # a Monday


def spy_execute(ctrl):
    attempts = []
    orig = ctrl.execute_schedule

    async def spy(sc):
        attempts.append(sc["id"])
        return await orig(sc)

    ctrl.execute_schedule = spy
    return attempts


"""Item 1.3: moving a schedule later the same day must run it again."""
# ---- 1.3 re-timed schedule on the same day ---------------------------------
def test_retimed_schedule_runs_again_same_day(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s1", target="office",
                                   time_obj={"kind": "clock", "time": "10:00"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))

    async def go():
        await ctrl.scheduler_tick()
        assert len([c for c in fake.calls if c["action"] == "off"]) == 1
        # same schedule, moved later the same day
        write_schedules([make_schedule(sid="s1", target="office",
                                       time_obj={"kind": "clock", "time": "10:05"})])
        freeze_clock(monkeypatch, dt(ctrl, 10, 5, 30))
        await ctrl.scheduler_tick()
        assert len([c for c in fake.calls if c["action"] == "off"]) == 2, \
            "re-timed schedule did not run again"
    run(go())


def test_unchanged_schedule_runs_only_once(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s1", target="office",
                                   time_obj={"kind": "clock", "time": "10:00"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))

    async def go():
        await ctrl.scheduler_tick()
        await ctrl.scheduler_tick()
        await ctrl.scheduler_tick()
        assert len([c for c in fake.calls if c["action"] == "off"]) == 1
    run(go())