# Lampyrid

Local, cloud-free control of GE Cync (Telink BLE mesh) smart bulbs: provision them from scratch, drive them from the command line, or use the phone-friendly web app with profiles, PINs, groups, presets, custom colours and sunrise/sunset schedules.

No app, no cloud, no Wi-Fi — just Bluetooth LE and a single bulb acting as the mesh gateway.

> Not affiliated with, endorsed by, or sponsored by GE, Savant, or Telink.
> Cync, C by GE and Telink are trademarks of their respective owners.

## What's here

| Path | What it is |
|---|---|
| `cli.py` | command-line control of one bulb (unicast) or the whole mesh (broadcast) |
| `provision.py` | interactive bulk provisioner: adopts factory-fresh bulbs, lights each one a distinct colour while it asks you to name it, assigns mesh addresses |
| `web/server.py` + `web/static/` | the local-network web app (JSON API + single-page UI, PWA manifest/icons) |
| `tools/add_profile.py` | creates/updates web-app profiles with hashed PINs |
| `tools/make_icons.py` | regenerates the PWA icons (optional, needs Pillow) |
| `examples/bulbs.json` | annotated example config (placeholder credentials; the server and provisioner refuse to start with them) |
| `docs/address-0.md` | investigation of mesh address 0 in provisioning, and a safe test to run first |
| `docs/update.md` | laptop update and rollback steps |
| `docs/real-bulb-checklist.md` | short checklist for testing on real bulbs |
| `packaging/lampyrid-web.service` | systemd user unit template |

## How it works

Bulbs are a Bluetooth LE mesh built on Telink hardware. The first bulb is provisioned with a mesh name, a mesh password and a long-term key (LTK), and gets a 1–254 mesh address; further bulbs join the same mesh and learn each other's credentials. Once the mesh has been formed (power-cycle every bulb afterwards so they exchange routing info), one BLE connection to any bulb can reach the rest — unicast by mesh address or broadcast (`0xFFFF`).

