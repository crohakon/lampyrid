"""Item 5.4: ble_address filled in, example bulb removed, example credentials refused."""
import asyncio
import copy
import json

import pytest

import provision
from tests.conftest import BULBS_CFG, ROOT, server

EXAMPLE_BLE = "AA:BB:CC:DD:EE:01"
EXAMPLE_CREDS = {
    "mesh_name": "change-me",
    "mesh_password": "change-me-too",
    "ltk": "00112233445566778899aabbccddeeff",
}


class Client:
    async def disconnect(self):
        pass


class Session:
    def __init__(self):
        self.sent = []

    async def set_power(self, *a):
        pass

    async def set_brightness(self, *a):
        pass

    async def set_rgb(self, *a):
        pass

    async def set_colour_temp(self, *a):
        pass

    async def send(self, target, opcode, payload):
        self.sent.append((target, opcode))


def run_provision_one(monkeypatch, cfg):
    real = asyncio.sleep

    async def fast(delay):
        await real(0)

    session = Session()

    async def get_session(c, mac):
        return Client(), session, True

    async def req_session(c, mac):
        return Client(), session, True

    async def disconnect(c):
        pass

    monkeypatch.setattr(asyncio, "sleep", fast)
    monkeypatch.setattr(provision, "get_session", get_session)
    monkeypatch.setattr(provision, "req_session", req_session)
    monkeypatch.setattr(provision, "disconnect", disconnect)
    monkeypatch.setattr(provision, "ask_name", lambda c, cname: "porch")
    monkeypatch.setattr(provision, "save_cfg", lambda c: None)
    bulb = {"mac": "AA:BB:CC:DD:EE:09", "rssi": -50}
    return asyncio.run(provision.provision_one(cfg, bulb, "RED", (255, 0, 0)))


def base_cfg(ble_address):
    cfg = copy.deepcopy(BULBS_CFG)
    cfg["mesh_name"] = "real-mesh"
    cfg["mesh_password"] = "real-pass"
    cfg["ltk"] = "aabbccddeeff00112233445566778899"
    cfg.pop("ble_address", None)
    if ble_address is not None:
        cfg["ble_address"] = ble_address
    cfg["bulbs"] = {"living_room": EXAMPLE_BLE}
    cfg["mesh_addresses"] = {"living_room": 1}
    return cfg


def test_ble_address_set_when_missing(monkeypatch):
    cfg = base_cfg(None)
    assert run_provision_one(monkeypatch, cfg) is not None
    assert cfg["ble_address"] == "AA:BB:CC:DD:EE:09"
    assert "living_room" not in cfg["bulbs"]
    assert "living_room" not in cfg["mesh_addresses"]
    assert cfg["bulbs"]["porch"] == "AA:BB:CC:DD:EE:09"


def test_ble_address_set_when_still_example(monkeypatch):
    cfg = base_cfg(EXAMPLE_BLE)
    run_provision_one(monkeypatch, cfg)
    assert cfg["ble_address"] == "AA:BB:CC:DD:EE:09"


def test_real_ble_address_is_kept(monkeypatch):
    cfg = base_cfg("AA:BB:CC:DD:EE:77")
    run_provision_one(monkeypatch, cfg)
    assert cfg["ble_address"] == "AA:BB:CC:DD:EE:77"


def test_example_credentials_refused_by_provision():
    good = {"mesh_name": "real-mesh", "mesh_password": "real-pass",
            "ltk": "aabbccddeeff00112233445566778899"}
    provision.check_credentials(good)
    for key, bad in EXAMPLE_CREDS.items():
        cfg = dict(good, **{key: bad})
        with pytest.raises(SystemExit):
            provision.check_credentials(cfg)


def test_example_credentials_refused_by_server():
    good = {"mesh_name": "real-mesh", "mesh_password": "real-pass",
            "ltk": "aabbccddeeff00112233445566778899"}
    server.check_mesh_credentials(good)
    for key, bad in EXAMPLE_CREDS.items():
        cfg = dict(good, **{key: bad})
        with pytest.raises(SystemExit):
            server.check_mesh_credentials(cfg)


def test_examples_template_has_no_example_bulb():
    cfg = json.loads((ROOT / "examples" / "bulbs.json").read_text())
    assert cfg["bulbs"] == {}, "example bulb entry still in examples/bulbs.json"
    assert cfg["mesh_addresses"] == {}
