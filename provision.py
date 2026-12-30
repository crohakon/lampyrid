#!/usr/bin/env python3
"""Lampyrid provisioner - adopt factory-fresh GE Cync (Telink mesh) bulbs over BLE.

Run on a machine that has a Bluetooth adapter (must be within BLE range of the
new bulbs), in a real terminal:
    python provision.py
Add --scan to only list what would be provisioned and exit.

For each unprovisioned bulb found it:
  1. connects + authenticates (does the credential handoff if factory-fresh,
     skips it if the bulb is already on our mesh)
  2. turns that bulb a distinct colour so you can see which one is being named
  3. asks for its name on the terminal (lowercase, underscores: porch, kitchen_2)
  4. assigns the next free mesh address, reconnects, verifies, and turns it white
  5. saves bulbs + mesh_addresses to ~/.config/lampyrid/bulbs.json (the web app hot-reloads)

The lampyrid-web systemd user service (if present) is stopped while provisioning
(avoids two BLE centrals fighting) and restarted at the end.
Afterwards: power-cycle EVERY bulb (off 3+ s, on) once so the mesh relays.
"""
import argparse
import asyncio
import json
import os
import re
import signal
import struct
import subprocess
import sys
import time
from pathlib import Path

from bleak import BleakClient, BleakScanner
from cync_lan.ble_provision import (
    PAIRING_CHAR_UUID, FACTORY_DEFAULT_PAIRING_WRITE, FACTORY_MESH_NAME,
    FACTORY_MESH_PASSWORD, R_APP, DEFAULT_LTK, _aes_ecb_encrypt, _pad16,
    derive_session_key, verify_pairing_response,
)
from cync_lan.ble_mesh import BleMeshSession

CONF_DIR = Path(os.environ.get("LAMPYRID_CONFIG_DIR") or (Path.home() / ".config" / "lampyrid"))
CFG = CONF_DIR / "bulbs.json"
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state")) / "lampyrid"
LOG = STATE_DIR / "provision.log"

# distinct colours, cycled if there are more bulbs than colours
COLORS = [
    ("RED", (255, 0, 0)), ("GREEN", (0, 220, 60)), ("BLUE", (0, 60, 255)),
    ("YELLOW", (255, 210, 0)), ("PURPLE", (160, 40, 255)), ("ORANGE", (255, 110, 0)),
    ("CYAN", (0, 200, 255)), ("PINK", (255, 40, 120)),
]
FRESH_NAMES = {FACTORY_MESH_NAME, "Savant Device", ""}
EXAMPLE_BLE_ADDRESS = "AA:BB:CC:DD:EE:01"
EXAMPLE_CREDENTIALS = {"mesh_name": "change-me", "mesh_password": "change-me-too",
                       "ltk": "00112233445566778899aabbccddeeff"}


def check_credentials(cfg):
    """Refuse to run with the placeholder credentials from examples/bulbs.json."""
    for key, bad in EXAMPLE_CREDENTIALS.items():
        val = str(cfg.get(key) or "").strip().lower()
        if val == bad:
            raise SystemExit(
                f"refusing to start: {key} is still the example value ({bad!r}); "
                "set real mesh credentials in bulbs.json")


def log(*a):
    msg = " ".join(str(x) for x in a)
    print(msg, flush=True)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def _svc_env():
    env = dict(os.environ)
    env.setdefault("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    env.setdefault("DBUS_SESSION_BUS_ADDRESS", f"unix:path={env['XDG_RUNTIME_DIR']}/bus")
    return env


def svc_is_active():
    """True if lampyrid-web.service is currently running for this user."""
    try:
        r = subprocess.run(["systemctl", "--user", "is-active", "lampyrid-web.service"],
                           env=_svc_env(), timeout=20, check=False,
                           capture_output=True, text=True)
        return r.returncode == 0 and r.stdout.strip() == "active"
    except Exception:  # noqa: BLE001
        return False


def svc(action):
    try:
        subprocess.run(["systemctl", "--user", action, "lampyrid-web.service"],
                       env=_svc_env(), timeout=20, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:  # noqa: BLE001
        log("  (service", action, "failed:", e, ")")


def save_cfg(cfg):
    tmp = CFG.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2))
    os.chmod(tmp, 0o600)
    os.replace(tmp, CFG)


