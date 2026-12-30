"""Review: multi-bulb operations record acceptance and skip only bulbs changed by a newer command."""
import asyncio
from datetime import datetime

from tests.conftest import (configure, freeze_clock, http_client, make_profile,
                            make_schedule, run, server, write_groups, write_profiles,
                            write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)      # Monday


def setup(monkeypatch, **kw):
    real = asyncio.sleep

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    write_profiles([make_profile("joe")])
    write_groups({"groups": [{"id": "g1", "name": "Living",
                              "bulbs": ["office", "hallway"]}], "ungrouped": []})
    c2 = configure()
    c2.state["office"].update({"on": False, "brightness": 50})
    c2.state["hallway"].update({"on": False, "brightness": 50})
    c2._save_state()
    return c2, real


def slow_lock(c2):
    """Hold the BLE lock with a slow startup connect; returns (gate, entered)."""
    gate, entered = asyncio.Event(), asyncio.Event()
    orig = c2._connect

    async def slow():
        entered.set()
        await gate.wait()
        await orig()

    c2._connect = slow
    return gate, entered


def hallway_actions(fake):
    return [a for a in fake.actions() if a[1] == 2]


def test_group_command_newer_command_for_one_bulb_wins(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    fake.clear()
    fake.install(c2)
    gate, entered = slow_lock(c2)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        group = asyncio.create_task(c2.command("group:g1", "on"))
        for _ in range(100):
            await real(0.005)
            if "office" in c2._last_change:
                break
        newer = asyncio.create_task(c2.command("hallway", "off"))
        for _ in range(20):
            await real(0.005)
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, group, newer), timeout=3)
        assert c2.state["office"]["on"] is True, "unchanged bulb did not get the group command"
        assert c2.state["hallway"]["on"] is False, "group command overrode the newer command"
        assert ("on", 2, None) not in fake.actions(), \
            f"group command sent 'on' to the changed bulb: {fake.calls}"
    run(go())


def test_schedule_newer_command_for_one_bulb_wins(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    write_schedules([make_schedule(sid="s1", target="all", days=[0],
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "on", "brightness": 60,
                                           "temp": 40, "mode": "white"})])
    freeze_clock(monkeypatch, dt(c2, 10, 0, 30))
    fake.clear()
    fake.install(c2)
    gate, entered = slow_lock(c2)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        tick = asyncio.create_task(c2.scheduler_tick())
        for _ in range(100):
            await real(0.005)
            if "office" in c2._last_change:
                break
        newer = asyncio.create_task(c2.command("hallway", "off"))
        for _ in range(20):
            await real(0.005)
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, tick, newer), timeout=3)
        assert c2.state["office"]["on"] is True, "schedule did not reach the unchanged bulb"
        assert c2.state["hallway"]["on"] is False, "schedule overrode the newer command"
        assert hallway_actions(fake) == [("off", 2, None)], \
            f"schedule kept commanding the changed bulb: {fake.calls}"
    run(go())


def test_schedule_retry_newer_command_for_one_bulb_wins(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    write_schedules([make_schedule(sid="s1", target="all", days=[0],
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "on", "brightness": 60,
                                           "temp": 40, "mode": "white"})])
    freeze_clock(monkeypatch, dt(c2, 10, 0, 30))
    fake.clear()
    fake.install(c2)
    fake.fail_actions = {"temp"}

    async def go():
        await c2.scheduler_tick()                 # first attempt fails on 'temp'
        assert c2.state["office"]["on"] is False and c2.state["hallway"]["on"] is False
        fake.fail_actions = set()
        times = {b: c2._last_change[b][0] for b in ("office", "hallway")}
        gate, entered = slow_lock(c2)
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        tick = asyncio.create_task(c2.scheduler_tick())
        for _ in range(100):
            await real(0.005)
            if c2._last_change["office"][0] > times["office"]:
                break
        newer = asyncio.create_task(c2.command("hallway", "off"))
        for _ in range(20):
            await real(0.005)
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, tick, newer), timeout=3)
        assert c2.state["office"]["on"] is True, "retry did not reach the unchanged bulb"
        assert c2.state["hallway"]["on"] is False, "retry overrode the newer command"
        assert hallway_actions(fake) == [("off", 2, None)], \
            f"retry kept commanding the changed bulb: {fake.calls}"
    run(go())


def test_preset_newer_command_for_one_bulb_wins(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    write_profiles([make_profile("joe", "Joe", pin="1234", presets=[{
        "id": "p1", "name": "Both", "guest_visible": False,
        "bulbs": {"office": {"on": True, "brightness": 60, "temp": 40,
                             "mode": "white", "rgb": None},
                  "hallway": {"on": True, "brightness": 60, "temp": 40,
                              "mode": "white", "rgb": None}}}])])
    fake.clear()
    fake.install(c2)
    gate, entered = slow_lock(c2)

    async def go():
        async with http_client(c2) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            warm = asyncio.create_task(c2.warm_up())
            await entered.wait()
            apply = asyncio.create_task(http.post("/api/presets/apply", headers=headers,
                                                  json={"id": "p1"}))
            for _ in range(100):
                await real(0.005)
                if "office" in c2._last_change:
                    break
            newer = asyncio.create_task(c2.command("hallway", "off"))
            for _ in range(20):
                await real(0.005)
            gate.set()
            r = await asyncio.wait_for(apply, 3)
            await asyncio.wait_for(asyncio.gather(warm, newer), 3)
            assert r.status == 200
        assert c2.state["office"]["on"] is True, "preset did not reach the unchanged bulb"
        assert c2.state["hallway"]["on"] is False, "preset overrode the newer command"
        assert hallway_actions(fake) == [("off", 2, None)], \
            f"preset kept commanding the changed bulb: {fake.calls}"
    run(go())


def test_run_now_newer_command_for_one_bulb_wins(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    write_schedules([make_schedule(sid="s1", target="group:g1", days=[0],
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "on", "brightness": 60,
                                           "temp": 40, "mode": "white"})])
    fake.clear()
    fake.install(c2)
    gate, entered = slow_lock(c2)

    async def go():
        async with http_client(c2) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            warm = asyncio.create_task(c2.warm_up())
            await entered.wait()
            run_now = asyncio.create_task(http.post("/api/schedules/run", headers=headers,
                                                    json={"id": "s1"}))
            for _ in range(100):
                await real(0.005)
                if "office" in c2._last_change:
                    break
            newer = asyncio.create_task(c2.command("hallway", "off"))
            for _ in range(20):
                await real(0.005)
            gate.set()
            r = await asyncio.wait_for(run_now, 3)
            await asyncio.wait_for(asyncio.gather(warm, newer), 3)
            assert r.status == 200
        assert c2.state["office"]["on"] is True, "run-now did not reach the unchanged bulb"
        assert c2.state["hallway"]["on"] is False, "run-now overrode the newer command"
        assert hallway_actions(fake) == [("off", 2, None)], \
            f"run-now kept commanding the changed bulb: {fake.calls}"
    run(go())
