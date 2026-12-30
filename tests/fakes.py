"""Fake Bluetooth link for tests.

FakeBLE stands in for both the BleakClient and the BleMeshSession: it records
every command instead of sending anything over Bluetooth, and can simulate
connection failures, failed commands and slow connections.

Install it on a Controller with `fake.install(ctrl)`, which replaces
`Controller._connect`. No test ever touches a real Bluetooth adapter.
"""
import asyncio


class FakeBLE:
    def __init__(self):
        self.calls = []              # [{"action", "target", "value"}]
        self.connect_count = 0
        self.disconnect_count = 0
        self.connected_flag = False
        self.connect_delay = 0.0     # seconds to wait inside _connect
        self.connect_errors = []     # exceptions raised by the next _connect calls
        self.fail_actions = set()    # actions that always raise
        self.fail_next = 0           # next N send attempts raise
        self.gate = None             # optional asyncio.Event; sends wait for it
        self.entered_connect = None  # optional asyncio.Event set when _connect starts
        self._ctrl = None

    # -- wiring -----------------------------------------------------------
    def install(self, ctrl):
        self._ctrl = ctrl

        async def _connect():
            self.connect_count += 1
            if self.entered_connect is not None:
                self.entered_connect.set()
            if self.connect_delay:
                await asyncio.sleep(self.connect_delay)
            if self.connect_errors:
                raise self.connect_errors.pop(0)
            self.connected_flag = True
            ctrl._client = self
            ctrl._session = self

        ctrl._connect = _connect
        ctrl._client = None
        ctrl._session = None
        return self

    # -- BleakClient-ish surface -----------------------------------------
    @property
    def is_connected(self):
        return self.connected_flag

    async def disconnect(self):
        self.disconnect_count += 1
        self.connected_flag = False

    # -- BleMeshSession-ish surface --------------------------------------
    async def authenticate(self):
        return True

    async def _record(self, action, target, value):
        if self.gate is not None:
            await self.gate.wait()
        if self.fail_next > 0:
            self.fail_next -= 1
            raise RuntimeError("simulated BLE failure")
        if action in self.fail_actions:
            raise RuntimeError(f"simulated {action} failure")
        self.calls.append({"action": action, "target": target, "value": value})

    async def set_power(self, target, on):
        await self._record("on" if on else "off", target, None)

    async def set_brightness(self, target, value):
        await self._record("bright", target, value)

    async def set_colour_temp(self, target, value):
        await self._record("temp", target, value)

    async def set_rgb(self, target, r, g, b):
        await self._record("rgb", target, [r, g, b])

    # -- test helpers ----------------------------------------------------
    def actions(self):
        return [(c["action"], c["target"], c["value"]) for c in self.calls]

    def clear(self):
        self.calls.clear()
