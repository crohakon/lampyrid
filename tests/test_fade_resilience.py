"""Item 2.4: a failed step must not end a fade; cancelling a connect closes the link."""
import asyncio
import types

import pytest

from tests.conftest import configure, make_profile, make_schedule, run, server, write_profiles, write_schedules


def fast_sleep(monkeypatch):
    real = asyncio.sleep

    async def fake(delay):
        await real(0)

    monkeypatch.setattr(asyncio, "sleep", fake)
    return real


async def finish_ramps(ctrl):
    tasks = list(ctrl.ramps.values())
    if tasks:
        await asyncio.gather(*tasks)


def test_failed_step_does_not_end_fade_and_final_off_still_sent(ctrl, fake, monkeypatch):
    fast_sleep(monkeypatch)
    write_profiles([make_profile("joe")])
    write_schedules([make_schedule(sid="s", target="office", ramp_minutes=0.1,
                                   action={"kind": "off"})])
    ctrl.state["office"].update({"on": True, "brightness": 80})
    fake.fail_actions = {"bright"}          # every brightness step fails

    async def go():
        await ctrl.execute_schedule(ctrl.schedules[0])
        await finish_ramps(ctrl)
        assert ("off", 1, None) in fake.actions(), \
            f"a failed brightness step stopped the fade before the final off: {fake.calls}"
    run(go())


def test_cancelling_fade_stops_it_at_once(ctrl, fake, monkeypatch):
    real_sleep = asyncio.sleep
    gate = asyncio.Event()

    async def gated(delay):
        if delay >= 1.5:
            await gate.wait()
        else:
            await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", gated)

    async def go():
        ctrl.start_ramp("office", 1, 100, 0.1, then_off=True)
        task = ctrl.ramps["office"]
        await real_sleep(0)
        ctrl.cancel_ramps("office")
        await asyncio.wait_for(task, timeout=1)
        assert fake.calls == [], "cancelled fade still sent a command"
    run(go())


def test_cancel_during_connect_disconnects_stray_client(monkeypatch):
    created = []

    class FakeScanner:
        def __init__(self, detection_callback=None):
            self.cb = detection_callback

        async def start(self):
            self.cb(types.SimpleNamespace(address="AA:BB:CC:DD:EE:01"), None)

        async def stop(self):
            pass

    class FakeClient:
        def __init__(self, dev, timeout=None):
            created.append(self)
            self.connected = False
            self.disconnect_called = False
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        @property
        def is_connected(self):
            return self.connected

        async def connect(self):
            self.started.set()
            await self.release.wait()      # connection stuck; cancelled here
            self.connected = True

        async def disconnect(self):
            self.disconnect_called = True
            self.connected = False

    monkeypatch.setattr(server, "BleakScanner", FakeScanner)
    monkeypatch.setattr(server, "BleakClient", FakeClient)
    ctrl = configure()

    async def go():
        task = asyncio.create_task(ctrl._send("office", "on", None))
        while not created:
            await asyncio.sleep(0)
        await created[0].started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0)
        assert created[0].disconnect_called, \
            "cancelling during connect left the BLE client connection open"
        assert ctrl._client is None
    run(go())
