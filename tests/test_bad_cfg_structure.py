"""Gap 6: bulbs.json with valid JSON but wrong structure keeps the last good config."""
import copy
import json
import logging
import os
from datetime import datetime

from tests.conftest import (BULBS_CFG, fired_key, freeze_clock, make_profile,
                            make_schedule, run, server, write_profiles, write_schedules)


def dt(ctrl, h, m, s=0):
    return datetime(2026, 6, 15, h, m, s, tzinfo=ctrl.tz)


def write_cfg_text(text):
    path = server.CONF_DIR / "bulbs.json"
    path.write_text(text)
    st = path.stat()
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))


def struct_logs(caplog):
    return [r.getMessage() for r in caplog.records
            if r.levelno >= logging.ERROR and "structure" in r.getMessage().lower()]


def test_wrong_structure_keeps_last_good_config_and_logs_once(ctrl, caplog):
    caplog.set_level(logging.ERROR, logger="lampyrid")
    good = copy.deepcopy(BULBS_CFG)

    write_cfg_text(json.dumps({"bulbs": "oops"}))
    ctrl.reload_if_changed()
    ctrl.reload_if_changed()
    assert "office" in ctrl.bulbs and ctrl.addresses["office"] == 1
    assert len(struct_logs(caplog)) == 1, struct_logs(caplog)

    write_cfg_text("[]")
    ctrl.reload_if_changed()
    assert "office" in ctrl.bulbs
    assert len(struct_logs(caplog)) == 2

    # a good file afterwards is picked up again
    good["bulbs"]["kitchen"] = "AA:BB:CC:DD:EE:03"
    good["mesh_addresses"]["kitchen"] = 3
    write_cfg_text(json.dumps(good))
    ctrl.reload_if_changed()
    assert "kitchen" in ctrl.bulbs
    assert len(struct_logs(caplog)) == 2


def test_schedules_keep_running_with_bad_structure_config(ctrl, fake, monkeypatch, caplog):
    caplog.set_level(logging.ERROR, logger="lampyrid")
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office",
                                   time_obj={"kind": "clock", "time": "10:00"},
                                   action={"kind": "off"})])
    freeze_clock(monkeypatch, dt(ctrl, 10, 0, 30))
    write_cfg_text(json.dumps({"bulbs": ["office"], "mesh_addresses": {}}))

    async def go():
        await ctrl.scheduler_tick()
    run(go())
    assert ("off", 1, None) in fake.actions(), f"schedule did not run: {fake.calls}"
    assert fired_key(ctrl, "s") is not None