def next_free_addr(cfg):
    used = set((cfg.get("mesh_addresses") or {}).values())
    n = 1
    while n in used and n <= 254:
        n += 1
    if n > 254:
        raise RuntimeError("no free mesh addresses")
    return n


def cred_write(opcode, value, sk):
    return bytes([opcode]) + _aes_ecb_encrypt(sk, _pad16(value))


async def scan_bulbs(cfg, seconds=9):
    """Return (candidates, ignored). Candidates are unprovisioned bulbs that look
    like ours: factory-fresh (telink_mesh1 / Savant Device) or already on our mesh."""
    seen = {}

    def cb(d, adv):
        if 0x0211 not in (adv.manufacturer_data or {}):
            return
        mac = d.address.upper()
        name = adv.local_name or d.name or ""
        rssi = getattr(adv, "rssi", -127)
        prev = seen.get(mac)
        if prev is None or rssi > prev["rssi"]:
            seen[mac] = {"mac": mac, "name": name, "rssi": rssi}

    sc = BleakScanner(detection_callback=cb)
    await sc.start()
    await asyncio.sleep(seconds)
    await sc.stop()

    known = {m.upper() for m in (cfg.get("bulbs") or {}).values()}
    cands, ignored = [], []
    for b in seen.values():
        if b["mac"] in known:
            continue
        if b["name"] == cfg.get("mesh_name"):
            b["state"] = "on our mesh, no address yet"
            cands.append(b)
        elif b["name"] in FRESH_NAMES:
            b["state"] = "factory-fresh"
            cands.append(b)
        else:
            b["state"] = f"other mesh ({b['name']})"
            ignored.append(b)
    cands.sort(key=lambda b: -b["rssi"])
    return cands, ignored


async def connect(addr, timeout=25.0):
    found = asyncio.Event()
    box = {}

    def cb(d, _adv):
        if d.address.upper() == addr.upper() and "d" not in box:
            box["d"] = d
            found.set()

    sc = BleakScanner(detection_callback=cb)
    await sc.start()
    try:
        await asyncio.wait_for(found.wait(), timeout)
        last = None
        for _ in range(4):
            try:
                c = BleakClient(box["d"], timeout=30)
                await c.connect()
                return c
            except Exception as e:  # noqa: BLE001
                last = e
                await asyncio.sleep(1.5)
        raise last
    finally:
        await sc.stop()


async def disconnect(c):
    try:
        await c.disconnect()
    except Exception:
        pass


async def req_session(cfg, mac, retries=3):
    """Fresh connect + mesh auth with our credentials. Returns (client, session, ok)."""
    last = None
    for i in range(retries):
        try:
            c = await connect(mac)
            s = BleMeshSession(c, mac, cfg["mesh_name"], cfg["mesh_password"])
            ok = await s.authenticate()
            if ok:
                return c, s, True
            await disconnect(c)
        except Exception as e:  # noqa: BLE001
            last = e
        await asyncio.sleep(2.0)
    if last:
        log("  (session failed:", type(last).__name__, last, ")")
    return None, None, False


