"""Item 5.5: provisioning restores the service's earlier state, including for --scan."""
import asyncio
import json
import subprocess
import sys

import provision
from tests.conftest import BULBS_CFG


class FakeRun:
    def __init__(self, active):
        self.active = active
        self.calls = []

    def __call__(self, cmd, **kwargs):
        self.calls.append(list(cmd))
        if "is-active" in cmd:
            return subprocess.CompletedProcess(
                cmd, 0 if self.active else 3,
                stdout="active\n" if self.active else "inactive\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


def run_main(monkeypatch, tmp_path, active, scan=True):
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    (cfg_dir / "bulbs.json").write_text(json.dumps(BULBS_CFG))
    monkeypatch.setattr(provision, "CONF_DIR", cfg_dir)
    monkeypatch.setattr(provision, "CFG", cfg_dir / "bulbs.json")
    fake = FakeRun(active)
    monkeypatch.setattr(provision.subprocess, "run", fake)

    async def no_bulbs(cfg, seconds=9):
        return [], []
    monkeypatch.setattr(provision, "scan_bulbs", no_bulbs)

    argv = ["provision.py"] + (["--scan"] if scan else [])
    monkeypatch.setattr(sys, "argv", argv)
    if not scan:
        monkeypatch.setattr(provision.sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    asyncio.run(provision.main())
    return fake.calls


def actions(calls):
    return [c[2] if len(c) > 2 else c for c in calls]


def test_scan_does_not_start_service_that_was_not_running(monkeypatch, tmp_path):
    calls = run_main(monkeypatch, tmp_path, active=False, scan=True)
    assert "is-active" in actions(calls), "service state was not checked"
    assert "start" not in actions(calls), \
        f"--scan started the service although it was not running: {calls}"


def test_scan_restores_running_service(monkeypatch, tmp_path):
    calls = run_main(monkeypatch, tmp_path, active=True, scan=True)
    assert "stop" in actions(calls) and "start" in actions(calls)
    assert actions(calls).index("stop") < actions(calls).index("start")


def test_provision_run_restarts_running_service(monkeypatch, tmp_path):
    calls = run_main(monkeypatch, tmp_path, active=True, scan=False)
    assert "stop" in actions(calls) and "start" in actions(calls)
    assert actions(calls).count("start") == 1


def test_provision_run_leaves_stopped_service_stopped(monkeypatch, tmp_path):
    calls = run_main(monkeypatch, tmp_path, active=False, scan=False)
    assert "is-active" in actions(calls)
    assert "start" not in actions(calls), \
        f"provisioning started a service that was not running: {calls}"
    assert "stop" not in actions(calls)
