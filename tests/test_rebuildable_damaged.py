"""Gap 4: rebuildable data files are moved aside as .damaged; the rest stay protected."""
import json

import pytest

from tests.conftest import configure, server

REBUILDABLE = ["state.json", "saved_brightness.json", "fade_state.json", "fired.json"]
NON_REBUILDABLE = ["profiles.json", "schedules.json", "groups.json", "colors.json"]


@pytest.mark.parametrize("name", REBUILDABLE)
def test_rebuildable_damaged_file_is_renamed_and_started_fresh(name, clean_config):
    p = server.CONF_DIR / name
    p.write_text("{broken")
    assert server._read_json(p, {"default": 1}, rebuildable=True) == {"default": 1}
    assert not p.exists(), f"{name} was left in place"
    dmg = server.CONF_DIR / (name + ".damaged")
    assert dmg.exists() and dmg.read_text() == "{broken"
    server._write_json(p, {"fresh": True})
    assert json.loads(p.read_text()) == {"fresh": True}


@pytest.mark.parametrize("name", NON_REBUILDABLE)
def test_non_rebuildable_damaged_file_is_kept_and_protected(name, clean_config):
    p = server.CONF_DIR / name
    p.write_text("{broken")
    assert server._read_json(p, []) == []
    assert p.exists() and p.read_text() == "{broken"
    assert not (server.CONF_DIR / (name + ".damaged")).exists()
    with pytest.raises(RuntimeError):
        server._write_json(p, [])


def test_controller_starts_fresh_from_damaged_state(ctrl, clean_config):
    (server.CONF_DIR / "state.json").write_text("{broken")
    c = configure()
    assert c.state["office"]["brightness"] == 100
    assert (server.CONF_DIR / "state.json.damaged").exists()
    assert not (server.CONF_DIR / "state.json").exists()
