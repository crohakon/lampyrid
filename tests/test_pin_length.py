"""Phase 4.1: PIN length 4-8 digits everywhere; keypad has an OK key."""
import os
import subprocess
import sys
from pathlib import Path

from tests.conftest import ROOT, http_client, make_profile, run, write_profiles

SCRIPT = str(ROOT / "tools" / "add_profile.py")


def run_add_profile(conf_dir, *args):
    env = {**os.environ, "LAMPYRID_CONFIG_DIR": str(conf_dir)}
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True,
                          text=True, env=env, cwd=str(ROOT))


def test_add_profile_enforces_pin_length(tmp_path):
    for bad in ("123", "123456789", "abcd"):
        r = run_add_profile(tmp_path, "--id", "joe", "--name", "Joe", "--pin", bad)
        assert r.returncode != 0, f"PIN {bad!r} was accepted"
    r = run_add_profile(tmp_path, "--id", "joe", "--name", "Joe", "--pin", "1234")
    assert r.returncode == 0, r.stderr
    r = run_add_profile(tmp_path, "--id", "joe", "--pin", "12345678")
    assert r.returncode == 0, r.stderr


def test_existing_4_and_8_digit_pins_unlock(ctrl):
    write_profiles([make_profile("joe", "Joe", pin="1234"),
                    make_profile("alex", "Alex", pin="12345678")])

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            assert r.status == 200
            r = await http.post("/api/unlock", json={"profile": "alex", "pin": "12345678"})
            assert r.status == 200
    run(go())


def test_profile_pin_change_accepts_4_to_8_only(ctrl):
    write_profiles([make_profile("joe", "Joe", pin="1234")])

    async def go():
        async with http_client(ctrl) as http:
            r = await http.post("/api/unlock", json={"profile": "joe", "pin": "1234"})
            headers = {"X-Lampyrid-Token": (await r.json())["token"]}
            for bad in ("123", "123456789", "abcd", ""):
                r = await http.post("/api/profile/pin", headers=headers,
                                    json={"current_pin": "1234", "new_pin": bad})
                assert r.status == 400, f"PIN {bad!r} accepted"
            for ok in ("1234", "12345678"):
                r = await http.post("/api/profile/pin", headers=headers,
                                    json={"current_pin": "1234", "new_pin": ok})
                assert r.status == 200, (ok, await r.text())
    run(go())


def test_keypad_has_ok_key_and_no_auto_submit_at_four():
    html = (Path(ROOT) / "web" / "static" / "index.html").read_text()
    assert 'data-k="ok"' in html, "keypad has no OK key"
    assert "pinBuf.length === 4" not in html, "keypad still auto-submits at 4 digits"
    assert "pinBuf.length >= 8" in html, "keypad does not allow up to 8 digits"
    assert "Math.max(0, 8 - pinBuf.length)" in html, "PIN dots still show 4 places"