async def get_session(cfg, mac):
    """Connect and prepare the bulb: factory-fresh -> credential handoff;
    already ours -> just auth. Returns (client, session, ok)."""
    c = await connect(mac)
    first = None
    try:
        await c.write_gatt_char(PAIRING_CHAR_UUID, FACTORY_DEFAULT_PAIRING_WRITE, response=True)
        await asyncio.sleep(0.4)
        resp = bytes(await c.read_gatt_char(PAIRING_CHAR_UUID))
        first = resp[0] if resp else None
        log("  bootstrap first byte:", hex(first) if first is not None else None)
    except Exception as e:  # noqa: BLE001
        log("  bootstrap error:", type(e).__name__, e)

    if first == 0x0D:
        log("  factory-fresh: checking proof =",
            verify_pairing_response(FACTORY_MESH_NAME, FACTORY_MESH_PASSWORD, resp))
        sk = derive_session_key(FACTORY_MESH_NAME, FACTORY_MESH_PASSWORD, R_APP, resp[1:9])
        ltk = bytes.fromhex(cfg["ltk"]) if cfg.get("ltk") else DEFAULT_LTK
        for op, val, kind in ((4, cfg["mesh_name"].encode(), "name"),
                              (5, cfg["mesh_password"].encode(), "password"), (6, ltk, "ltk")):
            await c.write_gatt_char(PAIRING_CHAR_UUID, cred_write(op, val, sk), response=True)
            await asyncio.sleep(0.3)
            log("  wrote", kind)
        await asyncio.sleep(0.5)
        confirm = bytes(await c.read_gatt_char(PAIRING_CHAR_UUID))
        log("  confirm:", hex(confirm[0]) if confirm else None)
        await disconnect(c)
        if not confirm or confirm[0] != 0x07:
            return None, None, False
        await asyncio.sleep(2.5)      # bulb reboots after creds
        return await req_session(cfg, mac)

    # already on our mesh (0x0E) or bootstrap didn't apply -> authenticate as-is
    s = BleMeshSession(c, mac, cfg["mesh_name"], cfg["mesh_password"])
    try:
        ok = await s.authenticate()
    except Exception as e:  # noqa: BLE001
        log("  authenticate failed:", type(e).__name__, e)
        ok = False
    if ok:
        return c, s, True
    await disconnect(c)
    return await req_session(cfg, mac)


async def paint(s, target, rgb):
    """Power on + full brightness at rgb (target 0x0000 = the bulb on the link)."""
    await s.set_power(target, True)
    await asyncio.sleep(0.3)
    await s.set_brightness(target, 100)
    await asyncio.sleep(0.2)
    await s.set_rgb(target, rgb[0], rgb[1], rgb[2])
    await asyncio.sleep(0.3)


def _read_line(prompt):
    """input() with the default SIGINT handler so Ctrl-C aborts at once.

    asyncio.run() installs a handler that only cancels the task, which leaves
    a blocking input() needing Enter before it notices. The previous handler
    is restored as soon as input() returns or raises.
    """
    old = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        return input(prompt)
    finally:
        signal.signal(signal.SIGINT, old)


def ask_name(cfg, cname):
    while True:
        try:
            raw = _read_line(f"\n>>> {cname} bulb - type its name (blank=stop naming, Ctrl-C=quit): ")
        except EOFError:
            return None
        name = re.sub(r"\s+", "_", raw.strip().lower())
        if not name:
            return None
        if not re.fullmatch(r"[a-z0-9_]{1,24}", name):
            print("   use only a-z, 0-9 and _ (max 24 chars)")
            continue
        if name == "all":
            print("   'all' is reserved")
            continue
        if name in (cfg.get("bulbs") or {}):
            print(f"   '{name}' already exists in the config")
            continue
        return name


