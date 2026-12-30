#!/usr/bin/env python3
"""Add or update a web-app profile (with a hashed PIN) in ~/.config/lampyrid/profiles.json.

Usage:
  python tools/add_profile.py --id me --name Me --pin 1234
  python tools/add_profile.py --id guest --name Guest --restricted   # no PIN, guest limits
"""
import argparse
import hashlib
import json
import os
import secrets
from pathlib import Path

CONF_DIR = Path(os.environ.get("LAMPYRID_CONFIG_DIR") or (Path.home() / ".config" / "lampyrid"))
FILE = CONF_DIR / "profiles.json"
DEFAULT_DOC = {"profiles": [], "guest_access": {"allow_all": True, "bulbs": [], "groups": []}}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--id", required=True, help="short lowercase id (used in URLs)")
    ap.add_argument("--name", required=True, help="display name")
    ap.add_argument("--pin", help="PIN; omit for a PIN-less profile (e.g. guest)")
    ap.add_argument("--colour", "--color", dest="colour", default="#34d399", help="accent colour")
    ap.add_argument("--restricted", action="store_true", help="guest-style profile (limited by guest access settings)")
    a = ap.parse_args()

    doc = json.loads(FILE.read_text()) if FILE.exists() else json.loads(json.dumps(DEFAULT_DOC))
    doc.setdefault("guest_access", {"allow_all": True, "bulbs": [], "groups": []})
    doc["guest_access"].setdefault("bulbs", [])
    doc["guest_access"].setdefault("groups", [])

    prof = next((p for p in doc["profiles"] if p.get("id") == a.id), None)
    if prof is None:
        prof = {"id": a.id, "presets": []}
        doc["profiles"].append(prof)
    prof.update({"name": a.name, "color": a.colour, "restricted": bool(a.restricted),
                 "presets": prof.get("presets", [])})
    if a.pin:
        salt = secrets.token_hex(16)
        prof.update({"requires_pin": True, "pin_salt": salt,
                     "pin_hash": hashlib.pbkdf2_hmac("sha256", a.pin.encode(), bytes.fromhex(salt), 100_000).hex()})
    else:
        prof["requires_pin"] = False
        prof.pop("pin_hash", None)
        prof.pop("pin_salt", None)

    CONF_DIR.mkdir(parents=True, exist_ok=True)
    FILE.write_text(json.dumps(doc, indent=2))
    FILE.chmod(0o600)
    print(f"saved profile {a.id!r} -> {FILE}")


if __name__ == "__main__":
    main()
