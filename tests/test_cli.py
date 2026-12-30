"""Item 5.1: cli.py returns non-zero when an 'all' command fails and checks value ranges."""
import asyncio
import json

import pytest

import cli
from tests.conftest import BULBS_CFG


def write_cfg(conf_dir):
    (conf_dir / "bulbs.json").write_text(json.dumps(BULBS_CFG))


def test_all_command_failure_exits_1(monkeypatch, clean_config):
    write_cfg(clean_config)

    async def fail(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "command_bulb", fail)
    with pytest.raises(SystemExit) as exc:
        asyncio.run(cli.run(["--bulb", "all", "on"]))
    assert exc.value.code == 1, "'all' failure did not return exit code 1"


def test_single_bulb_failure_still_exits_1(monkeypatch, clean_config):
    write_cfg(clean_config)

    async def fail(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(cli, "command_bulb", fail)
    with pytest.raises(SystemExit) as exc:
        asyncio.run(cli.run(["--bulb", "office", "on"]))
    assert exc.value.code == 1


def test_cli_rejects_out_of_range_values(monkeypatch, clean_config):
    write_cfg(clean_config)
    calls = []

    async def fake(*a, **k):
        calls.append(a)

    monkeypatch.setattr(cli, "command_bulb", fake)
    bad = [["bright", "101"], ["bright", "-1"], ["temp", "101"], ["temp", "-1"],
           ["rgb", "256", "0", "0"], ["rgb", "0", "0", "-1"], ["rgb", "0", "-5", "0"]]
    for args in bad:
        with pytest.raises(SystemExit) as exc:
            asyncio.run(cli.run(["--bulb", "all"] + args))
        assert exc.value.code != 0, f"accepted bad values {args}"
    assert calls == [], f"BLE command attempted for invalid values: {calls}"


def test_cli_accepts_boundary_values(monkeypatch, clean_config):
    write_cfg(clean_config)
    calls = []

    async def fake(*a, **k):
        calls.append(a)

    monkeypatch.setattr(cli, "command_bulb", fake)
    for args in (["bright", "0"], ["bright", "100"], ["temp", "0"], ["temp", "100"],
                 ["rgb", "0", "0", "0"], ["rgb", "255", "255", "255"]):
        asyncio.run(cli.run(["--bulb", "all"] + args))
    assert len(calls) == 6
