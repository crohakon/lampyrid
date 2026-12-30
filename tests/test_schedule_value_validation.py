"""Gap 7: 3.1 value checks apply to schedule saves; bad stored schedules are invalid, not retried."""
import json
import logging
from datetime import datetime

from tests.conftest import (fired_key, freeze_clock, http_client, make_profile,
                            make_schedule, run, server, write_profiles,
                            write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)


async def admin_headers(http):
    r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
    return {"X-Lampyrid-Token": (await r.json())["token"]}


def body(action):
    return {"name": "t", "days": [0], "time": {"kind": "clock", "time": "10:00"},
            "target": "office", "action": action}


def test_schedule_save_rejects_bad_action_values(ctrl):
    write_profiles([make_profile("joe", "Joe", pin="1234")])
    bad_actions = [
        {"kind": "on", "brightness": 9999},
        {"kind": "on", "brightness": -1},
        {"kind": "on", "brightness": 30.5},
        {"kind": "on", "brightness": ""},
        {"kind": "on", "temp": 101},
        {"kind": "on", "temp": -1},
        {"kind": "on", "temp": "50"},
        {"kind": "on", "mode": "color", "rgb": [1, 2]},
        {"kind": "on", "mode": "color", "rgb": [1, 2, 256]},
        {"kind": "on", "mode": "color", "rgb": "red"},
    ]

    async def go():
        async with http_client(ctrl) as http:
            headers = await admin_headers(http)
            for act in bad_actions:
                r = await http.post("/api/schedules/save", headers=headers,
                                    json=body(act))
                assert r.status == 400, f"action {act!r} accepted: {r.status}"
            assert ctrl.schedules == []
            for ok in ({"kind": "on", "brightness": 0},
                       {"kind": "on", "brightness": 100, "temp": 100},
                       {"kind": "on", "mode": "color", "rgb": [0, 0, 0]},
                       {"kind": "on", "mode": "color", "rgb": [255, 255, 255]}):
                r = await http.post("/api/schedules/save", headers=headers, json=body(ok))
                assert r.status == 200, (ok, r.status, await r.text())
    run(go())


def test_bad_stored_schedule_marked_invalid_and_not_retried(ctrl, fake, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="lampyrid")
    write_profiles([make_profile("joe")])
    bad = make_schedule(sid="badmin", target="office",
                        time_obj={"kind": "clock", "time": "10:00"},
                        action={"kind": "on", "brightness": 9999, "mode": "white", "temp": 50})
    write_schedules([bad])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))

    async def go():
        await ctrl.scheduler_tick()
        await ctrl.scheduler_tick()
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            r = await http.get("/api/schedules", headers=headers)
            data = await r.json()
            by_id = {s["id"]: s for s in data["schedules"]}
            assert by_id["badmin"].get("invalid"), "bad stored schedule not marked invalid"
            assert data["resolved"]["badmin"] == [None] * 7
    run(go())
    assert fake.calls == [], f"invalid stored schedule was executed: {fake.calls}"
    assert ctrl._failed_retries == {}, "invalid stored schedule was queued for retry"
    assert fired_key(ctrl, "badmin") is None
