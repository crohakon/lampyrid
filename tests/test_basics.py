"""Phase 0: safety guard + baseline behaviour tests (current behaviour)."""
import json
from pathlib import Path

from tests.conftest import (REAL_CONFIG_DIR, TEST_TMP_ROOT, BULBS_CFG, configure,
                            http_client, make_profile, run, server, write_profiles)


def test_config_dir_is_isolated():
    """Tests must never point at the real ~/.config/lampyrid."""
    assert server.CONF_DIR.resolve() != REAL_CONFIG_DIR
    assert server.CONF_DIR.resolve().is_relative_to(TEST_TMP_ROOT.resolve())
    assert server.CONF_DIR.resolve().is_relative_to(REAL_CONFIG_DIR) is False
    assert server.PROFILES_FILE.resolve().is_relative_to(TEST_TMP_ROOT.resolve())
    assert server.STATE_FILE.resolve().is_relative_to(TEST_TMP_ROOT.resolve())


def test_turn_on_and_off(ctrl, fake):
    async def go():
        await ctrl.command("office", "off")
        assert fake.actions()[-1] == ("off", 1, None)
        assert ctrl.state["office"]["on"] is False
        await ctrl.command("office", "on")
        assert fake.actions()[-1] == ("on", 1, None)
        assert ctrl.state["office"]["on"] is True
        await ctrl.command("all", "off")
        assert fake.actions()[-1] == ("off", 0xFFFF, None)
        assert all(st["on"] is False for st in ctrl.state.values())
    run(go())


def test_brightness(ctrl, fake):
    async def go():
        await ctrl.command("hallway", "bright", 42)
        assert fake.actions()[-1] == ("bright", 2, 42)
        assert ctrl.state["hallway"]["brightness"] == 42
        assert ctrl.state["hallway"]["on"] is True
    run(go())


def test_unlock_with_pin(ctrl):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            assert r.status == 200
            body = await r.json()
            assert body["ok"] is True and body["token"]
            assert body["profile"]["id"] == "joe"
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "0000"})
            assert r.status == 403
            assert (await r.json())["ok"] is False
    run(go())


def test_guest_limits(ctrl, fake):
    write_profiles(
        [make_profile("guest", "Guest", restricted=True),
         make_profile("joe", "Joe", pin="1234")],
        guest_access={"allow_all": False, "bulbs": ["hallway"], "groups": []},
    )

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "guest"})
            tok = (await r.json())["token"]
            headers = {"X-Lampyrid-Token": tok}

            # guest may not control an unlisted bulb
            r = await http.post("/api/command", headers=headers,
                                json={"bulb": "office", "action": "on"})
            assert r.status == 403
            assert fake.calls == []

            # guest may not control all
            r = await http.post("/api/command", headers=headers,
                                json={"bulb": "all", "action": "on"})
            assert r.status == 403

            # guest may control the allowed bulb
            r = await http.post("/api/command", headers=headers,
                                json={"bulb": "hallway", "action": "on"})
            assert r.status == 200
            assert fake.actions()[-1] == ("on", 2, None)

            # guest may not save presets or schedules
            r = await http.post("/api/presets/save", headers=headers,
                                json={"name": "x", "bulbs": ["hallway"]})
            assert r.status == 403
            r = await http.post("/api/schedules/save", headers=headers,
                                json={"name": "x", "days": [0],
                                      "time": {"kind": "clock", "time": "10:00"},
                                      "action": {"kind": "off"}})
            assert r.status == 403

            # no token -> locked
            r = await http.post("/api/command", json={"bulb": "hallway", "action": "on"})
            assert r.status == 401
    run(go())


def test_state_persists_across_controller_restart(ctrl, fake):
    async def go():
        await ctrl.command("office", "bright", 30)
    run(go())
    c2 = configure()
    assert c2.state["office"]["brightness"] == 30
