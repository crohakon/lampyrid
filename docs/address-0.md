# Address 0 in `provision.py` — investigation (Phase 5.7, no code change)

`provision.py` sends every command while naming a bulb to target `0x0000`:
`paint()` (power on, brightness, RGB, white) and the address write
`await s.send(0x0000, 0xE0, struct.pack("<H", addr))`. The review asked
whether 0 means "the bulb on this link" (provision.py's assumption) or
"broadcast to every bulb" (what the `cync-lan` notes say), because if it is
broadcast the `0xE0` write could change the address of other bulbs.

## What the installed library (cync-lan 0.17.1) shows

- `cync_lan/ble_mesh.py`, `build_command()` docstring:

  > `target` is a mesh device id ... **0 is the broadcast address** and
  > commands every device on the mesh at once; callers wanting one device
  > must not pass it by accident.

  There is no special-casing of target 0 in `send()`: it encrypts with the
  connected bulb's BLE address as source and writes the packet to the
  control characteristic; the target byte goes on the wire as given.
- `cync_lan/ble_mesh.py`, `SELF_ADDRESS = 0` (just above `_PAIRING_OPCODE`):

  > `TelinkBleDeviceController.m14192x` resolves a null target to
  > `MeshAddress.c(deviceId.index)`, and a freshly discovered device's index
  > is 0 - the SELF_ADDRESS sentinel. Numerically the same as the broadcast
  > address `build_command` warns about, and safe here for the reason that
  > warning does not cover: an unprovisioned device is the only one on the
  > link, so "everyone" and "you" are the same set.

  So the library itself treats 0 as "self" **only** for a freshly discovered,
  unprovisioned device that is alone on the link, and explicitly says it is
  the same number as broadcast.
- Status parsing in the same file ignores devices reporting with address 0:
  "Address 0 is the broadcast sentinel and never a real reporter."

## What that means for provision.py

- For a **factory-fresh** bulb (the `0x0D` handoff path) the library's
  justification mostly holds: it has just received our credentials and has no
  relay/neighbours yet, so "everyone" is effectively just that bulb.
- For the **"already on our mesh, no address yet"** path (bootstrap `0x0E`,
  half-provisioned bulb, comment in `scan_bulbs`) the bulb already has our
  mesh credentials and may relay to other bulbs. The library's "only one on
  the link" assumption no longer clearly holds. If 0 is broadcast on the
  wire, then:
  - `paint(..., 0x0000, ...)` could briefly recolour/power other bulbs, and
  - `send(0x0000, 0xE0, addr)` could tell **every reachable bulb** to take
    address `addr`, i.e. change the addresses of bulbs that already work.

  Nothing in the library or in Lampyrid's fire-and-forget transport proves
  which firmware behaviour applies; there is no ack and no readback.

## Proposed safe test for Joe (do not run automatically)

Goal: learn whether target 0 reaches other bulbs without risking the real
mesh's addresses.

1. **Back up** `~/.config/lampyrid/bulbs.json` (and note every bulb's label,
   MAC and mesh address).
2. Isolate: power off (wall switch) every bulb except one known spare (e.g.
   `spare_bedroom`, address 4) and the bulb to be named. Keep them in one
   room. Note the spare's current colour.
3. **Colour probe first (no address writes):** connect to the unaddressed
   bulb and send `set_rgb(0x0000, 255, 0, 0)` (what `paint()` does).
   - If the spare also turns red → target 0 is broadcast over the mesh, and
     the `0xE0` write must not be sent to 0. Stop here.
   - If only the unaddressed bulb turns red → 0 behaved as self for this
     setup; continue.
4. **Address-write probe (only if step 3 was safe):** with the same isolated
   pair, send `0xE0` with a new address (e.g. 9) to target 0; then power
   (unicast) address 4 and address 9 separately to see which bulb responds.
   If bulb 4 no longer answers at 4, its address was changed → stop and
   revert the spare by re-sending `0xE0` with 4 to it while connected.
5. Only after the probe passes should real provisioning use target 0 for the
   `0xE0` write; until then, provisioning real existing bulbs with the
   half-provisioned path carries this risk.

No code was changed for this item.