Bulbs never report their state back (GATT notifications aren't offered and reads come back empty), so the web app remembers the last state it sent in `state.json` and shows that. If you change a bulb with the physical switch or another controller, the app won't know until it next sends a command.

The protocol and provisioning primitives come from the excellent [cync-lan-lib](https://github.com/Proxy-alt/cync-lan-lib) package by baudneo (`cync_lan`), which Lampyrid uses as a dependency. The provisioning handshake (AES-ECB credential writes, session keys) is that library's work; `provision.py` is an interactive wrapper around it.

## Requirements

- Linux with BlueZ and a working Bluetooth LE adapter (`bluetoothctl`, `hciconfig` are your friends)
- Python 3.12+
- For provisioning / direct BLE from the CLI or web app: an adapter on the machine that runs them. The web app must run on a machine that can reach at least one bulb over BLE (in practice: one of the machines in the house with Bluetooth).

## Install

```sh
git clone <your repo url> lampyrid
cd lampyrid
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Configure

```sh
mkdir -p ~/.config/lampyrid
cp examples/bulbs.json ~/.config/lampyrid/bulbs.json
chmod 600 ~/.config/lampyrid/bulbs.json
$EDITOR ~/.config/lampyrid/bulbs.json
```

Fields in `bulbs.json`:

- `mesh_name`, `mesh_password`, `ltk` — the mesh credentials **you choose**; every bulb must be provisioned with these. Treat them as the keys to your lights. `ltk` is 32 hex chars (16 bytes). The placeholder values from `examples/bulbs.json` (`change-me`, `change-me-too`, `00112233445566778899aabbccddeeff`) are refused at startup.
- `ble_address` — BLE MAC of the bulb that the web app keeps its connection to (the "gateway"); other bulbs are reached through the mesh. `provision.py` fills it with the first bulb you provision when it is missing or still the example value.
- `bulbs` — `{name: BLE MAC}`; `mesh_addresses` — `{name: 1..254}`.
- `web.port` — HTTP port (default 8765).
- `web.allow_net` — one CIDR or a list of CIDRs allowed to reach the app. Default when omitted: only private/loopback ranges (10/8, 172.16/12, 192.168/16, 127/8, ::1/128, fc00::/7).
- `mesh_addresses` must hold a whole number 1–254 for every named bulb; a missing or invalid address is reported and the command is refused (never treated as address 0).
- `location` — optional; `name`, `region`, `timezone`, `latitude`, `longitude`. Needed only for sunrise/sunset schedules (astral). Omit it and clock schedules still work; the system timezone is used.

The web app hot-reloads `bulbs.json` when it changes (new/renamed bulbs appear without a restart).

## Provisioning bulbs

Put every **unprovisioned** (factory-fresh, still named `telink_mesh1` / `Savant Device`) bulb within BLE range, then in a terminal:

```sh
.venv/bin/python provision.py            # or --scan to just list candidates
```

For each bulb found it authenticates with the factory default pairing credentials, writes your mesh name/password/LTK, assigns the next free mesh address (reconnecting and verifying), shows which colour the bulb is set to, and asks you for a name (blank skips it; one Ctrl-C quits at once and disconnects the bulb cleanly). `mesh_addresses`/`bulbs` are saved to your config; the log goes to `~/.local/state/lampyrid/provision.log`. If the address write fails the bulb is **not** saved (a later login does not prove the address was set). On success it drops the placeholder example bulb if present and fills `ble_address` when missing or example-valued. If a `lampyrid-web` systemd user service was running, it is stopped during provisioning and restarted afterwards; if it was not running, it is left stopped (`--scan` never starts it). `provision.py` depends on private helpers from `cync-lan`, which is pinned to 0.17.1 in `requirements.txt`.

After provisioning: **power-cycle every bulb once** (off for 3+ seconds, then on) and give them ~15 seconds so the mesh routes settle. Until that's done, commands may only reach the bulb you're connected to.

> The very first bulb: it needs a `bulbs.json` entry to exist, so create the config with your chosen mesh name/password/LTK first, and fill in `ble_address`/`bulbs`/`mesh_addresses` for it during/after provisioning.

## CLI

Value checks: brightness and white temperature are whole numbers 0–100; RGB is three whole numbers 0–255. Failures exit with code 1 (including a whole-mesh broadcast failure) and a named bulb with a missing or invalid mesh address is refused with a clear error instead of falling back to address 0.

```sh
.venv/bin/python cli.py --bulb living_room on
.venv/bin/python cli.py --bulb living_room bright 40
.venv/bin/python cli.py --bulb living_room temp 80      # 0 = cool white .. 100 = warm
.venv/bin/python cli.py --bulb living_room rgb 255 120 0
.venv/bin/python cli.py off                             # whole mesh via broadcast
```

## Web app

```sh
.venv/bin/python web/server.py
```

Open `http://<host-ip>:8765/` on your phone and "Add to Home screen" for a standalone PWA. Profiles, guest access, presets, colours, groups, layout, custom colour palette and schedules are stored as JSON in `~/.config/lampyrid/` (`bulbs.json`, `profiles.json`, `schedules.json`, `colors.json`, `groups.json`, `state.json`); override the directory with `LAMPYRID_CONFIG_DIR`.

There is no default profile — create at least one before first login:

```sh
.venv/bin/python tools/add_profile.py --id me --name Me --pin 1234
.venv/bin/python tools/add_profile.py --id guest --name Guest --restricted   # PIN-less guest, limited by "Configure guest access"
```

Run it as a user service: copy `packaging/lampyrid-web.service` to `~/.config/systemd/user/`, adjust the paths if your clone isn't `~/lampyrid`, then `systemctl --user enable --now lampyrid-web.service` and `loginctl enable-linger "$USER"`. Open `8765/tcp` in your firewall if one is on.

Features at a glance: per-bulb cards with on/off, brightness, white temp, standard + custom RGB swatches; one shared BLE session with reconnect; **groups** (a bulb can be in several; group boxes carry their own controls and rows expand to the real bulb card; move via long-press/⋯ menu or desktop drag-and-drop); **presets** per profile (save the current state of chosen bulbs or whole groups); **schedules** (clock or sunrise/sunset with offsets, 5-minute catch-up, optional brightness ramps, conflict warnings, targets: all / bulb / group / preset); **profiles** with PINs and per-profile presets, a restricted **guest** profile whose limits are enforced server-side (all on/off, allowed bulbs, allowed groups). State is remembered across restarts.

Behaviour worth knowing:

- **Login:** the profile picker is loaded from the small public `/api/public` endpoint; every other API route needs `X-Lampyrid-Token`. Profiles can also have a PIN (4–8 digits, entered on an on-screen keypad with an OK key). Changing a PIN needs the current PIN and the same attempt limit as unlocking. Sessions end when a profile's PIN or restricted flag is changed or removed outside the app, and changing a PIN ends the profile's other sessions. After 5 wrong PINs for the same profile and client address, unlocking is blocked for 30 seconds, doubling up to 15 minutes; the error shows the wait in seconds. Guests never receive schedules.
- **Commands and schedules:** every accepted manual command, preset apply, schedule run/retry is remembered with the time it was accepted; if a newer command changes one bulb while a multi-bulb operation is waiting for Bluetooth, only that bulb is skipped and the rest still run. Fades are cancelled by newer commands; a failed schedule is retried inside the 5-minute catch-up window, skipping only bulbs changed since the failure. Schedules with bad times/actions are listed as invalid and skipped (logged once until changed) instead of breaking the page. A bulb with a missing/invalid mesh address is skipped in groups, presets and schedules (logged once, not retried) while a direct command to it still returns an error.
- **Fades and remembered brightness:** fades step about once per second (at most 600 steps), so a 1-minute fade rises or falls in small, smooth increments. A fade-on sets 1% brightness and the colour/white first, then ramps up — it does not send full power first, avoiding a bright flash. A fade-off remembers each bulb's pre-fade brightness and restores it the next time the bulb is turned on; bulbs already recorded as off are not faded. In-progress fade-offs are saved to `fade_state.json` with their end time: after a restart the fade continues if time remains, a fade that ended less than 5 minutes ago gets a final `off`, and older ones are left alone. A failed final `off` is retried for up to 5 minutes unless a newer command touches that bulb.
- **Files:** a damaged rebuildable file (`state.json`, `saved_brightness.json`, `fade_state.json`, `fired.json`) is renamed with a `.damaged` suffix and recreated fresh; damaged `profiles.json`/`schedules.json`/`groups.json`/`colors.json` (or a `bulbs.json` with valid JSON but the wrong structure) are kept, logged once, and never overwritten. Config changes (including `ble_address`) are hot-reloaded by the scheduler and open pages.

## Security notes

- Anyone in BLE range of your bulbs who has your mesh name/password/LTK can control them; the physical switch is your only other control. Take the mesh credentials seriously (0600 config, don't commit it).
- The web app is meant for a trusted LAN. It binds `0.0.0.0` on the configured port, refuses non-private source addresses unless you widen `allow_net`, and requires a profile token (`X-Lampyrid-Token`) for every `/api/*` request except `/api/unlock` and `/api/public`. There is no TLS — keep it on LAN/VPN only, or put it behind a reverse proxy with HTTPS.
- **Reverse proxy caveat:** behind a reverse proxy the server only sees the proxy's own address (often `127.0.0.1`), so `allow_net` cannot tell clients apart and effectively stops filtering. `X-Forwarded-For` / `Forwarded` / `X-Real-IP` headers are deliberately ignored and not trusted for access control. If you use a proxy, let the proxy do the client IP filtering (and TLS) and keep the backend reachable only by the proxy; Lampyrid has no built-in proxy support.
- PINs are stored as PBKDF2-SHA256 hashes (100k iterations, per-profile salt); tokens are random, live in memory, and carry a fingerprint of the profile's PIN hash and restriction, so restarting the server or changing a profile outside the app logs people out. PIN guessing is rate-limited per profile and client address (HTTP 429 with `Retry-After`).
- Credentials and PINs are never logged.

## Testing

The test suite uses a fake Bluetooth session (`tests/fakes.py`), a throwaway
config folder, and never touches an adapter or a real bulb:

```sh
.venv/bin/pip install pytest
.venv/bin/python -m pytest -q
```

The suite covers command validation, the PIN limiter and keypad behaviour,
schedules (timezones, midnight-crossing offsets, retries, invalid entries),
fades (resume, retry, remembered brightness, partial cancel), config reload
and damaged-file handling, the API access matrix, and provisioning/CLI logic
with fakes. `tests/test_index_js_syntax.py` parses the inline page script with
`node --check` when Node is installed.

## Credits

- [cync-lan-lib](https://github.com/Proxy-alt/cync-lan-lib) (MIT) — BLE mesh protocol, packet codec, provisioning primitives
- [bleak](https://github.com/hbldh/bleak) (MIT) — BLE access
- [aiohttp](https://github.com/aio-libs/aiohttp) (Apache-2.0) — web server
- [astral](https://github.com/sffjunkie/astral) (Apache-2.0) — sun times

## License

AGPL-3.0. See [LICENSE](LICENSE). This is a hobby project, provided as-is with no warranty; use it at your own risk.
