"""Shared test setup for Lampyrid.

Importing this module points LAMPYRID_CONFIG_DIR at a throwaway directory
BEFORE web.server is imported, because server.py reads the variable at import
time. The real ~/.config/lampyrid/ is never read or written by tests.
"""
import asyncio
import json
import os
import secrets
import shutil
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

REAL_CONFIG_DIR = (Path.home() / ".config" / "lampyrid").resolve()

TEST_TMP_ROOT = Path(tempfile.mkdtemp(prefix="lampyrid-tests-"))
os.environ["LAMPYRID_CONFIG_DIR"] = str(TEST_TMP_ROOT)

from web import server  # noqa: E402
from tests.fakes import FakeBLE  # noqa: E402

BULBS_CFG = {
    "mesh_name": "test-mesh",
    "mesh_password": "test-pass",
    "ltk": "00112233445566778899aabbccddeeff",
    "ble_address": "AA:BB:CC:DD:EE:01",
    "bulbs": {"office": "AA:BB:CC:DD:EE:01", "hallway": "AA:BB:CC:DD:EE:02"},
    "mesh_addresses": {"office": 1, "hallway": 2},
    "web": {"port": 8765, "allow_net": ["192.168.1.0/24"]},
    "location": {"name": "Detroit", "region": "MI", "timezone": "America/Detroit",
                 "latitude": 42.3314, "longitude": -83.0458},
}


@pytest.fixture(scope="session", autouse=True)
def _cleanup_tmp_root():
    yield
    shutil.rmtree(TEST_TMP_ROOT, ignore_errors=True)


@pytest.fixture(autouse=True)
def clean_config():
    """Empty config dir before every test."""
    d = server.CONF_DIR
    assert d.resolve() != REAL_CONFIG_DIR, "tests must never use the real config dir"
    if d.exists():
        for p in d.iterdir():
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
    d.mkdir(parents=True, exist_ok=True)
    yield d
    for p in d.iterdir():
        if p.is_dir():
            shutil.rmtree(p)
        else:
            p.unlink()


def configure(cfg=None):
    """Write bulbs.json and return a Controller built from it."""
    cfg = cfg or json.loads(json.dumps(BULBS_CFG))
    (server.CONF_DIR / "bulbs.json").write_text(json.dumps(cfg))
    return server.Controller(cfg)


def write_profiles(profiles, guest_access=None):
    doc = {"profiles": profiles,
           "guest_access": guest_access or {"allow_all": True, "bulbs": [], "groups": []}}
    (server.CONF_DIR / "profiles.json").write_text(json.dumps(doc))
    return doc


def make_profile(pid, name=None, pin=None, restricted=False, color="#34d399", presets=None):
    p = {"id": pid, "name": name or pid.title(), "color": color,
         "restricted": bool(restricted), "presets": presets or []}
    if pin is not None:
        salt = secrets.token_hex(16)
        p["pin_salt"] = salt
        p["pin_hash"] = server._hash_pin(pin, salt)
        p["requires_pin"] = True
    else:
        p["requires_pin"] = False
    return p


@pytest.fixture
def fake():
    return FakeBLE()


@pytest.fixture
def ctrl(fake):
    c = configure()
    fake.install(c)
    return c


def run(coro):
    return asyncio.run(coro)


@asynccontextmanager
async def http_client(ctrl):
    """A live aiohttp test client bound to ctrl's app."""
    from aiohttp.test_utils import TestClient, TestServer
    app = server.make_app(ctrl)
    tserver = TestServer(app)
    client = TestClient(tserver)
    await client.start_server()
    try:
        yield client
    finally:
        await client.close()
