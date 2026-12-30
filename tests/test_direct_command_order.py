"""Review: direct 'all' and single-bulb commands are never dropped by a newer change."""
import asyncio
import copy

from tests.conftest import BULBS_CFG, configure, make_profile, run, write_profiles


def cfg12():
    cfg = copy.deepcopy(BULBS_CFG)
    cfg["bulbs"] = {f"b{i}": f"AA:BB:CC:DD:00:{i:02X}" for i in range(1, 13)}
    cfg["mesh_addresses"] = {f"b{i}": i for i in range(1, 13)}
    cfg["ble_address"] = cfg["bulbs"]["b1"]
    return cfg


def setup(monkeypatch, fake, slow):
    real = asyncio.sleep

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)
    write_profiles([make_profile("joe")])
    c2 = configure(cfg12())
    for i in range(1, 13):
        c2.state[f"b{i}"].update({"on": True, "brightness": 50, "temp": 50,
                                  "mode": "white", "rgb": None})
    c2._save_state()
    fake.clear()
    fake.install(c2)
    if not slow:
        return c2, real, None, None
    gate, entered = asyncio.Event(), asyncio.Event()
    orig = c2._connect

    async def slow_connect():
        entered.set()
        await gate.wait()
        await orig()
    c2._connect = slow_connect
    return c2, real, gate, entered


def assert_three_in_order(c2, fake):
    assert fake.actions() == [("on", 1, None), ("off", 0xFFFF, None), ("on", 5, None)], \
        f"direct commands were dropped or reordered: {fake.actions()}"
    for i in range(1, 13):
        assert c2.state[f"b{i}"]["on"] is (i == 5), f"b{i} on={c2.state[f'b{i}']['on']}"


def test_b1_on_all_off_b5_on_while_connecting(ctrl, fake, monkeypatch):
    c2, real, gate, entered = setup(monkeypatch, fake, slow=True)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        t1 = asyncio.create_task(c2.command("b1", "on"))
        await real(0.005)
        t2 = asyncio.create_task(c2.command("all", "off"))
        await real(0.005)
        t3 = asyncio.create_task(c2.command("b5", "on"))
        await real(0.005)
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, t1, t2, t3), timeout=3)
        assert_three_in_order(c2, fake)
    run(go())


def test_b1_on_all_off_b5_on_already_connected(ctrl, fake, monkeypatch):
    c2, real, _, _ = setup(monkeypatch, fake, slow=False)

    async def go():
        await c2.warm_up()                     # connected
        fake.clear()
        await asyncio.wait_for(asyncio.gather(
            c2.command("b1", "on"),
            c2.command("all", "off"),
            c2.command("b5", "on")), timeout=3)
        assert_three_in_order(c2, fake)
    run(go())


def test_all_red_then_b5_blue_while_another_command_is_running(ctrl, fake, monkeypatch):
    c2, real, gate, entered = setup(monkeypatch, fake, slow=True)

    async def go():
        warm = asyncio.create_task(c2.warm_up())
        await entered.wait()
        t1 = asyncio.create_task(c2.command("all", "rgb", [255, 0, 0]))
        await real(0.005)
        t2 = asyncio.create_task(c2.command("b5", "rgb", [0, 0, 255]))
        await real(0.005)
        gate.set()
        await asyncio.wait_for(asyncio.gather(warm, t1, t2), timeout=3)
        assert fake.actions() == [("rgb", 0xFFFF, [255, 0, 0]), ("rgb", 5, [0, 0, 255])], \
            f"'all red' was dropped or reordered: {fake.actions()}"
        for i in range(1, 13):
            want = [0, 0, 255] if i == 5 else [255, 0, 0]
            assert c2.state[f"b{i}"]["rgb"] == want, f"b{i} rgb={c2.state[f'b{i}']['rgb']}"
    run(go())
