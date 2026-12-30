"""Every API route is tested with no login, guest login and full login; new routes must be covered."""
from tests.conftest import http_client, make_profile, run, server, write_profiles

# route -> kind: "public" (no login needed), "guest_ok" (guest may use), "admin" (guest 403)
ROUTES = {
    "/api/public": "public",
    "/api/unlock": "public",
    "/api/state": "guest_ok",
    "/api/command": "guest_ok",
    "/api/presets": "guest_ok",
    "/api/presets/apply": "guest_ok",
    "/api/colors": "guest_ok",
    "/api/presets/save": "admin",
    "/api/presets/delete": "admin",
    "/api/colors/save": "admin",
    "/api/colors/delete": "admin",
    "/api/layout/save": "admin",
    "/api/guest_access": "admin",
    "/api/profile/pin": "admin",
    "/api/schedules": "admin",
    "/api/schedules/save": "admin",
    "/api/schedules/delete": "admin",
    "/api/schedules/toggle": "admin",
    "/api/schedules/run": "admin",
}


def setup():
    write_profiles(
        [make_profile("joe", "Joe", pin="1234"),
         make_profile("guest", "Guest", restricted=True)],
        guest_access={"allow_all": True, "bulbs": [], "groups": []})


def api_routes(ctrl):
    app = server.make_app(ctrl)
    out = {}
    for r in app.router.routes():
        if not r.resource or not r.resource.canonical.startswith("/api/"):
            continue
        method = r.method if r.method != "*" else "GET"
        out[r.resource.canonical] = method
    return out


def test_every_api_route_has_access_matrix_coverage(ctrl):
    setup()
    actual = set(api_routes(ctrl))
    unknown = sorted(actual - set(ROUTES))
    assert not unknown, f"new API route(s) without access-matrix coverage: {unknown}"
    missing = sorted(set(ROUTES) - actual)
    assert not missing, f"matrix lists routes that no longer exist: {missing}"


async def call(http, method, path, headers=None):
    if method == "GET":
        r = await http.get(path, headers=headers)
    else:
        r = await http.post(path, headers=headers, json={})
    if r.status == 405:
        r = await http.post(path, headers=headers, json={}) if method == "GET" \
            else await http.get(path, headers=headers)
    return r


def test_three_cases_no_login_guest_full(ctrl):
    setup()

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            full = {"X-Lampyrid-Token": (await r.json())["token"]}
            r = await http.post("/api/unlock", json={"profile": "guest"})
            guest = {"X-Lampyrid-Token": (await r.json())["token"]}
            for path, method in api_routes(ctrl).items():
                kind = ROUTES[path]

                r = await call(http, method, path)            # no login
                if kind == "public":
                    assert r.status != 401, f"{path}: no-login got 401 but is public"
                else:
                    assert r.status == 401, f"{path}: no-login got {r.status}, expected 401"

                r = await call(http, method, path, headers=guest)   # guest login
                if kind == "admin":
                    assert r.status == 403, f"{path}: guest got {r.status}, expected 403"
                else:
                    assert r.status not in (401, 403), \
                        f"{path}: guest refused with {r.status} but guest is allowed"

                r = await call(http, method, path, headers=full)    # full login
                assert r.status not in (401, 403), \
                    f"{path}: full login refused with {r.status}"
    run(go())
