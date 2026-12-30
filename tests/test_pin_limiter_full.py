"""Gap 9: when the PIN limiter table is full, refuse new entries with 429."""
from tests.conftest import http_client, make_profile, run, write_profiles


def test_full_limiter_refuses_new_entries_with_429(ctrl):
    write_profiles([make_profile("joe", "Joe", pin="1234"),
                    make_profile("bob", "Bob", pin="5678")])
    lim = ctrl.pin_limiter
    lim.max_entries = 3
    now = [1000.0]
    lim.clock = lambda: now[0]
    for i in range(3):
        for _ in range(5):
            lim.fail((f"blocked{i}", "10.0.0.2"))
    assert lim.retry_after(("blocked0", "10.0.0.2")) == 30
    assert len(lim._entries) == 3

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "bob", "pin": "0000"})
            assert r.status == 429, f"full limiter answered {r.status}, not 429"
            body = await r.json()
            assert 1 <= body["retry_after"] <= 30, body
            assert len(lim._entries) <= 3
            assert ("bob", "127.0.0.1") not in lim._entries
            # active blocks were not evicted to make room
            assert lim.retry_after(("blocked0", "10.0.0.2")) == 30
    run(go())
