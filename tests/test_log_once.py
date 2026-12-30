"""Gap 5: damaged-file and no-location schedule warnings are logged once until they change."""
import copy
import logging

from tests.conftest import BULBS_CFG, configure, make_profile, make_schedule, run, server, write_profiles


def damaged_logs(caplog):
    return [r.getMessage() for r in caplog.records
            if r.levelno >= logging.ERROR and "damaged" in r.getMessage().lower()]


def test_damaged_file_logged_once_until_it_changes(clean_config, caplog):
    caplog.set_level(logging.ERROR, logger="lampyrid")
    p = server.CONF_DIR / "profiles.json"
    p.write_text("[]")
    server._read_json(p, [])            # valid read clears any prior state
    caplog.clear()

    p.write_text("{broken-1")
    for _ in range(3):
        server._read_json(p, [])
    assert len(damaged_logs(caplog)) == 1, damaged_logs(caplog)

    p.write_text("{broken-2")           # content changed -> log once more
    for _ in range(3):
        server._read_json(p, [])
    assert len(damaged_logs(caplog)) == 2, damaged_logs(caplog)

    p.write_text("[]")                  # fixed
    server._read_json(p, [])
    p.write_text("{broken-2")           # broken again -> logged again
    server._read_json(p, [])
    assert len(damaged_logs(caplog)) == 3, damaged_logs(caplog)


def no_location_logs(caplog):
    return [r.getMessage() for r in caplog.records
            if r.levelno >= logging.WARNING and "location" in r.getMessage().lower()]


def test_solar_schedule_without_location_logged_once_until_changed(caplog):
    cfg = copy.deepcopy(BULBS_CFG)
    cfg.pop("location", None)
    c = configure(cfg)
    write_profiles([make_profile("joe")])
    sc = make_schedule(sid="solar", days=[0],
                       time_obj={"kind": "sunset", "offset": 0})
    caplog.set_level(logging.WARNING, logger="lampyrid")

    async def go_one(sc_):
        c.resolved_week(sc_)
        c.resolved_week(sc_)

    run(go_one(sc))
    assert len(no_location_logs(caplog)) == 1, f"logged {len(no_location_logs(caplog))} times"

    changed = dict(sc, time={"kind": "sunset", "offset": 30})
    run(go_one(changed))
    assert len(no_location_logs(caplog)) == 2, "changed schedule was not logged again"
