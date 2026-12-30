#!/usr/bin/env python
"""Lampyrid - local-network web app for GE Cync (Telink mesh) bulbs, over BLE.

Serves the phone-friendly control page + JSON API (default port 8765).
Features: multi-bulb control, profiles with PINs + presets (per-bulb and
whole-house scenes), groups, custom colours, shared schedules (clock or
sunrise/sunset, optional brightness ramps, conflicts, 5-min catch-up).

Data lives in ~/.config/lampyrid/ (override with LAMPYRID_CONFIG_DIR).
Run: python web/server.py
"""
import asyncio
import hashlib
import ipaddress
import json
import logging
import math
import os
import secrets
import time
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from aiohttp import web
from bleak import BleakScanner, BleakClient

from cync_lan.ble_mesh import BleMeshSession

from astral import LocationInfo
from astral.sun import sun as astral_sun

CONF_DIR = Path(os.environ.get("LAMPYRID_CONFIG_DIR") or (Path.home() / ".config" / "lampyrid"))
CFG = CONF_DIR / "bulbs.json"
PROFILES_FILE = CONF_DIR / "profiles.json"
SCHEDULES_FILE = CONF_DIR / "schedules.json"
COLORS_FILE = CONF_DIR / "colors.json"
STATE_FILE = CONF_DIR / "state.json"
GROUPS_FILE = CONF_DIR / "groups.json"
SAVED_BRIGHTNESS_FILE = CONF_DIR / "saved_brightness.json"  # fade-off memory
FADE_STATE_FILE = CONF_DIR / "fade_state.json"            # fade-offs in progress
FIRED_FILE = CONF_DIR / "fired.json"   # schedules that already ran (survives restart)
STATIC = Path(__file__).resolve().parent / "static"
DEFAULT_PORT = 8765
# When bulbs.json has no "web": {"allow_net": ...}, only private/loopback ranges
# may reach the app.
DEFAULT_ALLOW_NET = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8",
                     "::1/128", "fc00::/7")
GRACE_SECONDS = 300          # schedule catch-up window
SCHEDULE_TICK = 5.0          # scheduler loop interval
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
PIN_MAX_FAILS = 5            # misses before the first block
PIN_BASE_BLOCK = 30          # seconds blocked after the 5th miss
PIN_MAX_BLOCK = 900          # 15 minutes cap
PIN_MAX_ENTRIES = 1024       # bound on the (profile, client) tracking table
FIRED_RETENTION = 2 * 86400  # seconds a completed schedule run is remembered
EXAMPLE_CREDENTIALS = {"mesh_name": "change-me", "mesh_password": "change-me-too",
                       "ltk": "00112233445566778899aabbccddeeff"}


def check_mesh_credentials(cfg):
    """Refuse to start with the placeholder credentials from examples/bulbs.json."""
    for key, bad in EXAMPLE_CREDENTIALS.items():
        val = str(cfg.get(key) or "").strip().lower()
        if val == bad:
            raise SystemExit(
                f"refusing to start: {key} is still the example value ({bad!r}); "
                "set real mesh credentials in bulbs.json")
OFF_RETRY_SECONDS = 5.0     # wait between retries of a failed final fade-off
OFF_RETRY_WINDOW = 300.0    # keep retrying a failed final off for up to 5 minutes

log = logging.getLogger("lampyrid")
_damaged_logged = {}   # data file path -> signature of the last damage logged


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _hash_pin(pin: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 100_000).hex()


class PinLimiter:
    """Lockout for PIN guesses, keyed by (profile id, client address).

    After PIN_MAX_FAILS misses the key is blocked for PIN_BASE_BLOCK seconds;
    each further miss doubles the block up to PIN_MAX_BLOCK. A successful
    unlock clears the key. The table is bounded: expired entries are pruned
    and, if still full, the oldest entry is dropped.
    """

    def __init__(self, clock=time.monotonic, max_entries=PIN_MAX_ENTRIES):
        self.clock = clock
        self.max_entries = max_entries
        self._entries = {}   # key -> {"fails": int, "blocked_until": float, "last": float}

    def retry_after(self, key) -> int:
        """Seconds the key is still blocked for (0 = not blocked)."""
        e = self._entries.get(key)
        if not e:
            return 0
        left = e["blocked_until"] - self.clock()
        return int(math.ceil(left)) if left > 0 else 0

    def is_full(self, key) -> bool:
        """True if key is untracked and the table is full of active blocks."""
        if key in self._entries or len(self._entries) < self.max_entries:
            return False
        now = self.clock()
        return all(e["blocked_until"] > now for e in self._entries.values())

    def soonest_retry_after(self) -> int:
        """Seconds until the earliest active block expires (0 if none)."""
        now = self.clock()
        left = [e["blocked_until"] - now for e in self._entries.values()
                if e["blocked_until"] > now]
        return int(math.ceil(min(left))) if left else 0

    def fail(self, key):
        """Record a miss. Returns seconds blocked, or None if the table is full
        of active blocks (the new key was not tracked)."""
        now = self.clock()
        e = self._entries.get(key)
        if e is None:
            if len(self._entries) >= self.max_entries and not self._prune(now):
                # Table is full of active blocks: never evict one to make room.
                return None
            e = self._entries[key] = {"fails": 0, "blocked_until": 0.0, "last": now}
        e["fails"] += 1
        e["last"] = now
        if e["fails"] >= PIN_MAX_FAILS:
            delay = min(PIN_MAX_BLOCK,
                        PIN_BASE_BLOCK * (2 ** (e["fails"] - PIN_MAX_FAILS)))
            e["blocked_until"] = now + delay
        return self.retry_after(key)

    def success(self, key):
        self._entries.pop(key, None)

    def _prune(self, now) -> bool:
        """Make room: drop expired entries, then the oldest unblocked ones.

        Entries that are still blocked are never evicted, so an active block
        survives the table filling up. Returns False if every entry is blocked.
        """
        for k in [k for k, e in self._entries.items()
                  if e["blocked_until"] <= now and now - e["last"] > PIN_BASE_BLOCK]:
            self._entries.pop(k, None)
        while len(self._entries) >= self.max_entries:
            free = [k for k, e in self._entries.items() if e["blocked_until"] <= now]
            if not free:
                return False
            oldest = min(free, key=lambda k: self._entries[k]["last"])
            self._entries.pop(oldest, None)
        return True


def _read_json(path: Path, default, rebuildable=False):
    """Read JSON; a missing file gives defaults.

    A damaged file is logged and defaults are returned. If it is rebuildable
    (state, brightness memory, fade state, fired runs) the damaged file is
    renamed to '<name>.damaged' so a fresh one can be written; otherwise the
    damaged file is kept and _write_json refuses to overwrite it.
    """
    try:
        data = json.loads(path.read_text())
        _damaged_logged.pop(str(path), None)
        return data
    except FileNotFoundError:
        _damaged_logged.pop(str(path), None)
        return default
    except Exception as e:  # noqa: BLE001
        try:
            raw = path.read_bytes()
        except OSError:
            raw = b""
        sig = (len(raw), raw[:200], raw[-200:], str(e))
        if _damaged_logged.get(str(path)) != sig:
            _damaged_logged[str(path)] = sig
            log.error("data file %s is damaged (%s); keeping it and using defaults", path, e)
        if rebuildable:
            dmg = path.with_name(path.name + ".damaged")
            try:
                os.replace(path, dmg)
                log.warning("moved damaged data file %s to %s; starting fresh", path, dmg)
            except OSError as err:
                log.error("could not move damaged data file %s: %s", path, err)
        return default


def _write_json(path: Path, data):
    # Never overwrite a damaged file: the user may want to recover its content.
    if path.exists():
        try:
            json.loads(path.read_text())
        except FileNotFoundError:
            pass
        except Exception as e:  # noqa: BLE001
            log.error("refusing to overwrite damaged data file %s (%s)", path, e)
            raise RuntimeError(
                f"data file {path.name} is damaged; refusing to overwrite it")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    tmp.chmod(0o600)
    tmp.replace(path)


def _system_tz():
    """This machine's timezone (from /etc/localtime), falling back to UTC."""
    try:
        target = str(Path("/etc/localtime").resolve())
        if "zoneinfo/" in target:
            return ZoneInfo(target.split("zoneinfo/", 1)[1])
    except Exception:  # noqa: BLE001
        pass
    try:
        return datetime.now().astimezone().tzinfo
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def _parse_minutes(hhmm: str) -> int:
    """Parse 'HH:MM' (24-hour) into minutes; raise ValueError if invalid."""
    if not isinstance(hhmm, str) or hhmm.count(":") != 1:
        raise ValueError(f"invalid time {hhmm!r}")
    h, m = hhmm.split(":")
    if not (h.isdigit() and m.isdigit()) or len(h) > 2 or len(m) != 2:
        raise ValueError(f"invalid time {hhmm!r}")
    h, m = int(h), int(m)
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError(f"invalid time {hhmm!r}")
    return h * 60 + m


def _is_whole(v, lo, hi) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi


class Superseded(Exception):
    """A fade step or retry was overtaken by a newer command after waiting for the lock."""


