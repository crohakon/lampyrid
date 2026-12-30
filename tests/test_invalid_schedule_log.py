"""Gap D: an invalid schedule is logged once, and again only if it changes."""
import logging

from tests.conftest import make_schedule, run, write_schedules


def invalid_logs(caplog):
    return [r.getMessage() for r in caplog.records
            if r.levelno >= logging.WARNING and "invalid" in r.getMessage().lower()]


def test_invalid_schedule_logged_once_and_again_only_when_changed(ctrl, caplog):
    caplog.set_level(logging.WARNING, logger="lampyrid")
    bad = make_schedule(sid="bad", time_obj={"kind": "clock", "time": "99:99"})
    write_schedules([bad])

    async def resolve_three_times(sc):
        # resolve_time is called 7x per week and per tick/page refresh
        for _ in range(3):
            ctrl.resolved_week(sc)

    run(resolve_three_times(bad))
    assert len(invalid_logs(caplog)) == 1, \
        f"invalid schedule logged {len(invalid_logs(caplog))} times: {invalid_logs(caplog)}"

    caplog.clear()
    run(resolve_three_times(bad))
    assert invalid_logs(caplog) == [], "unchanged invalid schedule logged again"

    changed = dict(bad, time={"kind": "clock", "time": "25:00"})
    run(resolve_three_times(changed))
    assert len(invalid_logs(caplog)) == 1, "changed invalid schedule was not logged again"

    caplog.clear()
    valid_same_id = dict(bad, time={"kind": "clock", "time": "10:00"})
    run(resolve_three_times(valid_same_id))
    assert invalid_logs(caplog) == []

    # breaking the same schedule id again after it was valid logs again
    run(resolve_three_times(bad))
    assert len(invalid_logs(caplog)) == 1
