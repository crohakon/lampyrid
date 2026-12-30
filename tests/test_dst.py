"""Item 2.2: elapsed time compared in UTC, not local wall time (America/Detroit)."""
from datetime import datetime
from zoneinfo import ZoneInfo

from tests.conftest import (freeze_clock, make_profile, make_schedule, run,
                            write_profiles, write_schedules)

DETROIT = ZoneInfo("America/Detroit")


def test_spring_forward_fires_using_utc_elapsed(ctrl, fake, monkeypatch):
    # 2026-03-08: clocks jump 02:00 -> 03:00. 01:58 EST is only 3 min before 03:01 EDT.
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", days=[6],
                                   time_obj={"kind": "clock", "time": "01:58"})])
    freeze_clock(monkeypatch, datetime(2026, 3, 8, 3, 1, tzinfo=DETROIT))

    async def go():
        await ctrl.scheduler_tick()
        assert ("off", 1, None) in fake.actions(), \
            f"spring-forward window not recognised: {fake.calls}"
    run(go())


def test_fall_back_does_not_fire_early(ctrl, fake, monkeypatch):
    # 2026-11-01: 01:00-02:00 repeats. 00:58 EDT is 64 min before 01:02 EST (fold=1).
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", days=[6],
                                   time_obj={"kind": "clock", "time": "00:58"})])
    now = datetime(2026, 11, 1, 1, 2, tzinfo=DETROIT, fold=1)   # 01:02 EST
    freeze_clock(monkeypatch, now)

    async def go():
        await ctrl.scheduler_tick()
        assert fake.calls == [], f"fall-back schedule fired early: {fake.calls}"
    run(go())


def test_fall_back_fires_across_repeated_hour(ctrl, fake, monkeypatch):
    # 01:59 EDT (fold=0) is 2 min before 01:01 EST (fold=1): inside the window.
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", days=[6],
                                   time_obj={"kind": "clock", "time": "01:59"})])
    now = datetime(2026, 11, 1, 1, 1, tzinfo=DETROIT, fold=1)   # 01:01 EST
    freeze_clock(monkeypatch, now)

    async def go():
        await ctrl.scheduler_tick()
        assert ("off", 1, None) in fake.actions(), \
            f"fall-back window not recognised: {fake.calls}"
    run(go())
