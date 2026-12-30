"""Review: docs/update.md restore step refuses unless BACKUP is set and contains bulbs.json."""
import json
import os
import re
import subprocess

from tests.conftest import ROOT


def doc():
    return (ROOT / "docs" / "update.md").read_text()


def restore_block():
    m = re.search(r"<!-- restore-check:start -->\n```sh\n(.*?)```\n<!-- restore-check:end -->",
                  doc(), re.S)
    assert m, "restore-check block missing from docs/update.md"
    return m.group(1)


def run_block(home):
    env = {"HOME": str(home), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    return subprocess.run(["bash", "-eu", "-c", restore_block()],
                          env=env, capture_output=True, text=True)


def make_config(home):
    d = home / ".config" / "lampyrid"
    d.mkdir(parents=True, exist_ok=True)
    (d / "bulbs.json").write_text('{"current": true}')
    return d


def test_doc_sets_exact_backup_path_and_saves_it(tmp_path):
    text = doc()
    assert 'BACKUP="$HOME/.config/lampyrid.bak-$(date +%Y%m%d-%H%M%S)"' in text, \
        "backup path is not an exact saved path"
    assert "lampyrid-backup-path" in text, "backup path is not saved to a file"
    assert "cat \"$HOME/.config/lampyrid-backup-path\"" in text, "new-terminal restore does not load it"
    checklist = (ROOT / "docs" / "real-bulb-checklist.md").read_text()
    assert "lampyrid-backup-path" in checklist and "BACKUP=" in checklist, \
        "real-bulb checklist backup does not match update.md"
    assert "longer than 4 digits" in text, "rollback PIN-length caveat missing"


def test_restore_refuses_when_backup_is_empty(tmp_path):
    cfg = make_config(tmp_path)
    r = run_block(tmp_path)                    # no backup path file -> BACKUP empty
    assert r.returncode != 0, f"restore ran with BACKUP empty: {r.stdout}"
    assert "Refusing" in (r.stdout + r.stderr)
    assert json.loads((cfg / "bulbs.json").read_text()) == {"current": True}


def test_restore_refuses_when_backup_has_no_bulbs_json(tmp_path):
    cfg = make_config(tmp_path)
    backup = tmp_path / "bak"
    backup.mkdir()
    (tmp_path / ".config" / "lampyrid-backup-path").write_text(str(backup) + "\n")
    r = run_block(tmp_path)
    assert r.returncode != 0, "restore ran although the backup has no bulbs.json"
    assert "Refusing" in (r.stdout + r.stderr)
    assert json.loads((cfg / "bulbs.json").read_text()) == {"current": True}


def test_restore_refusal_does_not_close_a_pasted_terminal(tmp_path):
    cfg = make_config(tmp_path)
    script = restore_block() + "\necho STILL_OPEN\n"
    env = {"HOME": str(tmp_path), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
    assert "Refusing" in (r.stdout + r.stderr)
    assert "STILL_OPEN" in r.stdout, "restore block exited and would close a pasted terminal"
    assert json.loads((cfg / "bulbs.json").read_text()) == {"current": True}


def test_restore_copies_from_valid_backup(tmp_path):
    cfg = make_config(tmp_path)
    backup = tmp_path / "bak"
    backup.mkdir()
    (backup / "bulbs.json").write_text('{"restored": true}')
    (backup / "profiles.json").write_text("[]")
    (tmp_path / ".config" / "lampyrid-backup-path").write_text(str(backup) + "\n")
    r = run_block(tmp_path)
    assert r.returncode == 0, r.stderr
    assert json.loads((cfg / "bulbs.json").read_text()) == {"restored": True}
    assert (cfg / "profiles.json").exists()
