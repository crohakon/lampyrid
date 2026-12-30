"""Gap C: unknown profile names must not evict real (or active-blocked) limiter entries."""
from tests.conftest import http_client, make_profile, run, write_profiles


def pin_profiles():
    write_profiles([make_profile("joe", "Joe", pin="1234")])


def test_unknown_profile_requests_do_not_evict_real_block(ctrl):
    pin_profiles()

    async def go():
        async with http_client(ctrl) as http:
            for _ in range(5):
                r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
                assert r.status == 403
            # flood with unknown profile ids from the same client address
            for i in range(ctrl.pin_limiter.max_entries + 100):
                r = await http.post("/api/unlock", json={"profile": f"ghost{i}", "pin": "0000"})
                assert r.status == 403
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            assert r.status == 429, "real profile's block was evicted by unknown profile names"
            assert not [k for k in ctrl.pin_limiter._entries if str(k[0]).startswith("ghost")]
    run(go())


def test_active_block_survives_table_fill(ctrl):
    limiter = ctrl.pin_limiter
    now = [1000.0]
    limiter.clock = lambda: now[0]
    real_key = ("joe", "192.168.1.9")
    for _ in range(5):
        limiter.fail(real_key)
    assert limiter.retry_after(real_key) == 30
    for i in range(limiter.max_entries + 500):
        limiter.fail((f"other{i}", "192.168.1.8"))
    assert limiter.retry_after(real_key) == 30, "active block was evicted while the table filled"
    assert len(limiter._entries) <= limiter.max_entries
