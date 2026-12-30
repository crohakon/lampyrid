"""Review R3: OK presses are ignored while a PIN request is in flight."""
from pathlib import Path

from tests.conftest import ROOT


def test_keypad_ok_is_guarded_while_pin_request_in_progress():
    html = (Path(ROOT) / "web" / "static" / "index.html").read_text()
    assert "pinBusy" in html, "no busy flag for PIN requests"
    assert "if (pinBusy) return" in html, "OK handler does not ignore presses while busy"
    assert ".finally(() => { pinBusy = false; })" in html, "busy flag is not cleared afterwards"
