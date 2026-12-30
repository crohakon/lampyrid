"""Item 3.5: config reload disconnects the old link, runs from the scheduler, handles removals."""
import asyncio
import copy
import json
import os

import pytest

from tests.conftest import BULBS_CFG, freeze_clock, run, server, write_profiles, make_profile
from datetime import datetime


def write_cfg(cfg):
    path = server.CONF_DIR / "bulbs.json"
    path.write_text(json.dumps(cfg))
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))


def test_ble_address_change_disconnects_old_link(ctrl, fake):
    cfg = copy.deepcopy(BULBS_CFG)
    cfg["ble_address"] = "AA:BB:CC:DD:EE:02"

    async def go():
        await ctrl.command("office", "on")
        assert fake.connected_flag and ctrl._client is fake
        write_cfg(cfg)
        ctrl.reload_if_changed()
        await asyncio.sleep(0)
        assert fake.disconnect_count >= 1, "old BLE link was not disconnected on reload"
        assert ctrl._client is None
    run(go())


def test_scheduler_tick_picks_up_config_changes(ctrl, fake, monkeypatch):
    freeze_clock(monkeypatch, datetime(2026, 6, 15, 10, 0, 0, tzinfo=ctrl.tz))
    cfg = copy.deepcopy(BULBS_CFG)
    cfg["bulbs"]["kitchen"] = "AA:BB:CC:DD:EE:03"
    cfg["mesh_addresses"]["kitchen"] = 3
    write_cfg(cfg)

    async def go():
        await ctrl.scheduler_tick()
    run(go())
    assert "kitchen" in ctrl.bulbs, "scheduler did not pick up the config change"
    assert "kitchen" in ctrl.state


def test_bulb_removed_while_command_waits_is_rejected(ctrl, fake):
    cfg = copy.deepcopy(BULBS_CFG)
    del cfg["bulbs"]["office"]
    del cfg["mesh_addresses"]["office"]

    async def go():
        async with ctrl._lock:
            task = asyncio.create_task(ctrl.command("office", "on"))
            await asyncio.sleep(0.01)          # command is waiting for the lock
            write_cfg(cfg)
        with pytest.raises(ValueError) as exc:
            await asyncio.wait_for(task, timeout=1)
        assert "office" in str(exc.value)
    run(go())
    assert fake.calls == [], f"command was sent to a removed bulb: {fake.calls}"
