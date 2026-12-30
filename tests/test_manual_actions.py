"""Gap 5: manual preset apply and 'run now' count as manual changes for retries."""
from datetime import datetime

from tests.conftest import (freeze_clock, http_client, make_profile, make_schedule,
                            run, write_profiles, write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)   # a Monday


def off_count(fake):
    return len([c for c in fake.calls if c["action"] == "off"])


async def admin_headers(http):
    r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
    return {"X-Lampyrid-Token": (await r.json())["token"]}


PRESET = {"id": "p1", "name": "On", "guest_visible": False,
          "bulbs": {"office": {"on": True, "brightness": 60, "temp": 40,
                               "mode": "white", "rgb": None}}}


def test_manual_preset_apply_counts_as_manual_change(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe", "Joe", pin="1234", presets=[PRESET])])
    write_schedules([make_schedule(sid="s1", target="office",
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    fake.fail_next = 2

    async def go():
        await ctrl.scheduler_tick()
        assert off_count(fake) == 0
        async with http_client(ctrl) as http:
            headers = await admin_headers(http)
            r = await http.post("/api/presets/apply", headers=headers, json={"id": "p1"})
            assert r.status == 200
        await ctrl.scheduler_tick()
        assert off_count(fake) == 0, \
            f"retry overrode a manually applied preset: {fake.calls}"
        assert ctrl.state["office"]["on"] is True
    run(go())


def test_run_now_counts_as_manual_change(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe", "Joe", pin="1234")])
    write_schedules([make_schedule(sid="s1", target="office",
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    fake.fail_next = 2

    async def go():
        await ctrl.scheduler_tick()
        assert off_count(fake) == 0
        async with http_client(ctrl) as http:
            headers = await admin_headers(http)
            r = await http.post("/api/schedules/run", headers=headers, json={"id": "s1"})
            assert r.status == 200
        assert off_count(fake) == 1
        await ctrl.scheduler_tick()
        assert off_count(fake) == 1, \
            f"scheduler retried a schedule that was just run by hand: {fake.calls}"
    run(go())
