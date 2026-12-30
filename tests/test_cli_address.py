"""Review: cli.py rejects a named bulb with a missing or invalid mesh address; never falls back to 0."""
import asyncio
import json

import pytest

import cli
from tests.conftest import BULBS_CFG


def write_cfg(conf_dir, mesh_addresses):
    cfg = dict(BULBS_CFG)
    cfg["mesh_addresses"] = mesh_addresses
    (conf_dir / "bulbs.json").write_text(json.dumps(cfg))


@pytest.mark.parametrize("addresses,label", [
    ({}, "missing"),
    ({"office": None}, "null"),
    ({"office": "abc"}, "text"),
    ({"office": 0}, "zero"),
    ({"office": -1}, "negative"),
    ({"office": 65535}, "broadcast"),
    ({"office": 70000}, "too big"),
])
def test_bad_mesh_address_errors_without_connecting(monkeypatch, clean_config, capsys, addresses, label):
    write_cfg(clean_config, addresses)
    calls = []

    async def fake(*a, **k):
        calls.append(a)

    monkeypatch.setattr(cli, "command_bulb", fake)
    with pytest.raises(SystemExit) as exc:
        asyncio.run(cli.run(["--bulb", "office", "on"]))
    assert exc.value.code == 1, f"{label} address did not exit 1"
    out = capsys.readouterr()
    assert "address" in (out.err + out.out).lower(), \
        f"{label} address gave no clear message: {out.err!r}"
    assert calls == [], f"{label} address still connected/commanded: {calls}"


def test_valid_mesh_address_is_used(monkeypatch, clean_config):
    write_cfg(clean_config, {"office": 5})
    calls = []

    async def fake(name, addr, target, args, cfg):
        calls.append((name, addr, target))

    monkeypatch.setattr(cli, "command_bulb", fake)
    asyncio.run(cli.run(["--bulb", "office", "on"]))
    assert calls == [("office", "AA:BB:CC:DD:EE:01", 5)]
