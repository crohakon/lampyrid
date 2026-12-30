"""Review R2: changing/removing a profile's PIN or restriction outside the app ends its sessions."""
from tests.conftest import http_client, make_profile, run, write_profiles


def profiles_joe(**kw):
    return [make_profile("joe", "Joe", pin="1234", **kw)]


async def login(http, pid="joe", pin="1234"):
    body = {"profile": pid}
    if pin is not None:
        body["pin"] = pin
    r = await http.post("/api/unlock", json=body)
    return {"X-Lampyrid-Token": (await r.json())["token"]}


def test_external_pin_change_invalidates_session(ctrl):
    write_profiles(profiles_joe())

    async def go():
        async with http_client(ctrl) as http:
            headers = await login(http)
            r = await http.get("/api/state", headers=headers)
            assert r.status == 200
            write_profiles([make_profile("joe", "Joe", pin="5678")])   # changed outside app
            r = await http.get("/api/state", headers=headers)
            assert r.status == 401, "session survived an external PIN change"
    run(go())


def test_external_pin_removal_invalidates_session(ctrl):
    write_profiles(profiles_joe())

    async def go():
        async with http_client(ctrl) as http:
            headers = await login(http)
            assert (await http.get("/api/state", headers=headers)).status == 200
            write_profiles([make_profile("joe", "Joe", restricted=True)])  # PIN removed externally
            r = await http.get("/api/state", headers=headers)
            assert r.status == 401, "session survived external PIN removal"
    run(go())


def test_external_restriction_change_invalidates_session(ctrl):
    write_profiles(profiles_joe())

    async def go():
        async with http_client(ctrl) as http:
            headers = await login(http)
            write_profiles([make_profile("joe", "Joe", pin="1234", restricted=True)])
            r = await http.get("/api/state", headers=headers)
            assert r.status == 401, "session survived an external restriction change"
    run(go())


def test_external_profile_removal_invalidates_session(ctrl):
    write_profiles(profiles_joe())

    async def go():
        async with http_client(ctrl) as http:
            headers = await login(http)
            write_profiles([make_profile("guest", "Guest", restricted=True)])
            r = await http.get("/api/state", headers=headers)
            assert r.status == 401, "session survived profile removal"
    run(go())


def test_guest_session_dies_when_pin_added_externally(ctrl):
    write_profiles([make_profile("guest", "Guest", restricted=True)])

    async def go():
        async with http_client(ctrl) as http:
            headers = await login(http, "guest", None)
            assert (await http.get("/api/state", headers=headers)).status == 200
            write_profiles([make_profile("guest", "Guest", pin="1234", restricted=True)])
            r = await http.get("/api/state", headers=headers)
            assert r.status == 401, "guest session survived an external PIN being added"
    run(go())


def test_in_app_pin_change_keeps_current_session_and_ends_others(ctrl):
    write_profiles(profiles_joe())

    async def go():
        async with http_client(ctrl) as http:
            a = await login(http)
            b = await login(http)
            r = await http.post("/api/profile/pin", headers=a,
                                json={"current_pin": "1234", "new_pin": "5678"})
            assert r.status == 200
            assert (await http.get("/api/state", headers=a)).status == 200
            assert (await http.get("/api/state", headers=b)).status == 401
    run(go())
