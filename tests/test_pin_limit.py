"""Item 1.4: PIN guess limiting."""
import asyncio
import threading
from pathlib import Path

from tests.conftest import (ROOT, http_client, make_profile, run, server,
                            write_profiles)


def pin_profiles():
    write_profiles([make_profile("joe", "Joe", pin="1234")])


def test_five_misses_block_with_429_and_seconds(ctrl):
    pin_profiles()

    async def go():
        async with http_client(ctrl) as http:
            for _ in range(5):
                r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
                assert r.status == 403
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
            assert r.status == 429
            body = await r.json()
            assert body["ok"] is False
            assert 1 <= body["retry_after"] <= 30, body
            assert "Retry-After" in r.headers
    run(go())


def test_correct_pin_is_blocked_during_block(ctrl):
    pin_profiles()

    async def go():
        async with http_client(ctrl) as http:
            for _ in range(5):
                await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            assert r.status == 429
    run(go())


def test_block_doubles_with_further_misses_up_to_15_minutes(ctrl):
    pin_profiles()
    now = [1000.0]
    ctrl.pin_limiter.clock = lambda: now[0]

    async def go():
        async with http_client(ctrl) as http:
            expected = [30, 60, 120, 240, 480, 900, 900]
            for delay in expected:
                for _ in range(5 if now[0] == 1000.0 else 1):
                    r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
                    assert r.status == 403
                r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
                assert r.status == 429
                body = await r.json()
                assert body["retry_after"] == delay, (delay, body)
                now[0] += delay + 1
    run(go())


def test_success_resets_miss_count(ctrl):
    pin_profiles()

    async def go():
        async with http_client(ctrl) as http:
            for _ in range(4):
                r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
                assert r.status == 403
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            assert r.status == 200
            # a fresh run of misses starts at the bottom again
            for _ in range(5):
                r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
                assert r.status == 403
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
            assert r.status == 429
            assert (await r.json())["retry_after"] == 30
    run(go())


def test_parallel_requests_cannot_exceed_limit(ctrl):
    pin_profiles()

    async def go():
        async with http_client(ctrl) as http:
            async def guess():
                r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
                return r.status
            statuses = await asyncio.gather(*[guess() for _ in range(12)])
            assert statuses.count(403) == 5, statuses
            assert statuses.count(429) == 7, statuses
    run(go())


def test_pin_hash_runs_off_event_loop(ctrl, monkeypatch):
    pin_profiles()
    seen = []
    real = server._hash_pin

    def slow_hash(pin, salt):
        seen.append(threading.get_ident())
        return real(pin, salt)

    monkeypatch.setattr(server, "_hash_pin", slow_hash)
    main = threading.get_ident()
    ticks = []

    async def go():
        async with http_client(ctrl) as http:
            async def heartbeat():
                for _ in range(20):
                    ticks.append(1)
                    await asyncio.sleep(0.005)

            hb = asyncio.create_task(heartbeat())
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            await hb
            assert r.status == 200
    run(go())
    assert seen and seen[0] != main, "PIN hash ran on the event loop thread"
    assert len(ticks) == 20


def test_failure_table_bounded(ctrl):
    limiter = ctrl.pin_limiter
    now = [0.0]
    limiter.clock = lambda: now[0]
    for i in range(limiter.max_entries + 500):
        now[0] += 1
        limiter.fail((f"p{i}", "10.0.0.1"))
    assert len(limiter._entries) <= limiter.max_entries


def test_pin_screen_shows_retry_seconds():
    html = (Path(ROOT) / "web" / "static" / "index.html").read_text()
    assert "retry_after" in html, "PIN screen ignores retry_after"
    assert "Too many" in html, "PIN screen has no block message"
