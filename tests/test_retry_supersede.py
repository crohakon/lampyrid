"""Gap A: a retried schedule must not override a newer schedule or manual command."""
from datetime import datetime

from tests.conftest import (freeze_clock, make_profile, make_schedule, run,
                            write_profiles, write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)   # a Monday


def off_actions(fake):
    return [c for c in fake.calls if c["action"] == "off"]


def test_failed_off_retry_does_not_override_on_schedule_same_minute(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([
        make_schedule(sid="off", target="office",
                      time_obj={"kind": "clock", "time": "10:00"}, action={"kind": "off"}),
        make_schedule(sid="on", target="office",
                      time_obj={"kind": "clock", "time": "10:00"},
                      action={"kind": "on", "brightness": 80, "mode": "white", "temp": 50}),
    ])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    fake.fail_next = 2                      # the "off" send fails twice; "on" succeeds

    async def go():
        await ctrl.scheduler_tick()
        assert off_actions(fake) == [], "off unexpectedly succeeded"
        assert any(c["action"] == "on" for c in fake.calls), "the on schedule did not run"
        await ctrl.scheduler_tick()          # 5 s later, still inside the catch-up window
        assert off_actions(fake) == [], \
            f"retry of the failed off overrode the newer on schedule: {fake.calls}"
        assert ctrl.state["office"]["on"] is True
    run(go())


def test_failed_schedule_retry_does_not_override_manual_command(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="off", target="office",
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    fake.fail_next = 2

    async def go():
        await ctrl.scheduler_tick()
        assert off_actions(fake) == []
        await ctrl.command("office", "on")   # manual command before the retry
        assert ctrl.state["office"]["on"] is True
        await ctrl.scheduler_tick()
        assert off_actions(fake) == [], \
            f"retry of the failed schedule overrode the manual command: {fake.calls}"
        assert ctrl.state["office"]["on"] is True
    run(go())
