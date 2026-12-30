"""Item 3.6: no bulbs configured gives a clear error instead of crashing."""
import asyncio
import copy

import pytest

from tests.conftest import BULBS_CFG, configure, run


def empty_cfg():
    cfg = copy.deepcopy(BULBS_CFG)
    cfg["bulbs"] = {}
    cfg["mesh_addresses"] = {}
    cfg.pop("ble_address", None)
    return cfg


def test_connect_with_no_bulbs_gives_clear_error():
    c = configure(empty_cfg())
    assert c.primary is None

    async def go():
        with pytest.raises(RuntimeError) as exc:
            await c._connect()
        assert "no gateway bulb" in str(exc.value).lower(), str(exc.value)
    run(go())


def test_command_with_no_bulbs_reports_clear_error(monkeypatch):
    c = configure(empty_cfg())
    real = asyncio.sleep

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)

    async def go():
        with pytest.raises(RuntimeError) as exc:
            await c.command("all", "on")
        assert "no gateway bulb" in str(exc.value).lower(), str(exc.value)
    run(go())
