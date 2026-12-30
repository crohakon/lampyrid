"""Gap C: a full limiter refuses an untracked client with 429 before checking the PIN."""
from tests.conftest import http_client, make_profile, run, server, write_profiles


def test_full_limiter_refuses_before_checking_correct_pin(ctrl, monkeypatch):
    write_profiles([make_profile("bob", "Bob", pin="5678")])
    lim = ctrl.pin_limiter
    lim.max_entries = 2
    now = [1000.0]
    lim.clock = lambda: now[0]
    for i in range(2):
        for _ in range(5):
            lim.fail((f"blocked{i}", "10.0.0.2"))
    assert len(lim._entries) == 2
    hashed = []
    real = server._hash_pin

    def spy(pin, salt):
        hashed.append(pin)
        return real(pin, salt)

    monkeypatch.setattr(server, "_hash_pin", spy)

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "bob", "pin": "5678"})
            assert r.status == 429, f"full limiter checked the PIN and answered {r.status}"
            body = await r.json()
            assert "token" not in body or not body.get("token")
            assert 1 <= body["retry_after"] <= 30
            assert hashed == [], "PIN was hashed although the limiter table was full"
            assert ("bob", "127.0.0.1") not in lim._entries
            assert len(lim._entries) == 2
    run(go())
