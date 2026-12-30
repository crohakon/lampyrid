"""Gap 6: one invalid stored schedule must not break the rest or the schedules page."""
import json
from datetime import datetime
from pathlib import Path

from tests.conftest import (ROOT, freeze_clock, http_client, make_profile,
                            make_schedule, run, write_profiles, write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)   # a Monday


BAD = {"id": "bad", "name": "Broken", "owner": "joe", "enabled": True,
       "days": [0], "time": {"kind": "clock", "time": "99:99"},
       "target": "office", "action": {"kind": "off"}, "ramp_minutes": 0}


def write_both():
    write_schedules([BAD, make_schedule(sid="good", target="office",
                                        time_obj={"kind": "clock", "time": "10:00"},
                                        action={"kind": "off"})])


async def admin_headers(http):
    r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
    return {"X-Lampyrid-Token": (await r.json())["token"]}


def test_invalid_stored_schedule_does_not_stop_others(ctrl, fake, monkeypatch):
    write_profiles([make_profile("joe")])
    write_both()
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))

    async def go():
        await ctrl.scheduler_tick()
        assert ("off", 1, None) in fake.actions(), \
            f"valid schedule was blocked by an invalid one: {fake.calls}"
    run(go())


def test_schedules_api_survives_invalid_schedule(ctrl):
    write_profiles([make_profile("joe")])
    write_both()

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            r = await http.get("/api/schedules", headers=headers)
            assert r.status == 200
            body = await r.json()
            by_id = {s["id"]: s for s in body["schedules"]}
            assert set(by_id) == {"bad", "good"}
            assert by_id["bad"].get("invalid"), "invalid schedule is not marked as invalid"
            assert not by_id["good"].get("invalid")
            assert body["resolved"]["bad"] == [None] * 7
    run(go())


def test_invalid_schedule_can_be_edited(ctrl):
    write_profiles([make_profile("joe")])
    write_both()

    async def go():
        async with http_client(ctrl) as http:
            headers = await admin_headers(http)
            r = await http.post("/api/schedules/save", headers=headers, json={
                "id": "bad", "name": "Fixed", "days": [0],
                "time": {"kind": "clock", "time": "10:15"}, "target": "office",
                "action": {"kind": "off"}})
            assert r.status == 200, await r.text()
            r = await http.get("/api/schedules", headers=headers)
            by_id = {s["id"]: s for s in (await r.json())["schedules"]}
            assert not by_id["bad"].get("invalid")
            assert by_id["bad"]["name"] == "Fixed"
    run(go())


def test_invalid_schedule_can_be_deleted(ctrl):
    write_profiles([make_profile("joe")])
    write_both()

    async def go():
        async with http_client(ctrl) as http:
            headers = await admin_headers(http)
            r = await http.post("/api/schedules/delete", headers=headers,
                                json={"id": "bad"})
            assert r.status == 200
            r = await http.get("/api/schedules", headers=headers)
            ids = {s["id"] for s in (await r.json())["schedules"]}
            assert ids == {"good"}
    run(go())


def test_schedule_list_marks_invalid():
    html = (Path(ROOT) / "web" / "static" / "index.html").read_text()
    assert "sc.invalid" in html, "schedule list does not show invalid schedules"
