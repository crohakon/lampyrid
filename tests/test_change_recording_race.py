"""Review R1: accepted commands are noted before waiting for the lock; resume/retry re-check after it."""
import asyncio
import json
from datetime import datetime

from tests.conftest import (configure, freeze_clock, http_client, make_profile,
                            make_schedule, run, server, write_profiles, write_schedules)
from tests.test_fade_off import set_state


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)


def fast_sleep(monkeypatch):
    real = asyncio.sleep

    async def fake(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fake)
    return real


def slow_connect(c2, gate, entered):
    orig = c2._connect

    async def slow():
        entered.set()
        await gate.wait()
        await orig()

    c2._connect = slow


def test_manual_command_noted_before_waiting_for_lock(ctrl, fake):
    async def go():
        async with ctrl._lock:
            task = asyncio.create_task(ctrl.command("office", "on"))
            for _ in range(50):
                await asyncio.sleep(0.01)
            assert "office" in ctrl._last_change, \
                "manual command was not recorded while waiting for the lock"
        await asyncio.wait_for(task, 2)
    run(go())


def test_preset_apply_noted_before_waiting_for_lock(ctrl, fake):
    write_profiles([make_profile("joe", "Joe", pin="1234", presets=[{
        "id": "p1", "name": "On", "guest_visible": False,
        "bulbs": {"office": {"on": True, "brightness": 60, "temp": 40,
                             "mode": "white", "rgb": None}}}])])

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            async with ctrl._lock:
                task = asyncio.create_task(http.post("/api/presets/apply", headers=headers,
                                                     json={"id": "p1"}))
                for _ in range(50):
                    await asyncio.sleep(0.01)
                assert "office" in ctrl._last_change, \
                    "manual preset apply was not recorded while waiting for the lock"
            r = await asyncio.wait_for(task, 2)
            assert r.status == 200
    run(go())


def test_run_now_noted_before_waiting_for_lock(ctrl, fake):
    write_profiles([make_profile("joe", "Joe", pin="1234")])
    write_schedules([make_schedule(sid="s1", target="office",
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            async with ctrl._lock:
                task = asyncio.create_task(http.post("/api/schedules/run", headers=headers,
                                                     json={"id": "s1"}))
                for _ in range(50):
                    await asyncio.sleep(0.01)
                assert "office" in ctrl._last_change, \
                    "run-now was not recorded while waiting for the lock"
            r = await asyncio.wait_for(task, 2)
            assert r.status == 200
    run(go())


def test_tap_on_while_connecting_wins_over_resumed_off(ctrl, fake, monkeypatch):
    real = fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 1)
    ctrl.saved_brightness["office"] = 80
    ctrl._save_saved_brightness()
    ctrl._save_state()
    freeze_clock(monkeypatch, dt(ctrl, 12, 10, 0))
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps(
        {"office": dt(ctrl, 12, 9, 0).isoformat()}))
    c2 = configure()
    fake.clear()
    fake.install(c2)
    gate, entered = asyncio.Event(), asyncio.Event()
    slow_connect(c2, gate, entered)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()                      # startup connection in progress, lock held
        res = asyncio.create_task(c2.resume_fades())
        for _ in range(50):
            await real(0.005)
        cmd = asyncio.create_task(c2.command("office", "on"))
        for _ in range(50):
            await real(0.005)
        assert "office" in c2._last_change, "tap On not recorded while the connect was slow"
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, res, cmd), timeout=3)
        assert ("off", 1, None) not in fake.actions(), \
            f"resumed off was sent after the newer On: {fake.calls}"
        assert c2.state["office"]["on"] is True
        assert not c2.ramps
        assert "office" not in c2._fade_ends
    run(go())


def test_tap_on_second_bulb_while_connecting_wins_over_resumed_fade(ctrl, fake, monkeypatch):
    real = fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    set_state(ctrl, "office", True, 1)
    set_state(ctrl, "hallway", True, 50)
    ctrl.saved_brightness["hallway"] = 90
    ctrl._save_saved_brightness()
    ctrl._save_state()
    freeze_clock(monkeypatch, dt(ctrl, 12, 0, 0))
    (server.CONF_DIR / "fade_state.json").write_text(json.dumps({
        "office": dt(ctrl, 11, 59, 0).isoformat(),     # off due (ended 60 s ago)
        "hallway": dt(ctrl, 12, 0, 10).isoformat(),    # 10 s left: continue fading
    }))
    c2 = configure()
    fake.clear()
    fake.install(c2)
    gate, entered = asyncio.Event(), asyncio.Event()
    slow_connect(c2, gate, entered)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        res = asyncio.create_task(c2.resume_fades())
        for _ in range(50):
            await real(0.005)
        cmd = asyncio.create_task(c2.command("hallway", "on"))   # tap On for second bulb
        for _ in range(50):
            await real(0.005)
        assert "hallway" in c2._last_change
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, res, cmd), timeout=3)
        for _ in range(100):
            await real(0.005)
        assert c2.state["hallway"]["on"] is True
        assert not c2.ramps, f"a fade is still running: {c2.ramps}"
        assert ("bright", 2, 50) not in fake.actions() and \
            ("off", 2, None) not in fake.actions(), \
            f"resumed fade kept commanding the tapped bulb: {fake.calls}"
    run(go())


def test_final_off_retry_rechecks_after_lock_and_skips(ctrl, fake, monkeypatch):
    real = asyncio.sleep
    gate = asyncio.Event()
    waits = {"n": 0}

    async def sleep(delay):
        if delay >= 4.0:
            waits["n"] += 1
            await gate.wait()
            gate.clear()
        else:
            await real(0)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    set_state(ctrl, "office", True, 80)
    fake.fail_actions = {"off"}

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        for _ in range(2000):
            if waits["n"]:
                break
            await real(0.001)
        assert waits["n"], "retry never started"
        fake.fail_actions = set()
        async with ctrl._lock:                    # lock busy when the retry wakes
            gate.set()
            for _ in range(50):
                await real(0.005)
            cmd = asyncio.create_task(ctrl.command("office", "on"))
            for _ in range(50):
                await real(0.005)
            assert "office" in ctrl._last_change
        await asyncio.wait_for(asyncio.gather(*list(ctrl.ramps.values()), cmd), timeout=3)
        assert ("off", 1, None) not in fake.actions(), \
            f"retry sent off after the newer On: {fake.calls}"
        assert ctrl.state["office"]["on"] is True
    run(go())
