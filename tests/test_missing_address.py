"""Item 3.2: a bulb without a mesh address must give a clear error, not target 0."""
import copy

import pytest

from tests.conftest import (BULBS_CFG, configure, http_client, make_profile, run,
                            write_profiles)


def cfg_without_hallway_address():
    cfg = copy.deepcopy(BULBS_CFG)
    del cfg["mesh_addresses"]["hallway"]
    return cfg


def test_bulb_without_mesh_address_raises_clear_error(fake):
    c = configure(cfg_without_hallway_address())
    fake.install(c)

    async def go():
        with pytest.raises(ValueError) as exc:
            await c.command("hallway", "on")
        assert "mesh address" in str(exc.value), str(exc.value)
    run(go())
    assert fake.calls == [], f"command was sent to a fallback address: {fake.calls}"
    assert fake.connect_count == 0


def test_api_reports_missing_mesh_address_as_400(fake):
    c = configure(cfg_without_hallway_address())
    fake.install(c)
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(c) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            r = await http.post("/api/command", headers=headers,
                                json={"bulb": "hallway", "action": "on"})
            assert r.status == 400
            body = await r.json()
            assert "mesh address" in body["error"], body
    run(go())
    assert fake.calls == [] and fake.connect_count == 0
