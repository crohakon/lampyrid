#!/usr/bin/env python3
"""Lampyrid CLI - direct BLE control of GE Cync / Telink-mesh bulbs, no cloud.

Usage:
  lampyrid [--bulb NAME|all] on|off
  lampyrid [--bulb NAME|all] bright <0-100>
  lampyrid [--bulb NAME|all] temp <0-100>
  lampyrid [--bulb NAME|all] rgb <0-255> <0-255> <0-255>

Without --bulb the command is broadcast to the whole mesh (0xFFFF) through the
primary bulb. Config: ~/.config/lampyrid/bulbs.json (override the directory
with LAMPYRID_CONFIG_DIR).
"""
import argparse, asyncio, json, os, sys
from pathlib import Path
from bleak import BleakScanner, BleakClient
from cync_lan.ble_mesh import BleMeshSession, BleMeshError

CONF_DIR = Path(os.environ.get("LAMPYRID_CONFIG_DIR") or (Path.home() / ".config" / "lampyrid"))
CFG = CONF_DIR / "bulbs.json"


async def connect(addr, timeout=15.0):
    """Scan and connect. Keeps the BlueZ scanner alive through the connect:
    after a power cycle the bulb is not in BlueZ's device cache and a scan
    that stops first makes BleakClient fail with 'device not found'."""
    found = asyncio.Event()
    box = {}

    def cb(dev, adv):
        if dev.address.upper() == addr.upper() and "dev" not in box:
            box["dev"] = dev
            found.set()

    scanner = BleakScanner(detection_callback=cb)
    await scanner.start()
    try:
        await asyncio.wait_for(found.wait(), timeout)
    except asyncio.TimeoutError:
        await scanner.stop()
        raise RuntimeError(f"bulb {addr} not found (powered on? in range?)")
    try:
        client = BleakClient(box["dev"], timeout=25)
        await client.connect()
    finally:
        await scanner.stop()
    return client


async def command_bulb(name, addr, target, args, cfg):
    client = await connect(addr)
    try:
        s = BleMeshSession(client, addr, cfg["mesh_name"], cfg["mesh_password"])
        if not await s.authenticate():
            raise RuntimeError(f"{name}: mesh mutual auth failed")
        cmd = args.cmd
        if cmd == "on":
            await s.set_power(target, True)
        elif cmd == "off":
            await s.set_power(target, False)
        elif cmd == "bright":
            await s.set_brightness(target, args.a)
        elif cmd == "temp":
            await s.set_colour_temp(target, args.a)
        elif cmd == "rgb":
            await s.set_rgb(target, args.a, args.b, args.c)
        elif cmd == "status":
            def on_status(st):
                for x in st:
                    print(name, x)
            try:
                await s.subscribe(on_status)
                await asyncio.sleep(3)
            except BleMeshError as e:
                print(f"{name}: subscribe: {e}")
        await asyncio.sleep(0.4)
    finally:
        try:
            await client.disconnect()
        except Exception:
            pass


async def run(argv):
    p = argparse.ArgumentParser(prog="lampyrid")
    p.add_argument("--bulb", default="all", help="bulb name from config, or 'all'")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("on")
    sub.add_parser("off")
    sub.add_parser("status")
    for name, n in (("bright", 1), ("temp", 1), ("rgb", 3)):
        sp = sub.add_parser(name)
        for v in "abc"[:n]:
            sp.add_argument(v, type=int)
    args = p.parse_args(argv)
    if args.cmd in ("bright", "temp") and not 0 <= args.a <= 100:
        p.error(f"{args.cmd} value must be 0-100")
    if args.cmd == "rgb" and any(not 0 <= v <= 255 for v in (args.a, args.b, args.c)):
        p.error("rgb values must be 0-255")

    cfg = json.loads(CFG.read_text())
    bulbs = cfg.get("bulbs", {})
    addrs = cfg.get("mesh_addresses", {})
    if not bulbs:
        raise SystemExit("no bulbs configured in " + str(CFG))
    if args.bulb == "all":
        # one BLE connection, broadcast 0xFFFF to the whole mesh (relay confirmed
        # after both bulbs have been power-cycled since their address assignment)
        primary = cfg.get("ble_address") or next(iter(bulbs.values()))
        try:
            await command_bulb("all", primary, 0xFFFF, args, cfg)
            print(f"all: {args.cmd} ok (broadcast 0xFFFF via {primary})")
        except Exception as e:
            print(f"all: FAILED: {type(e).__name__}: {e}")
            raise SystemExit(1)
        return
    if args.bulb not in bulbs:
        raise SystemExit(f"unknown bulb {args.bulb!r}; configured: {list(bulbs)}")
    name = args.bulb
    raw = addrs.get(name)
    target = None
    if raw is not None and not isinstance(raw, bool):
        try:
            target = int(raw)
        except (TypeError, ValueError):
            target = None
    if target is None:
        print(f"{name}: missing or invalid mesh address ({raw!r}) in mesh_addresses; "
              "fix bulbs.json (address must be 1-65534)", file=sys.stderr)
        raise SystemExit(1)
    if not 1 <= target <= 0xFFFE:
        print(f"{name}: mesh address {target} is out of range; must be 1-65534",
              file=sys.stderr)
        raise SystemExit(1)
    try:
        await command_bulb(name, bulbs[name], target, args, cfg)
        print(f"{name}: {args.cmd} ok (mesh address {target})")
    except Exception as e:
        print(f"{name}: FAILED: {type(e).__name__}: {e}")
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(run(sys.argv[1:]))
