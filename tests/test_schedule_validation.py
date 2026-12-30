"""Item 2.6: reject bad schedule times and out-of-range solar offsets."""
from tests.conftest import http_client, make_profile, run, server, write_profiles


def admin_profiles():
    write_profiles([make_profile("joe", "Joe", pin="1234")])


async def unlock(http):
    r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
    return {"X-Lampyrid-Token": (await r.json())["token"]}


def sched_body(time_obj):
    return {"name": "t", "days": [0], "time": time_obj, "target": "office",
            "action": {"kind": "off"}}


def test_invalid_clock_times_rejected(ctrl):
    admin_profiles()

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            for bad in ("99:99", "24:00", "12:60", "9", "ab:cd", "-1:00", "12:5", ""):
                r = await http.post("/api/schedules/save", headers=headers,
                                    json=sched_body({"kind": "clock", "time": bad}))
                assert r.status == 400, f"time {bad!r} was accepted: {r.status}"
            assert ctrl.schedules == []
    run(go())


def test_valid_clock_time_accepted(ctrl):
    admin_profiles()

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            for ok in ("00:00", "09:05", "23:59"):
                r = await http.post("/api/schedules/save", headers=headers,
                                    json=sched_body({"kind": "clock", "time": ok}))
                assert r.status == 200, (ok, r.status, await r.text())
    run(go())


def test_solar_offset_out_of_range_rejected(ctrl):
    admin_profiles()

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            for bad in (181, -181, 999):
                r = await http.post("/api/schedules/save", headers=headers,
                                    json=sched_body({"kind": "sunset", "offset": bad}))
                assert r.status == 400, f"offset {bad} was accepted"
            assert ctrl.schedules == []
    run(go())


def test_solar_offset_boundaries_accepted(ctrl):
    admin_profiles()

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            for ok in (-180, 0, 180):
                r = await http.post("/api/schedules/save", headers=headers,
                                    json=sched_body({"kind": "sunrise", "offset": ok}))
                assert r.status == 200, (ok, r.status, await r.text())
    run(go())