async def provision_one(cfg, b, cname, rgb):
    mac = b["mac"]
    log(f"connecting to {mac} ({b['rssi']} dBm)...")
    c, s, ok = await get_session(cfg, mac)
    if not ok:
        log("  could not authenticate - skipping this bulb")
        if c:
            await disconnect(c)
        return None
    try:
        await paint(s, 0x0000, rgb)
    except Exception as e:  # noqa: BLE001
        log("  colour failed:", type(e).__name__, e)
        await disconnect(c)
        return None
    log(f"  -> bulb is {cname} {rgb} now. Find the {cname} light!")

    try:
        name = ask_name(cfg, cname)
    except KeyboardInterrupt:
        log("  stopped by user; disconnecting")
        await disconnect(c)
        raise
    if not name:
        log("  left unnamed; turning it white again")
        try:
            await paint(s, 0x0000, (255, 255, 255))
        except Exception:
            pass
        await disconnect(c)
        return None

    # reconnect fresh (the user may have taken a while typing)
    await disconnect(c)
    await asyncio.sleep(1.0)
    c, s, ok = await req_session(cfg, mac)
    if not ok:
        log("  re-auth after naming failed - bulb left unchanged (credentials are set)")
        return None

    addr = next_free_addr(cfg)
    addr_ok = False
    try:
        await s.send(0x0000, 0xE0, struct.pack("<H", addr))
        log(f"  set-address {addr} sent")
        addr_ok = True
    except Exception as e:  # noqa: BLE001
        log("  set-address error:", type(e).__name__, e)
    await disconnect(c)
    if not addr_ok:
        log("  address write FAILED - NOT saving this bulb; a successful login "
            "afterwards does not prove the address was set")
        return None
    await asyncio.sleep(2.5)

    # verify + make it white so the next colour is unambiguous
    for attempt in range(4):
        c, s, ok = await req_session(cfg, mac)
        if ok:
            log(f"  verify reconnect {attempt + 1}: auth verified = True")
            try:
                await s.set_power(addr, True)
                await asyncio.sleep(0.3)
                await s.set_colour_temp(addr, 50)
                await asyncio.sleep(0.3)
            except Exception as e:  # noqa: BLE001
                log("  white restore failed:", type(e).__name__, e)
            await disconnect(c)
            break
        await asyncio.sleep(2.0)
    else:
        log("  WARNING: auth after address write never verified; saving anyway")

    cfg.setdefault("bulbs", {})[name] = mac
    cfg.setdefault("mesh_addresses", {})[name] = addr
    # drop the placeholder example bulb entry if it is still there
    for bname, bmac in list(cfg["bulbs"].items()):
        if bname != name and str(bmac).upper() == EXAMPLE_BLE_ADDRESS:
            cfg["bulbs"].pop(bname, None)
            (cfg.get("mesh_addresses") or {}).pop(bname, None)
    # the gateway bulb must be filled in if missing or still the example value
    if not cfg.get("ble_address") or str(cfg["ble_address"]).upper() == EXAMPLE_BLE_ADDRESS:
        cfg["ble_address"] = mac
    save_cfg(cfg)
    log(f"  SAVED: {name} = {mac} address {addr}")
    return name, addr


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scan", action="store_true", help="only list unprovisioned bulbs, then exit")
    args = ap.parse_args()

    if not sys.stdin.isatty() and not args.scan:
        raise SystemExit("needs an interactive terminal (run it directly / with ssh -t)")
    if not CFG.exists():
        raise SystemExit(f"config not found: {CFG}")
    cfg = json.loads(CFG.read_text())
    check_credentials(cfg)
    log("=== provisioning run started", "(scan only)" if args.scan else "")

    was_active = svc_is_active()
    if was_active:
        svc("stop")
    try:
        log("scanning for unprovisioned bulbs (9 s)...")
        cands, ignored = await scan_bulbs(cfg)
        for b in ignored:
            log(f"  ignored {b['mac']} {b['rssi']} dBm - {b['state']}")
        if not cands:
            log("no new/factory-fresh bulbs found.")
            log("  - make sure the new bulbs are powered on, and factory-fresh (or reset)")
            log("  - factory reset: off 5s, on 8s, off 2s, then on-8s/off-2s five more times (flashes 3x)")
            log("  - the laptop needs to be within ~5 m of the bulb")
            return
        log(f"found {len(cands)} non-configured bulb(s):")
        for i, b in enumerate(cands):
            log(f"  [{i + 1}] {b['mac']}  {b['rssi']} dBm  {b['state']}")
        if args.scan:
            return

        _read_line("\nPress Enter to start (I will name bulbs one by one; Ctrl-C aborts): ")
        added = []
        for i, b in enumerate(cands):
            cname, rgb = COLORS[i % len(COLORS)]
            log(f"\n--- bulb {i + 1}/{len(cands)}: {b['mac']} ({b['rssi']} dBm) -> {cname}")
            try:
                res = await provision_one(cfg, b, cname, rgb)
            except KeyboardInterrupt:
                log("\nstopped by user")
                break
            if res:
                added.append(res)

        if added:
            log("\nDONE - added:")
            for name, addr in added:
                log(f"  {name}: address {addr}")
            log("NEXT: power-cycle EVERY bulb once (off 3+ s, then on), wait ~15 s.")
            log("The web app picks the new bulbs up from the config within seconds.")
        else:
            log("\nno bulbs were added.")
    finally:
        if was_active:
            svc("start")
            log("lampyrid-web service restarted (phone browsers need the PIN again)")
        else:
            log("lampyrid-web service was not running; left stopped")


if __name__ == "__main__":
    asyncio.run(main())
