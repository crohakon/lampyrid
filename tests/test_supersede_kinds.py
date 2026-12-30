"""Review: newer command wins only for the same kind of change (power / colour / brightness)."""
import asyncio

from tests.conftest import configure, make_profile, run, write_groups, write_profiles


def setup(monkeypatch):
    real = asyncio.sleep

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    write_profiles([make_profile("joe")])
    write_groups({"groups": [{"id": "g1", "name": "Living",
                              "bulbs": ["office", "hallway"]}], "ungrouped": []})
    c2 = configure()
    c2.state["office"].update({"on": True, "brightness": 50, "mode": "white", "rgb": None})
    c2.state["hallway"].update({"on": True, "brightness": 50, "mode": "white", "rgb": None})
    c2._save_state()
    return c2, real


def slow_lock(c2):
    gate, entered = asyncio.Event(), asyncio.Event()
    orig = c2._connect

    async def slow():
        entered.set()
        await gate.wait()
        await orig()

    c2._connect = slow
    return gate, entered


def test_group_red_then_brightness_keeps_both_after_slow_connection(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    fake.clear()
    fake.install(c2)
    gate, entered = slow_lock(c2)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        red = asyncio.create_task(c2.command("group:g1", "rgb", [255, 0, 0]))
        await real(0.3)                                  # brightness 0.3 s later
        bri = asyncio.create_task(c2.command("group:g1", "bright", 35))
        await real(0.02)
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, red, bri), timeout=3)
        for bulb, target in (("office", 1), ("hallway", 2)):
            assert c2.state[bulb]["rgb"] == [255, 0, 0], f"{bulb} lost its red colour"
            assert c2.state[bulb]["mode"] == "color"
            assert c2.state[bulb]["brightness"] == 35, f"{bulb} lost the new brightness"
            actions = [a[0] for a in fake.actions() if a[1] == target]
            assert "rgb" in actions and "bright" in actions, \
                f"{bulb} did not receive both commands: {fake.calls}"
    run(go())


def test_single_bulb_red_then_brightness_keeps_both_after_slow_connection(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    fake.clear()
    fake.install(c2)
    gate, entered = slow_lock(c2)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        red = asyncio.create_task(c2.command("office", "rgb", [255, 0, 0]))
        await real(0.3)
        bri = asyncio.create_task(c2.command("office", "bright", 25))
        await real(0.02)
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, red, bri), timeout=3)
        assert c2.state["office"]["rgb"] == [255, 0, 0]
        assert c2.state["office"]["brightness"] == 25
        actions = [a[0] for a in fake.actions() if a[1] == 1]
        assert "rgb" in actions and "bright" in actions, f"missing command: {fake.calls}"
    run(go())


def test_on_then_brightness_keeps_both(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    fake.clear()
    fake.install(c2)
    c2.state["office"]["on"] = False
    c2._save_state()
    gate, entered = slow_lock(c2)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        on = asyncio.create_task(c2.command("office", "on"))
        await real(0.3)
        bri = asyncio.create_task(c2.command("office", "bright", 40))
        await real(0.02)
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, on, bri), timeout=3)
        actions = [a for a in fake.actions() if a[1] == 1]
        assert ("on", 1, None) in actions, f"'on' was dropped: {fake.calls}"
        assert ("bright", 1, 40) in actions, f"'bright' was dropped: {fake.calls}"
        assert c2.state["office"]["on"] is True
        assert c2.state["office"]["brightness"] == 40
    run(go())


def test_brightness_then_colour_keeps_both(ctrl, fake, monkeypatch):
    c2, real = setup(monkeypatch)
    fake.clear()
    fake.install(c2)
    gate, entered = slow_lock(c2)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        bri = asyncio.create_task(c2.command("office", "bright", 40))
        await real(0.3)
        col = asyncio.create_task(c2.command("office", "temp", 20))
        await real(0.02)
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, bri, col), timeout=3)
        actions = [a for a in fake.actions() if a[1] == 1]
        assert ("bright", 1, 40) in actions, f"'bright' was dropped: {fake.calls}"
        assert ("temp", 1, 20) in actions, f"'temp' was dropped: {fake.calls}"
        assert c2.state["office"]["brightness"] == 40
        assert c2.state["office"]["temp"] == 20
    run(go())
