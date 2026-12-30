"""Item 5.2: Ctrl-C at the bulb-name prompt quits cleanly and disconnects the bulb (fakes only)."""
import asyncio
import signal

import pytest

import provision


def test_ask_name_uses_default_sigint_and_restores_handler(monkeypatch):
    prev = signal.getsignal(signal.SIGINT)
    custom = lambda *a: None                       # noqa: E731  (like asyncio's handler)
    signal.signal(signal.SIGINT, custom)
    try:
        seen = {}

        def fake_input(prompt):
            seen["handler"] = signal.getsignal(signal.SIGINT)
            raise KeyboardInterrupt

        monkeypatch.setattr("builtins.input", fake_input)
        with pytest.raises(KeyboardInterrupt):
            provision.ask_name({"bulbs": {}}, "RED")
        assert seen["handler"] is signal.default_int_handler, \
            "input() was not run with the default SIGINT handler"
        assert signal.getsignal(signal.SIGINT) is custom, "SIGINT handler not restored"
    finally:
        signal.signal(signal.SIGINT, prev)


def test_provision_one_disconnects_bulb_on_ctrl_c_at_name_prompt(monkeypatch):
    class FakeClient:
        def __init__(self):
            self.disconnected = 0

        async def disconnect(self):
            self.disconnected += 1

    class FakeSession:
        async def set_power(self, *a):
            pass

        async def set_brightness(self, *a):
            pass

        async def set_rgb(self, *a):
            pass

    client = FakeClient()
    real_sleep = asyncio.sleep

    async def fast(delay):
        await real_sleep(0)

    async def get_session(cfg, mac):
        return client, FakeSession(), True

    async def disconnect(c):
        await c.disconnect()

    def boom(prompt):
        raise KeyboardInterrupt

    monkeypatch.setattr(asyncio, "sleep", fast)
    monkeypatch.setattr(provision, "get_session", get_session)
    monkeypatch.setattr(provision, "disconnect", disconnect)
    monkeypatch.setattr("builtins.input", boom)

    cfg = {"bulbs": {}, "mesh_addresses": {}}
    bulb = {"mac": "AA:BB:CC:DD:EE:09", "rssi": -50}
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(provision.provision_one(cfg, bulb, "RED", (255, 0, 0)))
    assert client.disconnected >= 1, "bulb was not disconnected after Ctrl-C at the name prompt"


class FakeClient:
    def __init__(self):
        self.disconnected = 0

    async def disconnect(self):
        self.disconnected += 1


def fast_sleep(monkeypatch):
    real = asyncio.sleep

    async def fast(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fast)


def test_failed_address_write_does_not_save_bulb(monkeypatch):
    fast_sleep(monkeypatch)

    class Session:
        def __init__(self):
            self.sent = []
            self.fail_addr = False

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
            if self.fail_addr and opcode == 0xE0:
                raise RuntimeError("address write failed")

    session = Session()
    session.fail_addr = True
    client = FakeClient()

    async def get_session(cfg, mac):
        return client, session, True

    async def req_session(cfg, mac):
        return FakeClient(), session, True         # login succeeds again

    async def disconnect(c):
        await c.disconnect()

    saves = []
    monkeypatch.setattr(provision, "get_session", get_session)
    monkeypatch.setattr(provision, "req_session", req_session)
    monkeypatch.setattr(provision, "disconnect", disconnect)
    monkeypatch.setattr(provision, "ask_name", lambda cfg, cname: "porch")
    monkeypatch.setattr(provision, "save_cfg", lambda cfg: saves.append(dict(cfg)))

    cfg = {"bulbs": {}, "mesh_addresses": {}}
    bulb = {"mac": "AA:BB:CC:DD:EE:09", "rssi": -50}
    res = asyncio.run(provision.provision_one(cfg, bulb, "RED", (255, 0, 0)))
    assert res is None, "bulb was reported as provisioned after a failed address write"
    assert saves == [], "bulb was saved even though the address write failed"
    assert cfg["bulbs"] == {} and cfg["mesh_addresses"] == {}
    assert ("AA:BB:CC:DD:EE:09") not in cfg["bulbs"].values()
