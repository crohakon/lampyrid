"""Item 2.5: a restart must not repeat a schedule that already ran."""
import json
from datetime import datetime

from tests.conftest import (configure, freeze_clock, make_profile, make_schedule,
                            run, server, write_profiles, write_schedules)


def dt(ctrl, h, m, s=0, day=15):
    return datetime(2026, 6, day, h, m, s, tzinfo=ctrl.tz)


def test_completed_schedule_not_rerun_after_restart(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office",
                                   time_obj={"kind": "clock", "time": "10:00"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))

    async def go():
        await ctrl.scheduler_tick()
        assert len([c for c in fake.calls if c["action"] == "off"]) == 1
    run(go())

    # simulate a restart: fresh Controller reading the same config dir
    c2 = configure()
    fake.install(c2)
    freeze_clock(monkeypatch, dt(c2, 10, 1, 0))

    async def go2():
        await c2.scheduler_tick()
        assert len([c for c in fake.calls if c["action"] == "off"]) == 1, \
            "restart repeated a schedule that had already run"
    run(go2())


def test_old_fired_entries_are_cleared(ctrl, monkeypatch):
    freeze_clock(monkeypatch, dt(ctrl, 12, 0, 0))
    old_iso = dt(ctrl, 10, 0, 0, day=10).isoformat()      # 5 days ago
    recent_iso = dt(ctrl, 10, 0, 0, day=15).isoformat()   # today
    (server.CONF_DIR / "fired.json").write_text(json.dumps([["old", old_iso],
                                                             ["recent", recent_iso]]))
    c = configure()
    assert ("recent", recent_iso) in c.fired, "recent fired entry was not loaded"
    assert ("old", old_iso) not in c.fired, "old fired entry was not cleared"


def test_fired_runs_are_saved_to_file(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office",
                                   time_obj={"kind": "clock", "time": "10:00"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))

    async def go():
        await ctrl.scheduler_tick()
    run(go())
    saved = json.loads((server.CONF_DIR / "fired.json").read_text())
    assert any(entry[0] == "s" for entry in saved), saved
