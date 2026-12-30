"""Phase 4.2: changing a PIN requires the current PIN, with the unlock guess limit."""
from pathlib import Path

from tests.conftest import ROOT, http_client, make_profile, run, write_profiles


async def token_for(http, pin="1234"):
    r = await http.post("/api/unlock", json={"profile": "joe", "pin": pin})
    return {"X-Lampyrid-Token": (await r.json())["token"]}


def test_change_pin_requires_and_verifies_current_pin(ctrl):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            headers = await token_for(http)
            r = await http.post("/api/profile/pin", headers=headers,
                                json={"new_pin": "5678"})
            assert r.status == 400, "PIN changed without a current PIN"
            r = await http.post("/api/profile/pin", headers=headers,
                                json={"current_pin": "0000", "new_pin": "5678"})
            assert r.status == 403
            r = await http.post("/api/profile/pin", headers=headers,
                                json={"current_pin": "1234", "new_pin": "5678"})
            assert r.status == 200
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            assert r.status == 403
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "5678"})
            assert r.status == 200
    run(go())


def test_wrong_current_pin_uses_the_unlock_guess_limit(ctrl):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            headers = await token_for(http)
            for _ in range(5):
                r = await http.post("/api/profile/pin", headers=headers,
                                    json={"current_pin": "0000", "new_pin": "5678"})
                assert r.status == 403
            r = await http.post("/api/profile/pin", headers=headers,
                                json={"current_pin": "0000", "new_pin": "5678"})
            assert r.status == 429
            body = await r.json()
            assert 1 <= body["retry_after"] <= 30
            r = await http.post("/api/profile/pin", headers=headers,
                                json={"current_pin": "1234", "new_pin": "5678"})
            assert r.status == 429, "correct current PIN accepted while blocked"
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            assert r.status == 429, "guess limit not shared with unlocking"
    run(go())


def test_change_pin_screen_asks_for_current_pin():
    html = (Path(ROOT) / "web" / "static" / "index.html").read_text()
    assert "current_pin" in html
    assert "Current PIN" in html
