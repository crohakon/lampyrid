"""Item 3.3: startup warm-up uses the same lock as commands (no double connect)."""
import asyncio

from tests.conftest import run


def test_warmup_and_command_never_open_two_connections(ctrl, fake):
    gate = asyncio.Event()
    state = {"active": 0, "peak": 0}
    orig_connect = ctrl._connect

    async def slow_connect():
        state["active"] += 1
        state["peak"] = max(state["peak"], state["active"])
        try:
            await gate.wait()
            await orig_connect()
        finally:
            state["active"] -= 1

    ctrl._connect = slow_connect

    async def go():
        t1 = asyncio.create_task(ctrl.warm_up())
        await asyncio.sleep(0)
        t2 = asyncio.create_task(ctrl.command("office", "on"))
        await asyncio.sleep(0.02)
        gate.set()
        await asyncio.wait_for(asyncio.gather(t1, t2), timeout=2)
    run(go())
    assert state["peak"] == 1, \
        f"{state['peak']} BLE connections were opened at once"
    assert fake.connect_count == 1
