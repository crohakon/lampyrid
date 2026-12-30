"""Item 2.1: sunset/sunrise offsets that cross midnight."""
from datetime import date, datetime, timedelta
from pathlib import Path

from astral.sun import sun as astral_sun

from tests.conftest import (ROOT, freeze_clock, freeze_date, http_client,
                            make_profile, make_schedule, run, server,
                            write_profiles, write_schedules)


def sunset_plus(ctrl, d, offset):
    s = astral_sun(ctrl.loc.observer, date=d, tzinfo=ctrl.tz)
    return s["sunset"] + timedelta(minutes=offset)


def test_resolve_time_returns_full_datetime_across_midnight(ctrl):
    sc = make_schedule(time_obj={"kind": "sunset", "offset": 180})
    d = date(2026, 6, 15)
    got = ctrl.resolve_time(sc, d)
    expected = sunset_plus(ctrl, d, 180)
    assert isinstance(got, datetime), f"expected a full datetime, got {got!r}"
    assert got == expected
    assert got.date() == date(2026, 6, 16)
    assert (got.hour, got.minute) == (expected.hour, expected.minute)


def test_clock_resolve_time_is_full_datetime(ctrl):
    sc = make_schedule(time_obj={"kind": "clock", "time": "23:58"})
    got = ctrl.resolve_time(sc, date(2026, 6, 15))
    assert got == datetime(2026, 6, 15, 23, 58, tzinfo=ctrl.tz)


def test_scheduler_catches_up_yesterdays_2358_schedule_after_midnight(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="late", target="office", days=[6],   # Sunday
                                   time_obj={"kind": "clock", "time": "23:58"})])
    freeze_clock(monkeypatch, datetime(2026, 6, 15, 0, 1, 0, tzinfo=ctrl.tz))  # Monday 12:01 AM

    async def go():
        await ctrl.scheduler_tick()
        assert ("off", 1, None) in fake.actions(), \
            f"yesterday's 23:58 schedule was not caught up: {fake.calls}"
    run(go())


def test_scheduler_fires_sunset_offset_after_midnight_next_day(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="late", target="office", days=[0],   # Monday
                                   time_obj={"kind": "sunset", "offset": 180})])
    due = sunset_plus(ctrl, date(2026, 6, 15), 180)            # Tuesday 00:10
    freeze_clock(monkeypatch, due + timedelta(seconds=30))

    async def go():
        await ctrl.scheduler_tick()
        assert ("off", 1, None) in fake.actions(), \
            f"sunset+180 schedule due next day did not fire: {fake.calls}"
    run(go())


def test_conflicts_compare_full_datetimes(ctrl, monkeypatch):
    freeze_date(monkeypatch, date(2026, 6, 15))          # Monday -> week starts June 15
    write_profiles([make_profile("joe")])
    write_schedules([
        make_schedule(sid="sunset_off", name="Sunset off", days=[0],   # Monday
                      time_obj={"kind": "sunset", "offset": 180}, target="office"),
        make_schedule(sid="midnight_off", name="Later off", days=[1],  # Tuesday
                      time_obj={"kind": "clock", "time": "00:10"}, target="office"),
    ])
    conflicts = ctrl.conflicts()
    pairs = {(c["a"]["id"], c["b"]["id"]) for c in conflicts} | \
            {(c["b"]["id"], c["a"]["id"]) for c in conflicts}
    assert ("sunset_off", "midnight_off") in pairs, f"next-day conflict not detected: {conflicts}"


def test_api_resolved_marks_next_day(ctrl, monkeypatch):
    freeze_date(monkeypatch, date(2026, 6, 15))
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="late", days=[0],
                                   time_obj={"kind": "sunset", "offset": 180})])
    due = sunset_plus(ctrl, date(2026, 6, 15), 180)

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            r = await http.get("/api/schedules", headers=headers)
            body = await r.json()
            entry = body["resolved"]["late"][0]
            assert entry is not None
            assert entry["next_day"] is True
            assert entry["minutes"] == due.hour * 60 + due.minute
    run(go())


def test_timeline_shows_next_day_label():
    html = (Path(ROOT) / "web" / "static" / "index.html").read_text()
    assert "next day" in html
