"""Item 3.7: a non-text PIN or profile name returns 400, not 500."""
from tests.conftest import http_client, make_profile, run, write_profiles


def test_non_text_pin_or_profile_returns_400(ctrl):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            for body in ({"profile": "joe", "pin": 1234},
                         {"profile": "joe", "pin": ["1", "2", "3", "4"]},
                         {"profile": "joe", "pin": {"v": "1234"}},
                         {"profile": "joe", "pin": True},
                         {"profile": 123, "pin": "1234"},
                         {"profile": None, "pin": "1234"},
                         {"profile": ["joe"], "pin": "1234"}):
                r = await http.post("/api/unlock", json=body)
                assert r.status == 400, f"{body!r} returned {r.status}"
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            assert r.status == 200
    run(go())


def test_non_object_or_malformed_body_returns_400(ctrl):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json=[1, 2])
            assert r.status == 400, f"list body returned {r.status}"
            r = await http.post("/api/unlock", data=b"{not json",
                                headers={"Content-Type": "application/json"})
            assert r.status == 400, f"malformed JSON returned {r.status}"
    run(go())
