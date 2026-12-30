"""Item 3.4: damaged data files are kept, logged, and never overwritten."""
import json
import logging

import pytest

from tests.conftest import make_profile, server


def test_missing_file_returns_default(tmp_path):
    assert server._read_json(tmp_path / "nope.json", {"d": 1}) == {"d": 1}


def test_damaged_file_returns_default_keeps_content_and_logs(tmp_path, caplog):
    p = tmp_path / "profiles.json"
    p.write_text("{not json")
    caplog.set_level(logging.ERROR, logger="lampyrid")
    assert server._read_json(p, []) == []
    assert p.read_text() == "{not json", "damaged file was modified by reading"
    assert any(r.levelno >= logging.ERROR and "damaged" in r.getMessage().lower()
               for r in caplog.records), "damaged file was not logged"


def test_write_refuses_to_overwrite_damaged_file(tmp_path):
    p = tmp_path / "profiles.json"
    p.write_text("{broken")
    with pytest.raises(RuntimeError):
        server._write_json(p, {"profiles": []})
    assert p.read_text() == "{broken"


def test_damaged_profiles_file_not_overwritten_by_save(ctrl, caplog):
    bad = server.CONF_DIR / "profiles.json"
    bad.write_text("{broken")
    caplog.set_level(logging.ERROR, logger="lampyrid")
    assert ctrl.doc.get("profiles") == []
    with pytest.raises(Exception):
        ctrl.save_profiles([make_profile("joe")])
    assert bad.read_text() == "{broken", "damaged profiles file was overwritten"
    assert caplog.records, "damage was not logged"


def test_new_file_can_still_be_written(clean_config):
    path = server.CONF_DIR / "new.json"
    server._write_json(path, {"a": 1})
    assert json.loads(path.read_text()) == {"a": 1}
