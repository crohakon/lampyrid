"""Gap 7: conflicts appear under the day of the schedule's timeline dot; Sun->Mon too."""
from datetime import date, timedelta

from astral.sun import sun as astral_sun

from tests.conftest import freeze_date, make_profile, make_schedule, run, write_profiles, write_schedules


def sunset_plus(ctrl, d, offset):
    s = astral_sun(ctrl.loc.observer, date=d, tzinfo=ctrl.tz)
    return s["sunset"] + timedelta(minutes=offset)


def days_for(conflicts, a, b):
    out = set()
    for c in conflicts:
        pair = {c["a"]["id"], c["b"]["id"]}
        if pair == {a, b}:
            out.add(c["day"])
    return out


def test_conflict_shown_under_same_day_as_timeline_dot(ctrl, monkeypatch):
    freeze_date(monkeypatch, date(2026, 6, 15))          # Monday
    write_profiles([make_profile("joe")])
    due = sunset_plus(ctrl, date(2026, 6, 15), 180)       # Tuesday 00:10
    write_schedules([
        make_schedule(sid="sunset", name="Sunset off", days=[0],       # dot on Monday
                      time_obj={"kind": "sunset", "offset": 180}, target="office"),
        make_schedule(sid="midnight", name="Midnight off", days=[1],    # dot on Tuesday
                      time_obj={"kind": "clock", "time": f"{due.hour:02d}:{due.minute:02d}"},
                      target="office"),
    ])
    assert days_for(ctrl.conflicts(), "sunset", "midnight") == {0, 1}, \
        f"conflict not shown under both dot days: {ctrl.conflicts()}"


def test_conflict_detected_from_sunday_night_into_monday(ctrl, monkeypatch):
    freeze_date(monkeypatch, date(2026, 6, 15))          # Monday of this week
    write_profiles([make_profile("joe")])
    after = sunset_plus(ctrl, date(2026, 6, 21), 180)     # Sunday night -> Monday 00:10
    assert after.date() == date(2026, 6, 22)
    write_schedules([
        make_schedule(sid="sunday", name="Sunday sunset", days=[6],
                      time_obj={"kind": "sunset", "offset": 180}, target="office"),
        make_schedule(sid="monday", name="Monday midnight", days=[0],
                      time_obj={"kind": "clock", "time": f"{after.hour:02d}:{after.minute:02d}"},
                      target="office"),
    ])
    assert days_for(ctrl.conflicts(), "sunday", "monday") == {6, 0}, \
        f"Sunday-night to Monday conflict not detected: {ctrl.conflicts()}"
