"""Review: mesh addresses are 1-254 everywhere (server, cli, README)."""
import asyncio
import json

import pytest

import cli
from tests.conftest import BULBS_CFG, ROOT, http_client, run


def test_readme_states_only_254():
    text = (ROOT / "README.md").read_text()
    assert "65534" not in text, "README still mentions 1-65534"
    assert "1–254" in text or "1..254" in text


def test_server_accepts_only_whole_numbers_1_to_254(ctrl):
    for good in (1, 254):
        ctrl.addresses["office"] = good
        assert ctrl._address_ok("office")
        assert ctrl._target("office") == good
    for bad in (0, 255, -1, 65535, "abc", "5", True, None):
        ctrl.addresses["office"] = bad
        assert not ctrl._address_ok("office"), f"address {bad!r} accepted"
        with pytest.raises(ValueError):
            ctrl._target("office")


def test_server_command_with_out_of_range_address_is_400(ctrl, fake):
    from tests.conftest import make_profile, write_profiles
    write_profiles([make_profile("joe", "Joe", pin="1234")])
    ctrl.addresses["office"] = 255
    fake.clear()

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            r = await http.post("/api/command", headers=headers,
                                json={"bulb": "office", "action": "on"})
            assert r.status == 400
        assert fake.calls == []
    run(go())


def test_cli_accepts_254_and_rejects_255(monkeypatch, clean_config):
    calls = []

    async def fake(*a, **k):
        calls.append(a)

    monkeypatch.setattr(cli, "command_bulb", fake)
    cfg = dict(BULBS_CFG)
    cfg["mesh_addresses"] = {"office": 254}
    (clean_config / "bulbs.json").write_text(json.dumps(cfg))
    asyncio.run(cli.run(["--bulb", "office", "on"]))
    assert len(calls) == 1 and calls[0][2] == 254
    cfg["mesh_addresses"] = {"office": 255}
    (clean_config / "bulbs.json").write_text(json.dumps(cfg))
    with pytest.raises(SystemExit) as exc:
        asyncio.run(cli.run(["--bulb", "office", "on"]))
    assert exc.value.code == 1
    assert len(calls) == 1, "cli connected for address 255"
