"""Phase 4.3: login required for data; small public picker endpoint; no hardware addresses."""
from tests.conftest import http_client, make_profile, run, server, write_profiles


def setup_profiles():
    write_profiles(
        [make_profile("joe", "Joe", pin="1234", presets=[{
            "id": "p1", "name": "Evening", "guest_visible": True, "bulbs": {}}]),
         make_profile("guest", "Guest", restricted=True)],
        guest_access={"allow_all": True, "bulbs": [], "groups": []})


async def tok(http, profile="joe", pin="1234"):
    body = {"profile": profile}
    if pin:
        body["pin"] = pin
    r = await http.post("/api/unlock", json=body)
    return {"X-Lampyrid-Token": (await r.json())["token"]}


def test_public_endpoint_has_only_picker_fields(ctrl):
    setup_profiles()

    async def go():
        async with http_client(ctrl) as http:
            r = await http.get("/api/public")
            assert r.status == 200
            body = await r.json()
            assert set(body) <= {"ok", "profiles"}
            ids = {p["id"] for p in body["profiles"]}
            assert ids == {"joe", "guest"}
            for p in body["profiles"]:
                assert set(p) == {"id", "name", "color", "requires_pin", "restricted"}
                assert "pin_hash" not in p and "pin_salt" not in p and "presets" not in p
            assert "bulbs" not in body and "schedules" not in body
    run(go())


def test_data_endpoints_require_login(ctrl):
    setup_profiles()

    async def go():
        async with http_client(ctrl) as http:
            for path in ("/api/state", "/api/schedules", "/api/colors"):
                r = await http.get(path)
                assert r.status == 401, f"{path} answered {r.status} without login"
    run(go())


def test_guest_cannot_read_schedules(ctrl):
    setup_profiles()

    async def go():
        async with http_client(ctrl) as http:
            gh = await tok(http, "guest", None)
            fh = await tok(http)
            r = await http.get("/api/schedules", headers=gh)
            assert r.status == 403, f"guest got schedules: {r.status}"
            r = await http.get("/api/schedules", headers=fh)
            assert r.status == 200
            r = await http.get("/api/state", headers=gh)
            assert r.status == 200, "guest cannot load bulbs"
            r = await http.get("/api/colors", headers=gh)
            assert r.status == 200
    run(go())


def test_hardware_addresses_removed_from_state(ctrl):
    setup_profiles()

    async def go():
        async with http_client(ctrl) as http:
            headers = await tok(http)
            r = await http.get("/api/state", headers=headers)
            assert r.status == 200
            raw = await r.text()
            body = await r.json()
            for b in body["bulbs"]:
                assert "address" not in b and "ble_address" not in b, b
            assert "AA:BB:CC:DD:EE:01" not in raw
            assert "AA:BB:CC:DD:EE:02" not in raw
    run(go())


def test_every_api_route_requires_login_unless_public(ctrl):
    setup_profiles()
    public = {"/api/unlock", "/api/public"}

    async def go():
        app = server.make_app(ctrl)
        api_routes = sorted({r.resource.canonical for r in app.router.routes()
                             if r.resource and r.resource.canonical.startswith("/api/")})
        assert api_routes, "no API routes found"
        async with http_client(ctrl) as http:
            for path in api_routes:
                if path in public:
                    continue
                r = await http.get(path)
                if r.status == 405:
                    r = await http.post(path, json={})
                assert r.status == 401, f"{path} is reachable without login ({r.status})"
    run(go())
