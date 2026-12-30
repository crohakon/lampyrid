"""Gap 3: a bulb with a missing/invalid mesh address is skipped, logged once, never retried."""
import copy
import logging
from datetime import datetime

import pytest

from tests.conftest import (BULBS_CFG, configure, fired_key, freeze_clock,
                            make_profile, make_schedule, run, write_groups,
                            write_profiles, write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)


def cfg_with_bad_spare(addr=None):
    cfg = copy.deepcopy(BULBS_CFG)
    cfg["bulbs"]["spare"] = "AA:BB:CC:DD:EE:09"
    if addr is not None:
        cfg["mesh_addresses"]["spare"] = addr
    return cfg


def skip_logs(caplog):
    return [r.getMessage() for r in caplog.records
            if r.levelno >= logging.WARNING and "spare" in r.getMessage()
            and "address" in r.getMessage().lower()]


def test_group_command_skips_bulb_without_address(ctrl, fake, caplog):
    caplog.set_level(logging.WARNING, logger="lampyrid")
    c = configure(cfg_with_bad_spare())
    fake.clear()
    fake.install(c)
    write_groups({"groups": [{"id": "g1", "name": "G", "bulbs": ["spare", "office"]}],
                  "ungrouped": []})

    async def go():
        await c.command("group:g1", "on")
        await c.command("group:g1", "on")
    run(go())
    assert ("on", 1, None) in fake.actions(), f"good member not commanded: {fake.calls}"
    assert ("on", None, None) not in fake.actions()
    assert len(skip_logs(caplog)) == 1, f"address skip logged {len(skip_logs(caplog))} times"


def test_preset_skips_bulb_without_address(ctrl, fake, caplog):
    caplog.set_level(logging.WARNING, logger="lampyrid")
    c = configure(cfg_with_bad_spare(addr="not-a-number"))
    fake.clear()
    fake.install(c)
    states = {"spare": {"on": True, "brightness": 70, "temp": 50, "mode": "white", "rgb": None},
              "office": {"on": True, "brightness": 70, "temp": 50, "mode": "white", "rgb": None}}

    async def go():
        await c.apply_bulb_states(states)
    run(go())
    assert ("on", 1, None) in fake.actions()
    assert len(skip_logs(caplog)) == 1


def test_schedule_group_skips_bad_bulb_and_is_not_retried(ctrl, fake, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="lampyrid")
    c = configure(cfg_with_bad_spare())
    fake.clear()
    fake.install(c)
    write_profiles([make_profile("joe")])
    write_groups({"groups": [{"id": "g1", "name": "G", "bulbs": ["spare", "office"]}],
                  "ungrouped": ["hallway"]})
    write_schedules([make_schedule(sid="s", target="group:g1",
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(c, 10, 0, 30))

    async def go():
        await c.scheduler_tick()
        await c.scheduler_tick()
    run(go())
    assert ("off", 1, None) in fake.actions(), f"good member did not get the schedule: {fake.calls}"
    assert fired_key(c, "s") is not None, "schedule was retried instead of marked done"
    assert c._failed_retries == {}
    assert len(skip_logs(caplog)) == 1


def test_schedule_targeting_bad_bulb_is_skipped_not_retried(ctrl, fake, monkeypatch, caplog):
    caplog.set_level(logging.WARNING, logger="lampyrid")
    c = configure(cfg_with_bad_spare())
    fake.clear()
    fake.install(c)
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="spare",
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(c, 10, 0, 30))

    async def go():
        await c.scheduler_tick()
        await c.scheduler_tick()
    run(go())
    assert fake.calls == []
    assert fired_key(c, "s") is not None
    assert c._failed_retries == {}
    assert len(skip_logs(caplog)) == 1


def test_direct_command_to_bulb_without_address_still_errors(ctrl, fake):
    c = configure(cfg_with_bad_spare())
    fake.clear()
    fake.install(c)

    async def go():
        with pytest.raises(ValueError) as exc:
            await c.command("spare", "on")
        assert "mesh address" in str(exc.value)
    run(go())
    assert fake.calls == []
