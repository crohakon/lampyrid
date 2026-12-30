"""Item 3.1: commands are validated before any Bluetooth use or state change."""
from tests.conftest import http_client, make_profile, run, server, write_profiles


async def unlock(http, pid="joe", pin="1234"):
    body = {"profile": pid}
    if pin is not None:
        body["pin"] = pin
    r = await http.post("/api/unlock", json=body)
    return {"X-Lampyrid-Token": (await r.json())["token"]}


def profiles_guest():
    write_profiles(
        [make_profile("joe", "Joe", pin="1234"),
         make_profile("guest", "Guest", restricted=True)],
        guest_access={"allow_all": False, "bulbs": ["hallway"], "groups": []})


def state_bytes():
    return server.STATE_FILE.read_bytes() if server.STATE_FILE.exists() else None


def test_blank_brightness_rejected_without_touching_ble(ctrl, fake):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            before_state = dict(ctrl.state["office"])
            r = await http.post("/api/command", headers=headers,
                                json={"bulb": "office", "action": "bright", "value": ""})
            assert r.status == 400
            assert fake.calls == [], f"BLE command sent for invalid value: {fake.calls}"
            assert fake.connect_count == 0, "Bluetooth connection attempted for invalid value"
            assert ctrl.state["office"] == before_state
            assert state_bytes() is None
    run(go())


def test_invalid_brightness_values_rejected(ctrl, fake):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            for bad in (9999, -1, 101, 30.5, "50", True, None, [50]):
                r = await http.post("/api/command", headers=headers,
                                    json={"bulb": "office", "action": "bright", "value": bad})
                assert r.status == 400, f"brightness {bad!r} accepted"
            assert fake.calls == [] and fake.connect_count == 0
    run(go())


def test_brightness_boundaries_accepted(ctrl, fake):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            for ok in (0, 100):
                r = await http.post("/api/command", headers=headers,
                                    json={"bulb": "office", "action": "bright", "value": ok})
                assert r.status == 200, (ok, r.status, await r.text())
    run(go())


def test_invalid_temp_values_rejected(ctrl, fake):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            for bad in (101, -1, "", 12.5, None, "50"):
                r = await http.post("/api/command", headers=headers,
                                    json={"bulb": "office", "action": "temp", "value": bad})
                assert r.status == 400, f"temp {bad!r} accepted"
            for ok in (0, 100):
                r = await http.post("/api/command", headers=headers,
                                    json={"bulb": "office", "action": "temp", "value": ok})
                assert r.status == 200
    run(go())


def test_invalid_colour_values_rejected(ctrl, fake):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            for bad in ([1, 2], [1, 2, 3, 4], [1, 2, 256], [-1, 0, 0], ["a", 0, 0],
                        "red", None, [1.5, 0, 0]):
                r = await http.post("/api/command", headers=headers,
                                    json={"bulb": "office", "action": "rgb", "value": bad})
                assert r.status == 400, f"rgb {bad!r} accepted"
            assert fake.calls == [] and fake.connect_count == 0
            for ok in ([0, 0, 0], [255, 255, 255]):
                r = await http.post("/api/command", headers=headers,
                                    json={"bulb": "office", "action": "rgb", "value": ok})
                assert r.status == 200
    run(go())


def test_unknown_bulb_and_action_rejected_with_400(ctrl, fake):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http)
            r = await http.post("/api/command", headers=headers,
                                json={"bulb": "ghost", "action": "on"})
            assert r.status == 400
            r = await http.post("/api/command", headers=headers,
                                json={"bulb": "office", "action": "explode"})
            assert r.status == 400
            assert fake.calls == [] and fake.connect_count == 0
    run(go())


def test_guest_blank_brightness_rejected_before_bluetooth(ctrl, fake):
    profiles_guest()

    async def go():
        async with http_client(ctrl) as http:
            headers = await unlock(http, "guest", None)
            r = await http.post("/api/command", headers=headers,
                                json={"bulb": "hallway", "action": "bright", "value": ""})
            assert r.status == 400
            assert fake.calls == [] and fake.connect_count == 0
    run(go())
