"""Item 1.5: tools/add_profile.py must not silently drop a PIN or settings."""
import hashlib
import json
import os
import stat
import subprocess
import sys

import pytest

from tests.conftest import ROOT

SCRIPT = str(ROOT / "tools" / "add_profile.py")


def run_script(conf_dir, *args):
    env = {**os.environ, "LAMPYRID_CONFIG_DIR": str(conf_dir)}
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True,
                          text=True, env=env, cwd=str(ROOT))


def seeded(conf_dir):
    """profiles.json with a pinned, coloured, non-guest profile."""
    salt = "ab" * 16
    doc = {
        "profiles": [{
            "id": "joe", "name": "Joe", "color": "#ff0000", "restricted": False,
            "requires_pin": True, "pin_salt": salt,
            "pin_hash": hashlib.pbkdf2_hmac("sha256", b"1234", bytes.fromhex(salt), 100_000).hex(),
            "presets": [{"id": "p1", "name": "Evening", "bulbs": {}}],
        }],
        "guest_access": {"allow_all": False, "bulbs": ["office"], "groups": []},
    }
    path = conf_dir / "profiles.json"
    path.write_text(json.dumps(doc))
    return path, doc["profiles"][0]


def read_profiles(conf_dir):
    return json.loads((conf_dir / "profiles.json").read_text())


def test_update_without_pin_keeps_pin_colour_and_restrictions(tmp_path):
    path, before = seeded(tmp_path)
    r = run_script(tmp_path, "--id", "joe", "--name", "Joey")
    assert r.returncode == 0, r.stderr
    p = read_profiles(tmp_path)["profiles"][0]
    assert p["name"] == "Joey"
    assert p["pin_hash"] == before["pin_hash"]
    assert p["pin_salt"] == before["pin_salt"]
    assert p["color"] == "#ff0000"
    assert p["restricted"] is False
    assert p["presets"] == before["presets"]


def test_update_changes_only_given_options(tmp_path):
    path, before = seeded(tmp_path)
    r = run_script(tmp_path, "--id", "joe", "--color", "#00ff11")
    assert r.returncode == 0, r.stderr
    p = read_profiles(tmp_path)["profiles"][0]
    assert p["color"] == "#00ff11"
    assert p["name"] == "Joe"
    assert p["pin_hash"] == before["pin_hash"]
    assert p["restricted"] is False


def test_new_non_guest_profile_without_pin_is_refused(tmp_path):
    r = run_script(tmp_path, "--id", "newbie", "--name", "Newbie")
    assert r.returncode != 0
    assert not (tmp_path / "profiles.json").exists() or \
        "newbie" not in [p["id"] for p in read_profiles(tmp_path)["profiles"]]


def test_new_guest_profile_without_pin_is_allowed(tmp_path):
    r = run_script(tmp_path, "--id", "guest", "--name", "Guest", "--restricted")
    assert r.returncode == 0, r.stderr
    p = read_profiles(tmp_path)["profiles"][0]
    assert p["id"] == "guest" and p["restricted"] is True
    assert not p.get("pin_hash")


def test_new_profile_with_pin_works(tmp_path):
    r = run_script(tmp_path, "--id", "joe", "--name", "Joe", "--pin", "1234")
    assert r.returncode == 0, r.stderr
    p = read_profiles(tmp_path)["profiles"][0]
    assert p["pin_hash"] == hashlib.pbkdf2_hmac(
        "sha256", b"1234", bytes.fromhex(p["pin_salt"]), 100_000).hex()


def test_remove_pin_needs_explicit_flag(tmp_path):
    path, before = seeded(tmp_path)
    r = run_script(tmp_path, "--id", "joe", "--restricted")
    assert r.returncode == 0, r.stderr
    p = read_profiles(tmp_path)["profiles"][0]
    assert p["pin_hash"] == before["pin_hash"], "PIN was removed without --remove-pin"

    r = run_script(tmp_path, "--id", "joe", "--remove-pin")
    assert r.returncode == 0, r.stderr
    p = read_profiles(tmp_path)["profiles"][0]
    assert not p.get("pin_hash") and not p.get("pin_salt")
    assert p["requires_pin"] is False


def test_file_written_privately_with_no_temp_left(tmp_path):
    r = run_script(tmp_path, "--id", "joe", "--name", "Joe", "--pin", "1234")
    assert r.returncode == 0, r.stderr
    files = list(tmp_path.iterdir())
    assert [f.name for f in files] == ["profiles.json"], files
    mode = stat.S_IMODE((tmp_path / "profiles.json").stat().st_mode)
    assert mode == 0o600, oct(mode)


def test_refusal_leaves_existing_file_byte_identical(tmp_path):
    path, _ = seeded(tmp_path)
    original = path.read_bytes()
    r = run_script(tmp_path, "--id", "joe", "--name", "Joey", "--remove-pin")
    assert r.returncode == 0
    # now make a profile with no PIN and try a plain update: must refuse, file untouched
    no_pin = read_profiles(tmp_path)
    no_pin["profiles"][0]["requires_pin"] = False
    no_pin["profiles"][0].pop("pin_hash", None)
    no_pin["profiles"][0]["restricted"] = False
    path.write_text(json.dumps(no_pin))
    original = path.read_bytes()
    r = run_script(tmp_path, "--id", "joe", "--name", "Joey2")
    assert r.returncode != 0
    assert path.read_bytes() == original
    assert [f.name for f in tmp_path.iterdir()] == ["profiles.json"]


def test_unrestricted_removes_restriction(tmp_path):
    r = run_script(tmp_path, "--id", "guest", "--name", "Guest", "--restricted")
    assert r.returncode == 0, r.stderr
    r = run_script(tmp_path, "--id", "guest", "--unrestricted", "--pin", "1234")
    assert r.returncode == 0, r.stderr
    p = read_profiles(tmp_path)["profiles"][0]
    assert p["restricted"] is False
    assert p.get("pin_hash")


def test_unrestricted_without_pin_is_refused(tmp_path):
    r = run_script(tmp_path, "--id", "guest", "--name", "Guest", "--restricted")
    assert r.returncode == 0, r.stderr
    before = (tmp_path / "profiles.json").read_bytes()
    r = run_script(tmp_path, "--id", "guest", "--unrestricted")
    assert r.returncode != 0, "a normal profile without a PIN was accepted"
    assert (tmp_path / "profiles.json").read_bytes() == before
    assert read_profiles(tmp_path)["profiles"][0]["restricted"] is True


def test_restricted_and_unrestricted_cannot_be_combined(tmp_path):
    r = run_script(tmp_path, "--id", "guest", "--name", "Guest",
                   "--restricted", "--unrestricted", "--pin", "1234")
    assert r.returncode != 0
    assert not (tmp_path / "profiles.json").exists()


def test_new_unrestricted_profile_with_pin_works(tmp_path):
    r = run_script(tmp_path, "--id", "joe", "--name", "Joe",
                   "--unrestricted", "--pin", "1234")
    assert r.returncode == 0, r.stderr
    p = read_profiles(tmp_path)["profiles"][0]
    assert p["restricted"] is False and p.get("pin_hash")
