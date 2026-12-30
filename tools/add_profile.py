#!/usr/bin/env python3
"""Add or update a web-app profile (with a hashed PIN) in ~/.config/lampyrid/profiles.json.

Usage:
  python tools/add_profile.py --id me --name Me --pin 1234
  python tools/add_profile.py --id guest --name Guest --restricted   # no PIN, guest limits
  python tools/add_profile.py --id me --color "#22c55e"              # change only what is given
  python tools/add_profile.py --id me --remove-pin --restricted      # drop the PIN explicitly
"""
import argparse
import hashlib
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path

CONF_DIR = Path(os.environ.get("LAMPYRID_CONFIG_DIR") or (Path.home() / ".config" / "lampyrid"))
FILE = CONF_DIR / "profiles.json"
DEFAULT_DOC = {"profiles": [], "guest_access": {"allow_all": True, "bulbs": [], "groups": []}}


def save_atomic(path: Path, doc: dict):
    """Write via a private temp file in the same directory, then rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(doc, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--id", required=True, help="short lowercase id (used in URLs)")
    ap.add_argument("--name", help="display name (required when creating a new profile)")
    ap.add_argument("--pin", help="new PIN; omit to keep an existing PIN unchanged")
    ap.add_argument("--remove-pin", action="store_true",
                    help="remove the profile's PIN (must be given explicitly)")
    ap.add_argument("--colour", "--color", dest="colour", help="accent colour")
    ap.add_argument("--restricted", action="store_true", default=None,
                    help="guest-style profile (limited by guest access settings)")
    ap.add_argument("--unrestricted", action="store_true", default=None,
                    help="normal (non-guest) profile")
    a = ap.parse_args()

    if a.pin and a.remove_pin:
        ap.error("--pin and --remove-pin cannot be combined")
    if a.pin and not (a.pin.isdigit() and 4 <= len(a.pin) <= 8):
        ap.error("PIN must be 4 to 8 digits")
    if a.restricted and a.unrestricted:
        ap.error("--restricted and --unrestricted cannot be combined")

    doc = json.loads(FILE.read_text()) if FILE.exists() else json.loads(json.dumps(DEFAULT_DOC))
    doc.setdefault("guest_access", {"allow_all": True, "bulbs": [], "groups": []})
    doc["guest_access"].setdefault("bulbs", [])
    doc["guest_access"].setdefault("groups", [])

    prof = next((p for p in doc["profiles"] if p.get("id") == a.id), None)
    if prof is None:
        if not a.name:
            ap.error("--name is required when creating a new profile")
        prof = {"id": a.id, "name": a.name, "color": a.colour or "#34d399",
                "restricted": bool(a.restricted), "requires_pin": False, "presets": []}
        doc["profiles"].append(prof)
    else:
        if a.name is not None:
            prof["name"] = a.name
        if a.colour is not None:
            prof["color"] = a.colour
        if a.restricted is not None:
            prof["restricted"] = True
        if a.unrestricted is not None:
            prof["restricted"] = False
        prof.setdefault("presets", [])

    if a.pin:
        salt = secrets.token_hex(16)
        prof.update({"requires_pin": True, "pin_salt": salt,
                     "pin_hash": hashlib.pbkdf2_hmac(
                         "sha256", a.pin.encode(), bytes.fromhex(salt), 100_000).hex()})
    elif a.remove_pin:
        prof["requires_pin"] = False
        prof.pop("pin_hash", None)
        prof.pop("pin_salt", None)

    if not prof.get("restricted") and not prof.get("pin_hash") and not a.remove_pin:
        print(f"refusing to leave profile {a.id!r} without a PIN: "
              "pass --pin, or --remove-pin to do it explicitly", file=sys.stderr)
        sys.exit(1)

    save_atomic(FILE, doc)
    print(f"saved profile {a.id!r} -> {FILE}")


if __name__ == "__main__":
    main()
