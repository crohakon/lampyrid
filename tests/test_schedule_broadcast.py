"""Review: whole-house schedules/run-now broadcast per step when eligible, else per bulb."""
import asyncio

from tests.conftest import (configure, freeze_clock, http_client, make_profile, make_schedule,
                            run, server, write_profiles, write_schedules)
from datetime import datetime
from zoneinfo import ZoneInfo

TZ = ZoneInfo("America/Detroit")


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=TZ)


def setup(monkeypatch, extra_bulb=False):
    real = asyncio.sleep

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    write_profiles([make_profile("joe", "Joe", pin="1234")])
    freeze_clock(monkeypatch, dt(None, 10, 0, 30))  # noqa: fixed Monday
    c2 = configure()
    if extra_bulb:
        c2.bulbs["spare"] = "AA:BB:CC:DD:EE:77"
        c2.state["spare"] = {"on": False, "brightness": 50, "temp": 50, "mode": "white", "rgb": None}
    c2.state["office"].update({"on": True, "brightness": 50, "mode": "white", "rgb": None})
    c2.state["hallway"].update({"on": True, "brightness": 50, "mode": "white", "rgb": None})
    return c2, real


def test_all_off_schedule_sends_one_broadcast_command(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    write_schedules([make_schedule(sid="s1", target="all", days=[0],
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    fake.clear()
    fake.install(c2)

    async def go():
        await c2.execute_schedule(c2.schedules[0])
        assert fake.actions() == [("off", 0xFFFF, None)], \
            f"'all off' was not one broadcast command: {fake.actions()}"
    run(go())


def test_all_on_schedule_sends_three_broadcast_commands(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    write_schedules([make_schedule(sid="s1", target="all", days=[0],
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "on", "brightness": 60,
                                           "temp": 40, "mode": "white"})])
    fake.clear()
    fake.install(c2)

    async def go():
        await c2.execute_schedule(c2.schedules[0])
        acts = fake.actions()
        assert acts == [("temp", 0xFFFF, 40), ("on", 0xFFFF, None),
                        ("bright", 0xFFFF, 60)], f"'all on' was not 3 broadcasts: {acts}"
    run(go())


def test_run_now_all_off_is_one_broadcast(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    write_schedules([make_schedule(sid="s1", target="all", days=[0],
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(c2, 10, 0, 30))
    fake.clear()
    fake.install(c2)

    async def go():
        async with http_client(c2) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            r = await http.post("/api/schedules/run", headers=headers, json={"id": "s1"})
            assert r.status == 200
        assert fake.actions() == [("off", 0xFFFF, None)], \
            f"run-now 'all off' was not one broadcast: {fake.actions()}"
    run(go())


def test_all_falls_back_to_per_bulb_when_a_bulb_has_no_valid_address(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch, extra_bulb=True)
    write_schedules([make_schedule(sid="s1", target="all", days=[0],
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    fake.clear()
    fake.install(c2)

    async def go():
        await c2.execute_schedule(c2.schedules[0])
        acts = sorted(fake.actions(), key=lambda a: a[1])
        assert acts == [("off", 1, None), ("off", 2, None)], \
            f"expected per-bulb fallback without the bad-address bulb: {fake.actions()}"
        assert all(a[1] != 0xFFFF for a in fake.actions())
    run(go())


def test_all_falls_back_when_a_bulb_has_a_newer_change_mid_step(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    write_schedules([make_schedule(sid="s1", target="all", days=[0],
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "on", "brightness": 60,
                                           "temp": 40, "mode": "white"})])
    freeze_clock(monkeypatch, dt(c2, 10, 0, 30))
    fake.clear()
    fake.install(c2)
    gate, entered = asyncio.Event(), asyncio.Event()
    orig = c2._connect

    async def slow():
        entered.set()
        await gate.wait()
        await orig()
    c2._connect = slow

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
        acts = fake.actions()
        assert all(a[1] != 0xFFFF for a in acts), f"broadcast used after a newer change: {acts}"
        office = [a for a in acts if a[1] == 1]
        assert [a[0] for a in office] == ["temp", "on", "bright"], f"office: {acts}"
        assert [a for a in acts if a[1] == 2] == [("off", 2, None)], f"hallway: {acts}"
        assert c2.state["office"]["on"] is True and c2.state["hallway"]["on"] is False
    run(go())