class Controller:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        web = cfg.get("web") or {}
        self.port = int(web.get("port", DEFAULT_PORT))
        allow = web.get("allow_net") or DEFAULT_ALLOW_NET
        if isinstance(allow, str):
            allow = [allow]
        self.allow_nets = [ipaddress.ip_network(a, strict=False) for a in allow]
        loc = cfg.get("location") or {}
        if loc.get("timezone") and loc.get("latitude") is not None and loc.get("longitude") is not None:
            self.tz = ZoneInfo(loc["timezone"])
            self.loc = LocationInfo(loc.get("name", ""), loc.get("region", ""), loc["timezone"],
                                    float(loc["latitude"]), float(loc["longitude"]))
        else:
            self.tz = _system_tz()
            self.loc = None
        self.bulbs = cfg.get("bulbs", {})
        self.addresses = cfg.get("mesh_addresses", {})
        self.primary = cfg.get("ble_address") or next(iter(self.bulbs.values()), None)
        self.state = {n: {"on": True, "brightness": 100, "temp": 50, "mode": "white", "rgb": None}
                      for n in self.bulbs}
        self._load_state()
        self.last_error = None
        self._client = None
        self._session = None
        self._lock = asyncio.Lock()
        self._cfg_mtime = self._mtime(CFG)
        self.tokens = {}          # token -> profile id
        self._token_fp = {}       # token -> profile auth fingerprint at unlock
        self.ramps = {}           # target name ("all" or bulb) -> asyncio.Task
        self.fired = self._load_fired()   # (schedule id, due datetime iso)
        self.pin_limiter = PinLimiter()
        self._unlock_lock = asyncio.Lock()
        self._last_change = {}    # bulb -> (monotonic time, source of last command)
        self._changes = {}        # bulb -> {kind: monotonic time of last change}
        # kinds: power (on), off, bright, color (temp/rgb), light (any of on/bright/temp/rgb)
        self._failed_retries = {}  # fired key -> {"at": monotonic, "bulbs": set}
        self.saved_brightness = self._load_saved_brightness()  # bulb -> brightness before a fade-off
        self._fade_ends = self._load_fade_ends()  # bulb -> fade-off end iso
        self._invalid_log = {}    # schedule id -> signature of the last logged error
        self._started_at = time.monotonic()  # startup time; newer commands win over resumed fades
        self._bad_addr_logged = set()  # (bulb, address repr) already warned about
        self._bad_cfg_sig = None       # last invalid bulbs.json structure logged

    # ---- last-known state persistence ---------------------------------
    def _load_state(self):
        saved = _read_json(STATE_FILE, {}, rebuildable=True)
        if not isinstance(saved, dict):
            return
        for n, st in self.state.items():
            s = saved.get(n)
            if not isinstance(s, dict):
                continue
            try:
                st["on"] = bool(s.get("on", st["on"]))
                st["brightness"] = max(0, min(100, int(s.get("brightness", st["brightness"]))))
                st["temp"] = max(0, min(100, int(s.get("temp", st["temp"]))))
                if s.get("mode") in ("white", "color"):
                    st["mode"] = s["mode"]
                rgb = s.get("rgb")
                if isinstance(rgb, list) and len(rgb) == 3:
                    st["rgb"] = [max(0, min(255, int(x))) for x in rgb]
                elif st["mode"] == "white":
                    st["rgb"] = None
            except Exception:  # noqa: BLE001
                pass

    def _save_state(self):
        try:
            _write_json(STATE_FILE, self.state)
        except Exception as e:  # noqa: BLE001
            log.warning("state save failed: %s", e)

    # ---- completed schedule runs (persisted so a restart doesn't repeat) --
    def _fired_in_window(self, iso, now):
        try:
            due = datetime.fromisoformat(iso)
        except (TypeError, ValueError):
            return False
        if due.tzinfo is None:
            due = due.replace(tzinfo=self.tz)
        delta = (now.astimezone(timezone.utc) - due.astimezone(timezone.utc)).total_seconds()
        return 0 <= delta <= FIRED_RETENTION

    def _load_fired(self):
        raw = _read_json(FIRED_FILE, [], rebuildable=True)
        now = datetime.now(self.tz)
        out = set()
        for item in raw if isinstance(raw, list) else []:
            if not (isinstance(item, (list, tuple)) and len(item) == 2):
                continue
            sid, iso = str(item[0]), str(item[1])
            if self._fired_in_window(iso, now):
                out.add((sid, iso))
        return out

    def _load_saved_brightness(self):
        raw = _read_json(SAVED_BRIGHTNESS_FILE, {}, rebuildable=True)
        out = {}
        for k, v in raw.items() if isinstance(raw, dict) else []:
            try:
                out[str(k)] = max(0, min(100, int(v)))
            except (TypeError, ValueError):
                pass
        return out

    def _save_saved_brightness(self):
        try:
            _write_json(SAVED_BRIGHTNESS_FILE, self.saved_brightness)
        except Exception as e:  # noqa: BLE001
            log.warning("saved brightness save failed: %s", e)

    # ---- fade-offs in progress (persisted so a restart can resume them) --
    def _load_fade_ends(self):
        raw = _read_json(FADE_STATE_FILE, {}, rebuildable=True)
        out = {}
        for k, v in raw.items() if isinstance(raw, dict) else []:
            if not isinstance(v, str):
                continue
            try:
                datetime.fromisoformat(v)
            except ValueError:
                continue
            out[str(k)] = v
        return out

    def _save_fade_ends(self):
        try:
            _write_json(FADE_STATE_FILE, self._fade_ends)
        except Exception as e:  # noqa: BLE001
            log.warning("fade state save failed: %s", e)

    def _clear_fade_end(self, bulb):
        if self._fade_ends.pop(bulb, None) is not None:
            self._save_fade_ends()

    async def resume_fades(self):
        """Startup: continue, finish or discard fade-offs saved before a restart."""
        if not self._fade_ends:
            return
        now = datetime.now(self.tz)
        for bulb, iso in list(self._fade_ends.items()):
            if bulb not in self.bulbs:
                self._clear_fade_end(bulb)
                continue
            try:
                end = datetime.fromisoformat(iso)
            except ValueError:
                self._clear_fade_end(bulb)
                continue
            if end.tzinfo is None:
                end = end.replace(tzinfo=self.tz)
            if self._changed_since(bulb, self._started_at):
                log.info("saved fade-off for %s skipped: newer command", bulb)
                self._clear_fade_end(bulb)
                continue
            elapsed = (now.astimezone(timezone.utc)
                       - end.astimezone(timezone.utc)).total_seconds()
            if elapsed < 0:
                st = self.state.get(bulb, {})
                if not st.get("on", True):
                    self._clear_fade_end(bulb)
                    continue
                remaining_min = (-elapsed) / 60.0
                cur = int(st.get("brightness", 100))
                self.saved_brightness.setdefault(bulb, cur)
                self._save_saved_brightness()
                self.start_ramp(bulb, max(1, cur), 1, remaining_min, then_off=True,
                                supersede_after=self._started_at)
                log.info("resuming fade-off for %s (%ds left)", bulb, int(-elapsed))
            elif elapsed < OFF_RETRY_WINDOW:
                log.info("fade-off for %s ended %ds ago; sending off", bulb, int(elapsed))
                ok = True
                try:
                    await self._send(
                        bulb, "off", None,
                        guard=self._change_guard(self._started_at, "off"))
                except Superseded:
                    log.info("resume off for %s skipped after lock: newer command", bulb)
                    self._clear_fade_end(bulb)
                    continue
                except Exception as e:  # noqa: BLE001
                    log.warning("resume off for %s failed: %s; retrying", bulb, e)
                    await self._retry_final_off([bulb], failed_at=self._started_at)
                    ok = not self.state.get(bulb, {}).get("on", True)
                if ok:
                    b = self.saved_brightness.get(bulb)
                    if b is not None:
                        self.state[bulb]["brightness"] = int(b)
                        self._save_state()
                self._clear_fade_end(bulb)
            else:
                log.warning("discarding stale fade-off for %s (ended %ds ago)",
                            bulb, int(elapsed))
                self._clear_fade_end(bulb)

    def _save_fired(self):
        now = datetime.now(self.tz)
        keep = [(sid, iso) for sid, iso in list(self.fired)
                if self._fired_in_window(iso, now)]
        self.fired = set(keep)
        try:
            _write_json(FIRED_FILE, sorted([sid, iso] for sid, iso in keep))
        except Exception as e:  # noqa: BLE001
            log.warning("fired save failed: %s", e)

    # ---- config hot reload -------------------------------------------
    @staticmethod
    def _mtime(path: Path):
        try:
            return path.stat().st_mtime_ns
        except OSError:
            return None

    @staticmethod
    def _cfg_valid(cfg) -> bool:
        if not isinstance(cfg, dict):
            return False
        bulbs = cfg.get("bulbs")
        if not isinstance(bulbs, dict):
            return False
        if not all(isinstance(k, str) and isinstance(v, str) for k, v in bulbs.items()):
            return False
        addrs = cfg.get("mesh_addresses", {})
        if not isinstance(addrs, dict):
            return False
        for key in ("web", "location"):
            if cfg.get(key) is not None and not isinstance(cfg[key], dict):
                return False
        ble = cfg.get("ble_address")
        if ble is not None and not isinstance(ble, str):
            return False
        return True

    def reload_if_changed(self):
        m = self._mtime(CFG)
        if m is None or m == self._cfg_mtime:
            return
        try:
            cfg = json.loads(CFG.read_text())
        except Exception:
            return
        if not self._cfg_valid(cfg):
            self._cfg_mtime = m
            try:
                sig = json.dumps(cfg, sort_keys=True, default=str)
            except Exception:  # noqa: BLE001
                sig = repr(cfg)
            if self._bad_cfg_sig != sig:
                self._bad_cfg_sig = sig
                log.error("bulbs.json has an invalid structure; "
                          "keeping the last good configuration")
            return
        self._bad_cfg_sig = None
        bulbs = cfg.get("bulbs", {})
        addrs = cfg.get("mesh_addresses", {})
        new_state = {n: self.state.get(
            n, {"on": True, "brightness": 100, "temp": 50, "mode": "white", "rgb": None})
            for n in bulbs}
        new_primary = cfg.get("ble_address") or next(iter(bulbs.values()), None)
        if new_primary != self.primary:
            old_client = self._client
            self._client = None
            self._session = None
            if old_client is not None:
                try:
                    asyncio.get_running_loop().create_task(
                        self._disconnect_client(old_client))
                except RuntimeError:
                    pass
        self.cfg, self.bulbs, self.addresses, self.state, self.primary = (
            cfg, bulbs, addrs, new_state, new_primary)
        self._cfg_mtime = m

    async def _disconnect_client(self, client):
        """Close a replaced BLE client without blocking the reload."""
        try:
            await client.disconnect()
        except Exception:  # noqa: BLE001
            log.warning("disconnect of replaced BLE client failed")

    # ---- profiles -----------------------------------------------------
    @property
    def doc(self):
        return _read_json(PROFILES_FILE, {"profiles": [],
                                          "guest_access": {"allow_all": True, "bulbs": [], "groups": []}})

    @property
    def profiles(self):
        return self.doc.get("profiles", [])

    def profile(self, pid):
        for p in self.profiles:
            if p["id"] == pid:
                return p
        return None

    def save_profiles(self, data_profiles):
        doc = self.doc
        doc["profiles"] = data_profiles
        _write_json(PROFILES_FILE, doc)

    def guest_access(self):
        ga = self.doc.get("guest_access") or {}
        valid_gids = [g["id"] for g in self.layout()["groups"]]
        return {"allow_all": bool(ga.get("allow_all", True)),
                "bulbs": [b for b in ga.get("bulbs", []) if b in self.bulbs],
                "groups": [g for g in (ga.get("groups") or []) if g in valid_gids]}

    def guest_allowed_bulbs(self, ga=None):
        """Bulbs a guest may control: explicit bulbs + members of allowed groups."""
        ga = ga or self.guest_access()
        out = list(ga["bulbs"])
        for gid in ga.get("groups", []):
            g = self.group_by_id(gid)
            if g:
                for b in g["bulbs"]:
                    if b not in out:
                        out.append(b)
        return out

    def save_guest_access(self, allow_all, bulbs, groups=None):
        doc = self.doc
        valid_gids = [g["id"] for g in self.layout()["groups"]]
        doc["guest_access"] = {"allow_all": bool(allow_all),
                               "bulbs": [b for b in bulbs if b in self.bulbs],
                               "groups": [g for g in (groups or []) if g in valid_gids]}
        _write_json(PROFILES_FILE, doc)

    # ---- custom colour palette (shared) -------------------------------
    def colors(self):
        items = _read_json(COLORS_FILE, [])
        out = []
        for c in items if isinstance(items, list) else []:
            if isinstance(c, dict) and isinstance(c.get("rgb"), list) and len(c["rgb"]) == 3:
                out.append({"id": str(c.get("id", "")), "name": str(c.get("name", "")),
                            "rgb": [max(0, min(255, int(x))) for x in c["rgb"]]})
        return out

    def save_colors(self, items):
        _write_json(COLORS_FILE, items)

    # ---- layout: groups + bulb order (shared; a bulb may be in several groups)
    def layout(self):
        doc = _read_json(GROUPS_FILE, {})
        groups, in_any = [], set()
        raw = doc.get("groups") if isinstance(doc, dict) else None
        for g in raw or []:
            if not isinstance(g, dict):
                continue
            gid = str(g.get("id") or "") or secrets.token_hex(3)
            name = (str(g.get("name") or "").strip()[:30]) or "Group"
            bulbs = []
            for b in g.get("bulbs") or []:
                if b in self.bulbs and b not in bulbs:
                    bulbs.append(b)
            in_any.update(bulbs)
            groups.append({"id": gid, "name": name, "bulbs": bulbs})
        ungrouped = []
        raw_u = doc.get("ungrouped") if isinstance(doc, dict) else None
        for b in raw_u or []:
            if b in self.bulbs and b not in in_any and b not in ungrouped:
                ungrouped.append(b)
        for b in self.bulbs:           # new / orphan bulbs default to ungrouped
            if b not in in_any and b not in ungrouped:
                ungrouped.append(b)
        return {"groups": groups, "ungrouped": ungrouped}

    def save_layout(self, groups, ungrouped):
        out_g, in_any = [], set()
        for g in groups if isinstance(groups, list) else []:
            if not isinstance(g, dict):
                continue
            gid = str(g.get("id") or "") or secrets.token_hex(3)
            name = (str(g.get("name") or "").strip()[:30]) or "Group"
            bulbs = []
            for b in (g.get("bulbs") if isinstance(g.get("bulbs"), list) else []):
                if b in self.bulbs and b not in bulbs:
                    bulbs.append(b)
            in_any.update(bulbs)
            out_g.append({"id": gid, "name": name, "bulbs": bulbs})
        out_u = []
        for b in (ungrouped if isinstance(ungrouped, list) else []):
            if b in self.bulbs and b not in in_any and b not in out_u:
                out_u.append(b)
        for b in self.bulbs:
            if b not in in_any and b not in out_u:
                out_u.append(b)
        doc = {"groups": out_g, "ungrouped": out_u}
        _write_json(GROUPS_FILE, doc)
        return doc

    def group_by_id(self, gid):
        for g in self.layout()["groups"]:
            if g["id"] == gid:
                return g
        return None

    def unlock(self, profile_id, pin=None):
        p = self.profile(profile_id)
        if not p:
            return None
        if p.get("pin_hash"):
            if not pin or _hash_pin(pin, p["pin_salt"]) != p["pin_hash"]:
                return None
        tok = secrets.token_urlsafe(16)
        self.tokens[tok] = profile_id
        self._token_fp[tok] = self._profile_fp(p)
        return tok

    @staticmethod
    def _profile_fp(p):
        """Fingerprint of a profile's auth-relevant fields (PIN hash/salt, restriction)."""
        return (p.get("pin_hash") or "", p.get("pin_salt") or "", bool(p.get("restricted")))

    def token_profile(self, request):
        tok = request.headers.get("X-Lampyrid-Token", "")
        pid = self.tokens.get(tok)
        if not pid:
            return None
        p = self.profile(pid)
        if not p or self._token_fp.get(tok) != self._profile_fp(p):
            # profile removed, or PIN/restriction changed outside the app
            self.tokens.pop(tok, None)
            self._token_fp.pop(tok, None)
            return None
        return p

    # ---- BLE plumbing -------------------------------------------------
    async def _connect(self):
        if not self.primary:
            raise RuntimeError(
                "no gateway bulb configured: set ble_address or add a bulb in bulbs.json")
        addr = self.primary.upper()
        found = asyncio.Event()
        box = {}

        def cb(dev, adv):
            if dev.address.upper() == addr and "dev" not in box:
                box["dev"] = dev
                found.set()

        client = None
        scanner = BleakScanner(detection_callback=cb)
        try:
            await scanner.start()
            try:
                await asyncio.wait_for(found.wait(), 25)
                # BlueZ 5.82 on the laptop sometimes answers the first Connect with
                # InProgress (or times out) while the scan is active - retry.
                last = None
                for attempt in range(5):
                    try:
                        client = BleakClient(box["dev"], timeout=25)
                        await client.connect()
                        break
                    except Exception as e:
                        last = e
                        await asyncio.sleep(1.5)
                else:
                    raise last
            finally:
                await scanner.stop()
            session = BleMeshSession(client, addr, self.cfg["mesh_name"],
                                     self.cfg["mesh_password"])
            if not await session.authenticate():
                raise RuntimeError("mesh auth failed")
        except BaseException:
            # Failure or cancellation mid-connect: never leave the link open.
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:  # noqa: BLE001
                    pass
            raise
        self._client, self._session = client, session

    async def _drop(self):
        c, self._client, self._session = self._client, None, None
        if c is not None:
            try:
                await c.disconnect()
            except Exception:
                pass

    async def _session_ready(self):
        if self._client is not None and self._client.is_connected and self._session is not None:
            return self._session
        await self._drop()
        await self._connect()
        return self._session

    async def warm_up(self):
        """Startup warm-up: connect under the same lock as commands."""
        async with self._lock:
            await self._session_ready()

    async def connected(self) -> bool:
        return bool(self._client is not None and self._client.is_connected and self._session is not None)

    @staticmethod
    def _addr_int(addr):
        """Mesh address as an int in 1-254, or None if missing/invalid."""
        if isinstance(addr, bool) or not isinstance(addr, int):
            return None
        return addr if 1 <= addr <= 254 else None

    def _address_ok(self, bulb) -> bool:
        return self._addr_int(self.addresses.get(bulb)) is not None

    def _skip_bad_address(self, bulb) -> bool:
        """True if the bulb must be skipped for a missing/invalid mesh address.

        The problem is logged once per bulb+address value, never repeatedly.
        """
        if self._address_ok(bulb):
            return False
        key = (bulb, repr(self.addresses.get(bulb)))
        if key not in self._bad_addr_logged:
            self._bad_addr_logged.add(key)
            log.warning("bulb %s has a missing or invalid mesh address (%r); skipping",
                        bulb, self.addresses.get(bulb))
        return True

    def _target(self, bulb: str) -> int:
        if bulb == "all":
            return 0xFFFF
        if bulb not in self.bulbs:
            raise ValueError(f"unknown bulb {bulb!r}")
        addr = self.addresses.get(bulb)
        if addr is None:
            raise ValueError(f"bulb {bulb!r} has no mesh address configured")
        val = self._addr_int(addr)
        if val is None:
            raise ValueError(f"bulb {bulb!r} has an invalid mesh address {addr!r} (must be 1-254)")
        return val

    async def _send(self, bulb, action, value, guard=None):
        """Low-level: send one command (lock, connect, retry) and track state.

        `guard(bulb)` is called after the lock is acquired, immediately before
        sending; if it returns False, Superseded is raised and nothing is sent.
        """
        if bulb != "all" and bulb not in self.bulbs:
            raise ValueError(f"unknown bulb {bulb!r}")
        if action not in ("on", "off", "bright", "temp", "rgb"):
            raise ValueError(f"unknown action {action!r}")

        def apply_states():
            names = list(self.bulbs) if bulb == "all" else [bulb]
            for n in names:
                st = self.state[n]
                if action == "on":
                    st["on"] = True
                elif action == "off":
                    st["on"] = False
                elif action == "bright":
                    st["brightness"] = int(value)
                    st["on"] = int(value) > 0
                elif action == "temp":
                    st["temp"] = int(value)
                    st["mode"] = "white"
                    st["on"] = True
                elif action == "rgb":
                    st["rgb"] = [int(x) for x in value]
                    st["mode"] = "color"
                    st["on"] = True

        async with self._lock:
            # The config may have changed while this command was waiting:
            # pick it up and re-check the bulb before using the link.
            self.reload_if_changed()
            if bulb != "all" and bulb not in self.bulbs:
                raise ValueError(f"unknown bulb {bulb!r}")
            if guard is not None and not guard(bulb):
                raise Superseded()
            target = self._target(bulb)
            last = None
            for attempt in range(2):
                try:
                    s = await self._session_ready()
                    if action == "on":
                        await s.set_power(target, True)
                    elif action == "off":
                        await s.set_power(target, False)
                    elif action == "bright":
                        await s.set_brightness(target, int(value))
                    elif action == "temp":
                        await s.set_colour_temp(target, int(value))
                    elif action == "rgb":
                        await s.set_rgb(target, int(value[0]), int(value[1]), int(value[2]))
                    await asyncio.sleep(0.25)
                    apply_states()
                    if action in ("on", "temp", "rgb"):
                        # turning the bulb on (or setting colour / white temp,
                        # which also lights it) after a fade-off: restore the
                        # brightness remembered before the fade instead of
                        # leaving it at 1%
                        names = list(self.bulbs) if bulb == "all" else [bulb]
                        restore = [(n, self.saved_brightness[n]) for n in names
                                   if n in self.saved_brightness]
                        for n, b in restore:
                            await s.set_brightness(self._target(n), int(b))
                        for n, b in restore:
                            self.saved_brightness.pop(n, None)
                            self.state[n]["brightness"] = int(b)
                        if restore:
                            self._save_saved_brightness()
                    self._save_state()
                    self.last_error = None
                    return
                except Exception as e:
                    last = e
                    await self._drop()
                    await asyncio.sleep(1.0)
            self.last_error = f"{type(last).__name__}: {last}"
            raise RuntimeError(self.last_error)

    # ---- ramps ---------------------------------------------------------
    def cancel_ramps(self, bulb: str = "all"):
        if bulb == "all":
            keys = list(self.ramps)
            for k in keys:
                t = self.ramps.pop(k, None)
                if t:
                    t.cancel()
                self._clear_fade_end(k)
            self._fade_ends.clear()
            self._save_fade_ends()
            return
        keys = [k for k in self.ramps if k in (bulb, "all")]
        for k in keys:
            t = self.ramps.get(k)
            if t is None:
                continue
            if k == "all" and getattr(t, "_ramp_exclude", None) is not None:
                # A whole-house fade: drop just this bulb from it so the
                # remaining bulbs still finish (including the final off).
                t._ramp_exclude.add(bulb)
                self._clear_fade_end(bulb)
                remaining = [b for b in self.bulbs if b not in t._ramp_exclude]
                if remaining:
                    continue
            self.ramps.pop(k, None)
            t.cancel()
            self._clear_fade_end(k)

    def start_ramp(self, bulb: str, start: int, end: int, minutes: float,
                   then_off: bool = False, supersede_after=None):
        self.cancel_ramps(bulb)
        exclude = set()
        task = asyncio.get_running_loop().create_task(
            self._ramp(bulb, start, end, minutes, then_off, exclude))
        task._ramp_exclude = exclude
        task._ramp_supersede_after = supersede_after
        self.ramps[bulb] = task

    def _ramp_targets(self, bulb, exclude):
        """Targets to send to: 'all' only when no bulb is excluded."""
        if bulb != "all":
            return [bulb] if (bulb in self.bulbs and bulb not in exclude) else []
        remaining = [b for b in self.bulbs if b not in exclude and self._address_ok(b)]
        if not remaining:
            return []
        return ["all"] if len(remaining) == len(self.bulbs) else remaining

    async def _retry_final_off(self, pending, failed_at=None):
        """Retry a failed final 'off' for up to OFF_RETRY_WINDOW seconds.

        Stops for any bulb changed by a newer command since the first failure
        (or since `failed_at` when the caller supplies one).
        """
        failed_at = time.monotonic() if failed_at is None else failed_at
        remaining = [b for b in pending if b in self.bulbs]
        attempts = max(1, int(OFF_RETRY_WINDOW / OFF_RETRY_SECONDS))
        for _ in range(attempts):
            if not remaining:
                return
            await asyncio.sleep(OFF_RETRY_SECONDS)
            if time.monotonic() - failed_at > OFF_RETRY_WINDOW:
                return
            for b in list(remaining):
                if self._changed_since(b, failed_at):
                    log.info("fade-off retry for %s dropped: newer command", b)
                    remaining.remove(b)
                    continue
                try:
                    await self._send(b, "off", None,
                                     guard=self._change_guard(failed_at, "off"))
                    remaining.remove(b)
                except Superseded:
                    log.info("fade-off retry for %s dropped after lock: newer command", b)
                    remaining.remove(b)
                except Exception as e:  # noqa: BLE001
                    log.warning("fade-off retry for %s failed: %s", b, e)

    async def _ramp(self, bulb, start, end, minutes, then_off, exclude=None):
        exclude = exclude if exclude is not None else set()
        supersede_after = getattr(asyncio.current_task(), "_ramp_supersede_after", None)
        g_bright = g_off = None
        if supersede_after is not None:
            g_bright = self._target_guard(supersede_after, "bright")
            g_off = self._target_guard(supersede_after, "off")
        try:
            minutes = max(0.1, float(minutes))
            # One step per second (at most 600 steps) so even a 1-minute fade
            # is a smooth ramp; subtract _send's 0.25 s pause so the total
            # duration stays close to `minutes`.
            steps = max(2, min(600, int(round(minutes * 60))))
            interval = max(0.05, minutes * 60.0 / steps - 0.25)
            for i in range(1, steps + 1):
                await asyncio.sleep(interval)
                targets = self._ramp_targets(bulb, exclude)
                if not targets:
                    return
                val = int(round(start + (end - start) * i / steps))
                level = max(1, val) if end > 0 else val
                for tgt in targets:
                    try:
                        await self._send(tgt, "bright", level, guard=g_bright)
                    except Superseded:
                        log.info("fade %s stopped: newer command", tgt)
                        self._clear_fade_end(bulb)
                        return
                    except Exception as e:  # noqa: BLE001
                        # One failed step must not end the fade.
                        log.warning("ramp %s step failed: %s", tgt, e)
            if then_off:
                for tgt in self._ramp_targets(bulb, exclude):
                    try:
                        await self._send(tgt, "off", None, guard=g_off)
                    except Superseded:
                        log.info("fade %s final off skipped: newer command", tgt)
                        self._clear_fade_end(bulb)
                        return
                    except Exception as e:  # noqa: BLE001
                        log.warning("ramp %s final off failed: %s", tgt, e)
                pending = [b for b in self._bulbs_for(bulb)
                           if b not in exclude and self.state.get(b, {}).get("on")]
                if pending:
                    await self._retry_final_off(pending)
                # Remember the pre-fade brightness in the tracked state too,
                # but only for bulbs whose off actually succeeded.
                restored = False
                for b in self._bulbs_for(bulb):
                    if b in exclude or self.state[b]["on"]:
                        continue
                    if b in self.saved_brightness:
                        self.state[b]["brightness"] = self.saved_brightness[b]
                        restored = True
                if restored:
                    self._save_state()
                self._clear_fade_end(bulb)
        except asyncio.CancelledError:
            pass
        except Exception as e:  # noqa: BLE001
            log.warning("ramp %s failed: %s", bulb, e)
        finally:
            if self.ramps.get(bulb) is asyncio.current_task():
                self.ramps.pop(bulb, None)

    def validate_command(self, bulb, action, value):
        """Validate a UI command before anything touches Bluetooth or state."""
        if not isinstance(bulb, str) or not bulb:
            raise ValueError("bulb must be a name, 'all' or 'group:<id>'")
        if bulb.startswith("group:"):
            g = self.group_by_id(bulb[6:])
            if not g or not g["bulbs"]:
                raise ValueError("unknown group")
        elif bulb != "all" and bulb not in self.bulbs:
            raise ValueError(f"unknown bulb {bulb!r}")
        if action not in ("on", "off", "bright", "temp", "rgb"):
            raise ValueError(f"unknown action {action!r}")

        def whole(v, lo, hi):
            return isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi

        if action in ("bright", "temp"):
            if not whole(value, 0, 100):
                raise ValueError(f"{action} must be a whole number 0 to 100")
        elif action == "rgb":
            if not (isinstance(value, (list, tuple)) and len(value) == 3
                    and all(whole(x, 0, 255) for x in value)):
                raise ValueError("colour must be three whole numbers 0 to 255")

    # ---- UI command entry (manual cancels ramps) ----------------------
    async def command(self, bulb: str, action: str, value=None):
        self.validate_command(bulb, action, value)
        touched = self._bulbs_for(bulb)
        accepted = self._note_change(touched, "manual", action)   # accepted: before any waiting
        for b in touched:
            self._clear_fade_end(b)                       # a newer command cancels a saved fade
        if bulb == "all":
            self.cancel_ramps("all")
        else:
            for b in touched:
                self.cancel_ramps(b)
        sent = []
        superseded = False
        if isinstance(bulb, str) and bulb.startswith("group:"):
            guard = self._change_guard(accepted, action)
            for name in touched:
                if name not in self.bulbs:
                    raise ValueError(f"unknown bulb {name!r}")
                if self._skip_bad_address(name):
                    continue
                try:
                    await self._send(name, action, value, guard=guard)
                    sent.append(name)
                except Superseded:
                    superseded = True
                    log.info("group command skipped %s: newer command", name)
        else:
            # Direct single-bulb and 'all' commands run in order through the
            # BLE lock; a newer change must never drop them.
            await self._send(bulb, action, value)
            sent = touched
        if action in ("bright", "temp", "rgb") and sent:
            for b in sent:
                self.saved_brightness.pop(b, None)
            self._save_saved_brightness()
        return {"superseded": superseded}

    def _bulbs_for(self, target):
        """Bulb names a command target ('all' | bulb | 'group:<id>') touches."""
        if target == "all":
            return list(self.bulbs)
        if isinstance(target, str) and target.startswith("group:"):
            return self.target_bulbs(target)
        return [target] if target in self.bulbs else []

    _ACTION_KINDS = {
        "on": ("power", "light"),
        "off": ("off",),
        "bright": ("bright", "light"),
        "temp": ("color", "light"),
        "rgb": ("color", "light"),
    }

    def _note_change(self, bulbs, source, actions=None):
        """Record an accepted operation for each bulb; returns its timestamp.

        `actions` are the command actions this operation will send (a single
        action, a tuple, or None for "all kinds", e.g. a preset).
        """
        t = time.monotonic()
        if actions is None:
            actions = tuple(self._ACTION_KINDS)
        elif isinstance(actions, str):
            actions = (actions,)
        kinds = set()
        for a in actions:
            kinds.update(self._ACTION_KINDS.get(a, ()))
        for b in bulbs:
            self._last_change[b] = (t, source)
            c = self._changes.setdefault(b, {})
            for k in kinds:
                c[k] = t
        return t

    def _changed_since(self, bulb, since) -> bool:
        lc = self._last_change.get(bulb)
        return bool(lc and lc[0] > since)

    def _superseded(self, bulb, accepted_at, action) -> bool:
        """True if a newer change replaces this pending action of the accepted op.

        A newer "off" replaces everything pending. Any newer command that
        lights the bulb (on / brightness / colour / white) replaces a pending
        "off". Otherwise only a newer change of the same kind replaces it.
        """
        c = self._changes.get(bulb)
        if not c:
            return False
        if action == "off":
            return c.get("light", 0.0) > accepted_at
        if action == "on":
            return max(c.get("off", 0.0), c.get("power", 0.0)) > accepted_at
        if action == "bright":
            return max(c.get("off", 0.0), c.get("bright", 0.0)) > accepted_at
        if action in ("temp", "rgb"):
            return max(c.get("off", 0.0), c.get("color", 0.0)) > accepted_at
        return self._changed_since(bulb, accepted_at)

    def _any_superseded(self, bulbs, accepted_at, action) -> bool:
        return any(self._superseded(b, accepted_at, action) for b in bulbs)

    def _any_changed(self, bulbs, since) -> bool:
        return any(self._changed_since(b, since) for b in bulbs)

    def _target_guard(self, accepted_at, action):
        """Guard for _send: 'all' is checked against every bulb."""
        def ok(b):
            if b == "all":
                return not self._any_superseded(list(self.bulbs), accepted_at, action)
            return not self._superseded(b, accepted_at, action)
        return ok

    def _change_guard(self, accepted_at, action=None):
        """Guard for _send: False once the pending action is superseded."""
        if action is None:
            return lambda b: not self._changed_since(b, accepted_at)
        return lambda b: not self._superseded(b, accepted_at, action)

    def _schedule_bulbs(self, sc):
        """Bulb names a schedule will touch (preset contents, or its target)."""
        act = sc.get("action", {})
        if act.get("kind") == "preset":
            pr = self.find_preset(act.get("owner"), act.get("preset_id"))
            if not pr:
                return []
            return [b for b in pr.get("bulbs", {})
                    if b in self.bulbs and self._address_ok(b)]
        return [b for b in self.target_bulbs(sc.get("target", "all"))
                if self._address_ok(b)]

    # ---- preset application -------------------------------------------
    async def apply_bulb_states(self, bulb_states: dict, ramp: float = 0, accepted_at=None):
        names = [n for n in bulb_states if n in self.bulbs]
        if accepted_at is None:
            accepted_at = self._note_change(names, "manual")   # all kinds
        g_off = self._change_guard(accepted_at, "off")
        g_color = self._change_guard(accepted_at, "temp")
        g_on = self._change_guard(accepted_at, "on")
        g_bright = self._change_guard(accepted_at, "bright")
        for name, st in bulb_states.items():
            if name not in self.bulbs:
                continue
            if self._skip_bad_address(name):
                continue
            self.cancel_ramps(name)
            try:
                if not st.get("on", True):
                    # Setting a bulb off keeps its remembered fade-off brightness
                    await self._send(name, "off", None, guard=g_off)
                    continue
                bri = int(st.get("brightness", 100))
                if ramp and ramp > 0:
                    # Start at 1% brightness and set colour/white before
                    # ramping up; no full-power "on" first (avoids the flash).
                    await self._send(name, "bright", 1, guard=g_bright)
                    if st.get("mode") == "color" and st.get("rgb"):
                        await self._send(name, "rgb", st["rgb"], guard=g_color)
                    else:
                        await self._send(name, "temp", st.get("temp", 50), guard=g_color)
                    self.start_ramp(name, 1, max(1, bri), ramp, supersede_after=accepted_at)
                else:
                    if st.get("mode") == "color" and st.get("rgb"):
                        await self._send(name, "rgb", st["rgb"], guard=g_color)
                    else:
                        await self._send(name, "temp", st.get("temp", 50), guard=g_color)
                    await self._send(name, "on", None, guard=g_on)
                    await self._send(name, "bright", bri, guard=g_bright)
            except Superseded:
                log.info("preset/schedule skipped %s after lock: newer command", name)
                continue
            # Forget the remembered brightness only now that a new brightness
            # has been sent successfully.
            if name in self.saved_brightness:
                self.saved_brightness.pop(name, None)
                self._save_saved_brightness()

    def find_preset(self, owner_id, preset_id):
        p = self.profile(owner_id)
        if not p:
            return None
        for pr in p.get("presets", []):
            if pr["id"] == preset_id:
                return pr
        return None

    # ---- schedules -----------------------------------------------------
    @property
    def schedules(self):
        return _read_json(SCHEDULES_FILE, [])

    def save_schedules(self, items):
        _write_json(SCHEDULES_FILE, items)

    def _log_invalid_schedule(self, sc, err):
        """Log an invalid schedule once; again only if its time/error changes."""
        sid = sc.get("id")
        try:
            sig = json.dumps(sc.get("time"), sort_keys=True, default=str) + "|" + err
        except Exception:  # noqa: BLE001
            sig = repr(sc.get("time")) + "|" + err
        if self._invalid_log.get(sid) == sig:
            return
        self._invalid_log[sid] = sig
        log.warning("schedule %s has an invalid time: %s", sid, err)

    def schedule_error(self, sc):
        """Human-readable problem with a stored schedule (time or action), or None."""
        t = sc.get("time")
        if not isinstance(t, dict):
            return "missing time"
        kind = t.get("kind", "clock")
        if kind == "clock":
            try:
                _parse_minutes(t.get("time", "00:00"))
            except Exception as e:  # noqa: BLE001
                return str(e)
        elif kind in ("sunrise", "sunset"):
            try:
                offset = int(t.get("offset", 0))
            except (TypeError, ValueError):
                return "bad offset"
            if not -180 <= offset <= 180:
                return "offset out of range"
        else:
            return f"bad time kind {kind!r}"
        act = sc.get("action")
        if not isinstance(act, dict):
            return "missing action"
        ak = act.get("kind")
        if ak == "on":
            if not _is_whole(act.get("brightness", 100), 0, 100):
                return "brightness must be a whole number 0 to 100"
            if not _is_whole(act.get("temp", 50), 0, 100):
                return "temp must be a whole number 0 to 100"
            mode = act.get("mode", "white")
            if mode not in ("white", "color"):
                return f"bad mode {mode!r}"
            if mode == "color":
                rgb = act.get("rgb")
                if not (isinstance(rgb, (list, tuple)) and len(rgb) == 3
                        and all(_is_whole(x, 0, 255) for x in rgb)):
                    return "colour must be three whole numbers 0 to 255"
        elif ak not in ("off", "preset"):
            return f"bad action kind {ak!r}"
        return None

    def resolve_time(self, sc, d: date):
        """Full aware datetime for a schedule whose base day is `d`.

        Solar offsets can push the event onto the next date; the returned
        datetime carries the real date, no wrap-around. Returns None for an
        invalid schedule (logged), so one bad entry never stops the rest.
        """
        err = self.schedule_error(sc)
        if err:
            self._log_invalid_schedule(sc, err)
            return None
        t = sc["time"]
        kind = t.get("kind", "clock")
        if kind == "clock":
            self._invalid_log.pop(sc.get("id"), None)
            minute = _parse_minutes(t.get("time", "00:00"))
            return datetime.combine(d, dtime(minute // 60, minute % 60), tzinfo=self.tz)
        if self.loc is None:
            self._log_invalid_schedule(
                sc, "sunrise/sunset schedule needs 'location' in bulbs.json")
            return None
        self._invalid_log.pop(sc.get("id"), None)
        try:
            s = astral_sun(self.loc.observer, date=d, tzinfo=self.tz)
            base = s["sunrise"] if kind == "sunrise" else s["sunset"]
            return base + timedelta(minutes=int(t.get("offset", 0)))
        except Exception as e:  # noqa: BLE001
            log.warning("sun calc failed: %s", e)
            return None

    def resolved_week(self, sc):
        """Resolved datetime for each weekday (Mon=0..Sun=6) this week."""
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        return [self.resolve_time(sc, monday + timedelta(days=i)) for i in range(7)]

    def resolved_week_info(self, sc):
        """JSON-friendly resolved times: clock minutes, next-day flag, ISO time."""
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        out = []
        for i in range(7):
            base = monday + timedelta(days=i)
            due = self.resolve_time(sc, base)
            if due is None:
                out.append(None)
            else:
                out.append({"minutes": due.hour * 60 + due.minute,
                            "next_day": due.date() != base,
                            "iso": due.isoformat()})
        return out

    def target_bulbs(self, target):
        """Expand a schedule target ('all' | bulb | 'group:<id>') to bulb names."""
        if target == "all":
            return list(self.bulbs)
        if isinstance(target, str) and target.startswith("group:"):
            g = self.group_by_id(target[6:])
            return list(g["bulbs"]) if g else []
        return [target] if target in self.bulbs else []

    def _targets_overlap(self, a, b):
        if a == "all" or b == "all" or a == b:
            return True
        return bool(set(self.target_bulbs(a)) & set(self.target_bulbs(b)))

    def conflicts(self):
        scheds = self.schedules
        profs = {p["id"]: p for p in self.profiles}
        today = date.today()
        monday = today - timedelta(days=today.weekday())
        # Expand every schedule on its selected weekdays into full datetimes.
        # Include the following Monday (i = 7) so a Sunday-night event that
        # spills past midnight can conflict with Monday's schedules.
        events = []   # (due truncated to minute, base weekday, schedule)
        for i in range(8):
            base = monday + timedelta(days=i)
            weekday = i % 7
            for s in scheds:
                if not s.get("enabled", True) or weekday not in s.get("days", []):
                    continue
                due = self.resolve_time(s, base)
                if due is not None:
                    events.append((due.replace(second=0, microsecond=0), weekday, s))
        conflicts = []
        seen = set()
        for idx, (ta, da, a) in enumerate(events):
            for tb, db, b in events[idx + 1:]:
                if a["id"] == b["id"] or ta != tb:
                    continue
                if not self._targets_overlap(a.get("target", "all"), b.get("target", "all")):
                    continue
                ka, kb = a["action"]["kind"], b["action"]["kind"]
                note = "on beats off" if {ka, kb} & {"on", "off"} and ka != kb else ""
                # Show the conflict under each schedule's own timeline-dot day.
                for day in sorted({da, db}):
                    key = (tuple(sorted((a["id"], b["id"]))), day)
                    if key in seen:
                        continue
                    seen.add(key)
                    conflicts.append({
                        "day": day,
                        "a": {"id": a["id"], "name": a.get("name", ""),
                              "owner": a.get("owner"),
                              "color": (profs.get(a.get("owner")) or {}).get("color", "#888")},
                        "b": {"id": b["id"], "name": b.get("name", ""),
                              "owner": b.get("owner"),
                              "color": (profs.get(b.get("owner")) or {}).get("color", "#888")},
                        "note": note,
                    })
        return conflicts

    async def execute_schedule(self, sc, only=None, source=None):
        """Run a schedule. `only` (bulb names) restricts it to those bulbs."""
        target = sc.get("target", "all")
        act = sc.get("action", {})
        kind = act.get("kind")
        ramp = float(sc.get("ramp_minutes") or 0)
        src = sc.get("id") if source is None else source
        log.info("schedule fire: %s -> %s %s ramp=%s", sc.get("name"), target, kind, ramp)
        if kind == "preset":
            pr = self.find_preset(act.get("owner"), act.get("preset_id"))
            if not pr:
                log.warning("schedule %s references missing preset", sc.get("id"))
                return
            states = pr.get("bulbs", {})
            if only is not None:
                states = {k: v for k, v in states.items() if k in only}
            touched = [b for b in states if b in self.bulbs]
            accepted = self._note_change(touched, src)   # all kinds
            await self.apply_bulb_states(states, ramp=ramp, accepted_at=accepted)
            return
        if isinstance(target, str) and target.startswith("group:"):
            members = self.target_bulbs(target)
            if not members:
                log.warning("schedule %s: group %s missing or empty", sc.get("id"), target)
                return
        elif target == "all":
            members = list(self.bulbs)
        else:
            members = [target] if target in self.bulbs else []
        if only is not None:
            members = [m for m in members if m in only]
        good = [m for m in members if not self._skip_bad_address(m)]
        if not good:
            return
        accepted = self._note_change(good, src, self._act_actions(act, ramp))
        if target == "all" and only is None and kind in ("off", "on"):
            await self._schedule_all(act, ramp, good, accepted)
            return
        for name in good:
            await self._schedule_apply(name, act, ramp, accepted=accepted,
                                       supersede_after=accepted)

    async def _schedule_all(self, act, ramp, good, accepted):
        """Whole-house schedule/run-now: one broadcast per step when eligible."""
        kind = act.get("kind")
        bri = int(act.get("brightness", 100))

        def full_steps():
            if kind == "off":
                return [] if ramp > 0 else [("off", None, "off")]
            color_step = (("rgb", act["rgb"], "rgb")
                          if (act.get("mode") == "color" and act.get("rgb"))
                          else ("temp", int(act.get("temp", 50)), "temp"))
            if ramp > 0:
                # Fade-on: start at 1%, then colour/white; no full-power "on".
                return [("bright", 1, "bright"), color_step]
            return [color_step, ("on", None, "on"), ("bright", bri, "bright")]

        steps = full_steps()
        all_valid = len(good) == len(self.bulbs) and bool(self.bulbs)
        eligible = bool(all_valid and steps and not self._any_changed(good, accepted))
        if not eligible:
            for name in good:
                await self._schedule_apply(name, act, ramp, accepted=accepted,
                                           supersede_after=accepted)
            return
        self.cancel_ramps("all")
        remaining = steps
        for idx, (action, value, _kind_act) in enumerate(steps):
            guard = lambda _b, g=good: not self._any_changed(g, accepted)
            try:
                await self._send("all", action, value, guard=guard)
            except Superseded:
                log.info("broadcast schedule superseded at %s; per-bulb fallback", action)
                remaining = steps[idx:]
                break
        else:
            if kind == "on" and ramp > 0:
                self.start_ramp("all", 1, max(1, bri), ramp, supersede_after=accepted)
            return
        # Fall back to one bulb at a time for the remaining steps.
        for name in good:
            if any(not self._superseded(name, accepted, ka) for _a, _v, ka in remaining):
                self.cancel_ramps(name)
            for action, value, ka in remaining:
                try:
                    await self._send(name, action, value,
                                     guard=self._change_guard(accepted, ka))
                except Superseded:
                    continue
            if kind == "on" and ramp > 0 and not (
                    self._superseded(name, accepted, "on")
                    and self._superseded(name, accepted, "bright")):
                self.start_ramp(name, 1, max(1, bri), ramp, supersede_after=accepted)

    @staticmethod
    def _act_actions(act, ramp):
        kind = act.get("kind")
        if kind == "off":
            return ("off", "bright") if ramp > 0 else ("off",)
        if kind == "on":
            a = ["on", "bright"]
            a.append("rgb" if (act.get("mode") == "color" and act.get("rgb")) else "temp")
            return tuple(a)
        return None

    async def _schedule_apply(self, name, act, ramp, accepted=None, supersede_after=None):
        """Apply an on/off schedule action to one bulb (or 'all')."""
        kind = act.get("kind")
        pending = self._act_actions(act, ramp) or ()
        if accepted is not None and pending and all(
                self._superseded(name, accepted, a) for a in pending):
            log.info("schedule skipped %s: newer command", name)
            return
        if name == "all" or name in self.bulbs:
            self.cancel_ramps(name)
        g_off = self._change_guard(accepted, "off") if accepted is not None else None
        g_color = self._change_guard(accepted, "rgb") if accepted is not None else None
        g_on = self._change_guard(accepted, "on") if accepted is not None else None
        g_bright = self._change_guard(accepted, "bright") if accepted is not None else None
        if kind == "off":
            if ramp > 0:
                bulbs = [b for b in self._bulbs_for(name) if not self._skip_bad_address(b)]
                off_bulbs = [b for b in bulbs if not self.state[b]["on"]]
                for b in off_bulbs:
                    # Recorded as off: never fade it (brightness steps could
                    # turn it on); just send a plain off in case the record is
                    # wrong, leaving the saved brightness alone.
                    try:
                        await self._send(b, "off", None, guard=g_off)
                    except Superseded:
                        log.info("schedule fade-off skipped %s: newer command", b)
                for b in bulbs:
                    if b in off_bulbs:
                        continue
                    if accepted is not None and self._superseded(b, accepted, "off") \
                            and self._superseded(b, accepted, "bright"):
                        continue
                    cur = self.state[b]["brightness"]
                    # setdefault: a new fade-off started mid-fade must keep
                    # the brightness remembered from before the first fade.
                    self.saved_brightness.setdefault(b, int(cur))
                    end_dt = datetime.now(self.tz) + timedelta(minutes=ramp)
                    self.start_ramp(b, max(1, int(cur)), 1, ramp, then_off=True,
                                    supersede_after=supersede_after)
                    self._fade_ends[b] = end_dt.isoformat()
                    self._save_fade_ends()
                if bulbs:
                    self._save_saved_brightness()
            else:
                try:
                    await self._send(name, "off", None, guard=g_off)
                except Superseded:
                    log.info("schedule off skipped %s: newer command", name)
        elif kind == "on":
            bri = int(act.get("brightness", 100))
            color = act.get("rgb") if (act.get("mode") == "color" and act.get("rgb")) else None
            try:
                if ramp > 0:
                    # Fade-on: 1% brightness first, then colour/white, then
                    # ramp up. Never send full-power "on" before dimming.
                    await self._send(name, "bright", 1, guard=g_bright)
                    if color is not None:
                        await self._send(name, "rgb", color, guard=g_color)
                    else:
                        await self._send(name, "temp", int(act.get("temp", 50)), guard=g_color)
                    self.start_ramp(name, 1, max(1, bri), ramp,
                                    supersede_after=supersede_after)
                else:
                    if color is not None:
                        await self._send(name, "rgb", color, guard=g_color)
                    else:
                        await self._send(name, "temp", int(act.get("temp", 50)), guard=g_color)
                    await self._send(name, "on", None, guard=g_on)
                    await self._send(name, "bright", bri, guard=g_bright)
            except Superseded:
                log.info("schedule on skipped %s: newer command", name)

    async def scheduler_tick(self):
        self.reload_if_changed()
        now = datetime.now(self.tz)
        today = now.date()
        due = []
        fired_changed = False
        # Check yesterday as well as today: a schedule near midnight (or a
        # sunset offset spilling over) can still be inside the catch-up window.
        for sc in self.schedules:
            if not sc.get("enabled", True):
                continue
            for d in (today - timedelta(days=1), today):
                if d.weekday() not in sc.get("days", []):
                    continue
                due_dt = self.resolve_time(sc, d)
                if due_dt is None:
                    continue
                # Compare real elapsed time in UTC: subtracting two datetimes
                # that share a ZoneInfo is wall-clock arithmetic and gets
                # daylight-saving changes wrong.
                delta = (now.astimezone(timezone.utc)
                         - due_dt.astimezone(timezone.utc)).total_seconds()
                if not (0 <= delta <= GRACE_SECONDS):
                    continue
                key = (sc["id"], due_dt.isoformat())
                if key in self.fired:
                    continue
                only = None
                failed = self._failed_retries.get(key)
                if failed is not None:
                    # Skip only the bulbs changed since the failure by a newer
                    # schedule or manual command; the rest still get the command.
                    changed = set()
                    for b in failed["bulbs"]:
                        lc = self._last_change.get(b)
                        if lc and lc[0] > failed["at"] and lc[1] != sc.get("id"):
                            changed.add(b)
                    remaining = failed["bulbs"] - changed
                    if not remaining:
                        log.info("schedule %s retry skipped: all bulbs superseded",
                                 sc.get("id"))
                        self.fired.add(key)
                        fired_changed = True
                        self._failed_retries.pop(key, None)
                        continue
                    if changed:
                        only = set(remaining)
                due.append((sc, key, only))
        if not due:
            if fired_changed:
                self._save_fired()
            return
        # on beats off: run offs first, then set-style, then on
        prio = {"off": 0, "preset": 1, "on": 2}
        due.sort(key=lambda sk: prio.get(sk[0].get("action", {}).get("kind", ""), 1))
        mono = time.monotonic()
        for k in [k for k, v in self._failed_retries.items() if mono - v["at"] > GRACE_SECONDS]:
            self._failed_retries.pop(k, None)
        for sc, key, only in due:
            try:
                await self.execute_schedule(sc, only=only)
            except Exception as e:  # noqa: BLE001
                # Bluetooth failure: leave it unfired so a later tick retries
                # while still inside the catch-up window.
                log.warning("schedule %s failed: %s", sc.get("id"), e)
                self._failed_retries[key] = {
                    "at": time.monotonic(),
                    "bulbs": set(only) if only is not None else set(self._schedule_bulbs(sc))}
                continue
            self._failed_retries.pop(key, None)
            self.fired.add(key)
            fired_changed = True
        if fired_changed:
            self._save_fired()

    async def scheduler_loop(self):
        while True:
            try:
                await self.scheduler_tick()
            except Exception as e:  # noqa: BLE001
                log.warning("scheduler tick error: %s", e)
            await asyncio.sleep(SCHEDULE_TICK)


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------
def _profile_public(p):
    return {"id": p["id"], "name": p["name"], "color": p.get("color", "#94a3b8"),
            "requires_pin": bool(p.get("pin_hash")), "restricted": bool(p.get("restricted")),
            "preset_count": len(p.get("presets", []))}


def make_app(ctrl: Controller) -> web.Application:
    app = web.Application()

    @web.middleware
    async def guard(request, handler):
        remote = request.remote or ""
        try:
            ip = ipaddress.ip_address(remote)
        except ValueError:
            ip = None
        if remote not in ("127.0.0.1", "::1") and (ip is None or not any(ip in n for n in ctrl.allow_nets)):
            return web.Response(status=403, text="local network only")
        if request.path.startswith("/api/") and request.path not in ("/api/unlock", "/api/public"):
            if not ctrl.token_profile(request):
                return web.json_response({"ok": False, "error": "locked"}, status=401)
        try:
            return await handler(request)
        except web.HTTPException:
            raise
        except Exception as e:  # noqa: BLE001
            log.exception("handler error")
            return web.json_response({"ok": False, "error": str(e)}, status=500)

    app.middlewares.append(guard)

    # ---- static / state ------------------------------------------------
    async def index(_req):
        return web.FileResponse(STATIC / "index.html")

    async def api_public(_req):
        """Only what the profile picker needs; no login required."""
        return web.json_response({"ok": True, "profiles": [
            {"id": p["id"], "name": p["name"], "color": p.get("color", "#94a3b8"),
             "requires_pin": bool(p.get("pin_hash")), "restricted": bool(p.get("restricted"))}
            for p in ctrl.profiles]})

    async def api_state(_req):
        ctrl.reload_if_changed()
        return web.json_response({
            "bulbs": [{"name": n, "state": ctrl.state[n]} for n in ctrl.bulbs],
            "profiles": [_profile_public(p) for p in ctrl.profiles],
            "guest_access": ctrl.guest_access(),
            "colors": ctrl.colors(),
            "layout": ctrl.layout(),
            "active_ramps": list(ctrl.ramps.keys()),
            "connected": await ctrl.connected(),
            "last_error": ctrl.last_error,
            "server_time": time.strftime("%H:%M:%S"),
        })

    # ---- unlock --------------------------------------------------------
    async def api_unlock(req):
        try:
            body = await req.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "invalid JSON"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object expected"}, status=400)
        pid = body.get("profile")
        pin = body.get("pin")
        if not isinstance(pid, str) or (pin is not None and not isinstance(pin, str)):
            return web.json_response(
                {"ok": False, "error": "profile name and PIN must be text"}, status=400)
        key = (pid, req.remote or "")
        # One unlock attempt at a time so parallel guesses cannot slip past
        # the limit; the slow PIN hash runs in a worker thread.
        async with ctrl._unlock_lock:
            if ctrl.profile(pid) is None:
                # Unknown profile names are not tracked: they must not be
                # able to push real (or blocked) entries out of the table.
                return web.json_response({"ok": False, "error": "bad PIN"}, status=403)
            wait = ctrl.pin_limiter.retry_after(key)
            if not wait and ctrl.pin_limiter.is_full(key):
                # Table is full of active blocks: refuse an untracked client
                # before checking the PIN, even if the PIN would be correct.
                wait = max(1, ctrl.pin_limiter.soonest_retry_after())
            if wait:
                return web.json_response(
                    {"ok": False, "error": f"too many attempts, try again in {wait}s",
                     "retry_after": wait}, status=429,
                    headers={"Retry-After": str(wait)})
            token = await asyncio.to_thread(ctrl.unlock, pid, pin)
            if not token:
                if ctrl.pin_limiter.fail(key) is None:
                    # limiter table is full of active blocks: refuse rather
                    # than leave this guess uncounted
                    wait = max(1, ctrl.pin_limiter.soonest_retry_after())
                    return web.json_response(
                        {"ok": False, "error": f"too many attempts, try again in {wait}s",
                         "retry_after": wait}, status=429,
                        headers={"Retry-After": str(wait)})
                return web.json_response({"ok": False, "error": "bad PIN"}, status=403)
            ctrl.pin_limiter.success(key)
        p = ctrl.profile(pid)
        return web.json_response({"ok": True, "token": token, "profile": _profile_public(p)})

    # ---- commands ------------------------------------------------------
    async def api_command(req):
        ctrl.reload_if_changed()
        p = ctrl.token_profile(req)
        if not p:
            return web.json_response({"ok": False, "error": "locked"}, status=401)
        try:
            body = await req.json()
            bulb = body.get("bulb", "all")
            if p.get("restricted"):
                ga = ctrl.guest_access()
                if isinstance(bulb, str) and bulb.startswith("group:"):
                    if bulb[6:] not in ga.get("groups", []):
                        return web.json_response({"ok": False, "error": "guest cannot control that group"}, status=403)
                elif bulb == "all":
                    if not ga["allow_all"]:
                        return web.json_response({"ok": False, "error": "guest cannot control all lights"}, status=403)
                elif bulb not in ctrl.guest_allowed_bulbs(ga):
                    return web.json_response({"ok": False, "error": "guest cannot control that bulb"}, status=403)
            result = await ctrl.command(bulb, body.get("action", ""), body.get("value"))
        except Exception as e:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(e)}, status=400)
        return web.json_response({"ok": True, "state": ctrl.state, "last_error": ctrl.last_error,
                                  "superseded": bool(result and result.get("superseded"))})

    # ---- presets -------------------------------------------------------
    async def api_presets(req):
        ctrl.reload_if_changed()
        p = ctrl.token_profile(req)
        if not p:
            return web.json_response({"ok": False, "error": "locked"}, status=401)
        if p.get("restricted"):
            out = []
            for prof in ctrl.profiles:
                for pr in prof.get("presets", []):
                    if pr.get("guest_visible"):
                        out.append({"id": pr["id"], "name": pr["name"], "owner": prof["id"],
                                    "owner_name": prof["name"],
                                    "color": prof.get("color", "#888"),
                                    "guest_visible": True, "bulbs": pr.get("bulbs", {})})
            return web.json_response({"ok": True, "guest": True, "presets": out})
        out = [{"id": pr["id"], "name": pr["name"], "owner": p["id"],
                "owner_name": p["name"], "color": p.get("color", "#888"),
                "guest_visible": bool(pr.get("guest_visible")),
                "bulbs": pr.get("bulbs", {})} for pr in p.get("presets", [])]
        return web.json_response({"ok": True, "guest": False, "presets": out})

    async def api_preset_save(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        name = (body.get("name") or "").strip()
        if not name:
            return web.json_response({"ok": False, "error": "name required"}, status=400)
        raw = body.get("bulbs")
        if raw is None:  # legacy single "scope" field
            scope = body.get("scope", "all")
            raw = list(ctrl.bulbs) if scope == "all" else [scope]
        if not isinstance(raw, list):
            return web.json_response({"ok": False, "error": "bad bulbs"}, status=400)
        chosen = [b for b in raw if b in ctrl.bulbs]
        if not chosen:
            return web.json_response({"ok": False, "error": "pick at least one bulb"}, status=400)
        snapshot = {n: dict(ctrl.state[n]) for n in chosen}
        profs = ctrl.profiles
        me = next(x for x in profs if x["id"] == p["id"])
        me.setdefault("presets", []).append({
            "id": secrets.token_hex(4), "name": name,
            "guest_visible": bool(body.get("guest_visible")),
            "bulbs": snapshot,
        })
        ctrl.save_profiles(profs)
        return web.json_response({"ok": True})

    async def api_preset_delete(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        profs = ctrl.profiles
        me = next(x for x in profs if x["id"] == p["id"])
        before = len(me.get("presets", []))
        me["presets"] = [pr for pr in me.get("presets", []) if pr["id"] != body.get("id")]
        if len(me["presets"]) == before:
            return web.json_response({"ok": False, "error": "not found"}, status=404)
        ctrl.save_profiles(profs)
        return web.json_response({"ok": True})

    async def api_preset_apply(req):
        ctrl.reload_if_changed()
        p = ctrl.token_profile(req)
        if not p:
            return web.json_response({"ok": False, "error": "locked"}, status=401)
        body = await req.json()
        pid = body.get("id")
        pr = None
        if p.get("restricted"):
            for prof in ctrl.profiles:
                for cand in prof.get("presets", []):
                    if cand["id"] == pid and cand.get("guest_visible"):
                        pr = cand
        else:
            pr = ctrl.find_preset(p["id"], pid)
        if not pr:
            return web.json_response({"ok": False, "error": "preset not found"}, status=404)
        accepted = ctrl._note_change([b for b in pr.get("bulbs", {}) if b in ctrl.bulbs], "manual")
        try:
            await ctrl.apply_bulb_states(pr.get("bulbs", {}), accepted_at=accepted)
        except Exception as e:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(e)}, status=400)
        return web.json_response({"ok": True, "state": ctrl.state})

    # ---- schedules -----------------------------------------------------
    async def api_schedules(req):
        p = ctrl.token_profile(req)
        if not p:
            return web.json_response({"ok": False, "error": "locked"}, status=401)
        if p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        scheds = ctrl.schedules
        profs = {p["id"]: p for p in ctrl.profiles}
        resolved = {s["id"]: ctrl.resolved_week_info(s) for s in scheds}
        out = []
        for s in scheds:
            out.append({
                "id": s["id"], "name": s.get("name", ""),
                "enabled": bool(s.get("enabled", True)),
                "owner": s.get("owner"),
                "owner_name": (profs.get(s.get("owner")) or {}).get("name", "?"),
                "owner_color": (profs.get(s.get("owner")) or {}).get("color", "#888"),
                "days": s.get("days", []), "time": s.get("time", {}),
                "target": s.get("target", "all"), "action": s.get("action", {}),
                "ramp_minutes": s.get("ramp_minutes", 0),
                "invalid": ctrl.schedule_error(s),
            })
        return web.json_response({"ok": True, "schedules": out, "resolved": resolved,
                                  "conflicts": ctrl.conflicts()})

    async def api_schedule_save(req):
        ctrl.reload_if_changed()
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        try:
            name = (body.get("name") or "").strip() or "Untitled"
            days = sorted({int(d) for d in body.get("days", [])})
            if not days or any(d < 0 or d > 6 for d in days):
                raise ValueError("pick at least one day")
            t = body.get("time") or {}
            kind = t.get("kind", "clock")
            if kind == "clock":
                _parse_minutes(t.get("time", "00:00"))
                time_obj = {"kind": "clock", "time": t["time"]}
            elif kind in ("sunrise", "sunset"):
                if ctrl.loc is None:
                    raise ValueError("sunrise/sunset schedules need a 'location' in bulbs.json")
                offset = int(t.get("offset", 0))
                if not -180 <= offset <= 180:
                    raise ValueError("offset must be between -180 and 180 minutes")
                time_obj = {"kind": kind, "offset": offset}
            else:
                raise ValueError("bad time kind")
            target = body.get("target", "all")
            if isinstance(target, str) and target.startswith("group:"):
                if not ctrl.target_bulbs(target):
                    raise ValueError("bad target group")
            elif target != "all" and target not in ctrl.bulbs:
                raise ValueError("bad target")
            act = body.get("action") or {}
            ak = act.get("kind")
            if ak == "on":
                bri = act.get("brightness", 100)
                temp = act.get("temp", 50)
                mode = act.get("mode", "white")
                if not _is_whole(bri, 0, 100):
                    raise ValueError("brightness must be a whole number 0 to 100")
                if not _is_whole(temp, 0, 100):
                    raise ValueError("temp must be a whole number 0 to 100")
                if mode not in ("white", "color"):
                    raise ValueError("bad mode")
                action = {"kind": "on", "brightness": bri, "mode": mode, "temp": temp}
                if mode == "color":
                    rgb = act.get("rgb", [255, 0, 0])
                    if not (isinstance(rgb, (list, tuple)) and len(rgb) == 3
                            and all(_is_whole(x, 0, 255) for x in rgb)):
                        raise ValueError("colour must be three whole numbers 0 to 255")
                    action["rgb"] = list(rgb)
            elif ak == "off":
                action = {"kind": "off"}
            elif ak == "preset":
                pr = ctrl.find_preset(p["id"], act.get("preset_id"))
                if not pr:
                    raise ValueError("preset not found")
                action = {"kind": "preset", "owner": p["id"], "preset_id": pr["id"],
                          "name": pr["name"]}
            else:
                raise ValueError("bad action")
            ramp = max(0, min(60, int(body.get("ramp_minutes") or 0)))
        except Exception as e:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(e)}, status=400)

        items = ctrl.schedules
        sid = body.get("id")
        if sid:
            found = next((s for s in items if s["id"] == sid), None)
            if not found:
                return web.json_response({"ok": False, "error": "not found"}, status=404)
            found.update({"name": name, "days": days, "time": time_obj, "target": target,
                          "action": action, "ramp_minutes": ramp,
                          "enabled": bool(body.get("enabled", found.get("enabled", True)))})
        else:
            items.append({"id": secrets.token_hex(4), "name": name, "owner": p["id"],
                          "enabled": True, "days": days, "time": time_obj,
                          "target": target, "action": action, "ramp_minutes": ramp})
        ctrl.save_schedules(items)
        return web.json_response({"ok": True})

    async def api_schedule_delete(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        ctrl.save_schedules([s for s in ctrl.schedules if s["id"] != body.get("id")])
        return web.json_response({"ok": True})

    async def api_schedule_toggle(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        items = ctrl.schedules
        for s in items:
            if s["id"] == body.get("id"):
                s["enabled"] = bool(body.get("enabled"))
                ctrl.save_schedules(items)
                return web.json_response({"ok": True})
        return web.json_response({"ok": False, "error": "not found"}, status=404)

    async def api_schedule_run(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        sc = next((s for s in ctrl.schedules if s["id"] == body.get("id")), None)
        if not sc:
            return web.json_response({"ok": False, "error": "not found"}, status=404)
        try:
            await ctrl.execute_schedule(sc, source="manual")
        except Exception as e:  # noqa: BLE001
            return web.json_response({"ok": False, "error": str(e)}, status=400)
        return web.json_response({"ok": True})

    async def api_guest_access_save(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        bulbs = [b for b in body.get("bulbs", []) if b in ctrl.bulbs]
        groups = [g for g in body.get("groups", []) if isinstance(g, str)]
        ctrl.save_guest_access(bool(body.get("allow_all", True)), bulbs, groups)
        return web.json_response({"ok": True, "guest_access": ctrl.guest_access()})

    async def api_profile_pin(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        try:
            body = await req.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "invalid JSON"}, status=400)
        if not isinstance(body, dict):
            return web.json_response({"ok": False, "error": "JSON object expected"}, status=400)
        new_pin = body.get("new_pin")
        current_pin = body.get("current_pin")
        if not isinstance(new_pin, str) or not isinstance(current_pin, str):
            return web.json_response(
                {"ok": False, "error": "current PIN and new PIN must be text"}, status=400)
        if not (new_pin.isdigit() and 4 <= len(new_pin) <= 8):
            return web.json_response({"ok": False, "error": "PIN must be 4-8 digits"}, status=400)
        pid = p["id"]
        key = (pid, req.remote or "")
        async with ctrl._unlock_lock:
            profs = ctrl.profiles
            me = next((x for x in profs if x["id"] == pid), None)
            if not me:
                return web.json_response({"ok": False, "error": "profile not found"}, status=404)
            wait = ctrl.pin_limiter.retry_after(key)
            if not wait and ctrl.pin_limiter.is_full(key):
                wait = max(1, ctrl.pin_limiter.soonest_retry_after())
            if wait:
                return web.json_response(
                    {"ok": False, "error": f"too many attempts, try again in {wait}s",
                     "retry_after": wait}, status=429,
                    headers={"Retry-After": str(wait)})

            def _pin_ok():
                if not me.get("pin_hash"):
                    return False
                return _hash_pin(current_pin, me.get("pin_salt", "")) == me["pin_hash"]

            if not await asyncio.to_thread(_pin_ok):
                if ctrl.pin_limiter.fail(key) is None:
                    wait = max(1, ctrl.pin_limiter.soonest_retry_after())
                    return web.json_response(
                        {"ok": False, "error": f"too many attempts, try again in {wait}s",
                         "retry_after": wait}, status=429,
                        headers={"Retry-After": str(wait)})
                return web.json_response({"ok": False, "error": "wrong current PIN"}, status=403)
            ctrl.pin_limiter.success(key)
            salt = secrets.token_hex(16)
            me["pin_salt"] = salt
            me["pin_hash"] = _hash_pin(new_pin, salt)
            ctrl.save_profiles(profs)
            # invalidate the profile's other unlocked sessions, keep the current one
            cur = req.headers.get("X-Lampyrid-Token", "")
            for tok, tpid in list(ctrl.tokens.items()):
                if tpid == pid and tok != cur:
                    ctrl.tokens.pop(tok, None)
                    ctrl._token_fp.pop(tok, None)
            if cur in ctrl.tokens:
                ctrl._token_fp[cur] = ctrl._profile_fp(me)
        return web.json_response({"ok": True})

    async def api_colors(_req):
        return web.json_response({"ok": True, "colors": ctrl.colors()})

    async def api_color_save(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        name = (str(body.get("name") or "")).strip()[:40]
        raw = body.get("rgb")
        try:
            rgb = [max(0, min(255, int(x))) for x in raw]
        except Exception:  # noqa: BLE001
            rgb = []
        if len(rgb) != 3:
            return web.json_response({"ok": False, "error": "rgb must be three numbers 0-255"}, status=400)
        if not name:
            return web.json_response({"ok": False, "error": "name required"}, status=400)
        items = ctrl.colors()
        items.append({"id": secrets.token_hex(4), "name": name, "rgb": rgb})
        ctrl.save_colors(items)
        return web.json_response({"ok": True, "colors": items})

    async def api_color_delete(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        items = [c for c in ctrl.colors() if c["id"] != body.get("id")]
        ctrl.save_colors(items)
        return web.json_response({"ok": True, "colors": items})

    async def api_layout_save(req):
        p = ctrl.token_profile(req)
        if not p or p.get("restricted"):
            return web.json_response({"ok": False, "error": "not allowed"}, status=403)
        body = await req.json()
        doc = ctrl.save_layout(body.get("groups"), body.get("ungrouped"))
        return web.json_response({"ok": True, "layout": doc})

    app.router.add_get("/", index)
    app.router.add_post("/api/layout/save", api_layout_save)
    app.router.add_post("/api/guest_access", api_guest_access_save)
    app.router.add_post("/api/profile/pin", api_profile_pin)
    app.router.add_get("/api/colors", api_colors)
    app.router.add_post("/api/colors/save", api_color_save)
    app.router.add_post("/api/colors/delete", api_color_delete)
    app.router.add_get("/api/state", api_state)
    app.router.add_get("/api/public", api_public)
    app.router.add_post("/api/unlock", api_unlock)
    app.router.add_post("/api/command", api_command)
    app.router.add_get("/api/presets", api_presets)
    app.router.add_post("/api/presets/save", api_preset_save)
    app.router.add_post("/api/presets/delete", api_preset_delete)
    app.router.add_post("/api/presets/apply", api_preset_apply)
    app.router.add_get("/api/schedules", api_schedules)
    app.router.add_post("/api/schedules/save", api_schedule_save)
    app.router.add_post("/api/schedules/delete", api_schedule_delete)
    app.router.add_post("/api/schedules/toggle", api_schedule_toggle)
    app.router.add_post("/api/schedules/run", api_schedule_run)
    app.router.add_static("/static", STATIC)
    return app


def main():
    if not CFG.exists():
        raise SystemExit(f"config not found: {CFG} (see examples/bulbs.json)")
    cfg = json.loads(CFG.read_text())
    check_mesh_credentials(cfg)
    ctrl = Controller(cfg)
    app = make_app(ctrl)

    async def _background(_app):
        loop = asyncio.get_running_loop()

        async def _warm():
            try:
                await ctrl.warm_up()
            except Exception as e:  # noqa: BLE001
                ctrl.last_error = None
                print("warmup failed:", e, file=__import__("sys").stderr)

        loop.create_task(_warm())
        loop.create_task(ctrl.resume_fades())
        loop.create_task(ctrl.scheduler_loop())

    app.on_startup.append(_background)
    web.run_app(app, host="0.0.0.0", port=ctrl.port,
                print=lambda *a, **k: print(*a, file=__import__("sys").stderr))


if __name__ == "__main__":
    main()
