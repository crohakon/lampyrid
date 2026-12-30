"""Gap 4: a retried schedule skips only the bulbs that changed since the failure."""
from datetime import datetime

from tests.conftest import (freeze_clock, make_profile, make_schedule, run,
                            write_groups, write_profiles, write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)   # a Monday


def off_targets(fake):
    return [c["target"] for c in fake.calls if c["action"] == "off"]


def test_retry_skips_changed_bulb_and_commands_the_rest(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="all",
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    fake.fail_next = 2

    async def go():
        await ctrl.scheduler_tick()
        assert off_targets(fake) == []
        await ctrl.command("office", "on")          # changed since the failure
        await ctrl.scheduler_tick()
        assert 2 in off_targets(fake), \
            f"unchanged bulb (hallway) did not get the retried off: {fake.calls}"
        assert 1 not in off_targets(fake), \
            f"changed bulb (office) got the retried off anyway: {fake.calls}"
        assert ctrl.state["office"]["on"] is True
        assert ctrl.state["hallway"]["on"] is False
    run(go())


def test_retry_for_group_commands_unchanged_members(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_groups({"groups": [{"id": "g1", "name": "Living",
                              "bulbs": ["office", "hallway"]}], "ungrouped": []})
    write_schedules([make_schedule(sid="s", target="group:g1",
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    fake.fail_next = 2

    async def go():
        await ctrl.scheduler_tick()
        assert off_targets(fake) == []
        await ctrl.command("office", "on")
        await ctrl.scheduler_tick()
        assert off_targets(fake) == [2], \
            f"group retry did not target only the unchanged member: {fake.calls}"
        assert ctrl.state["hallway"]["on"] is False
    run(go())
