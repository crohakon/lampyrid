"""Review R5: the PIN screen shows dots only for entered digits and a 4-8 digit hint."""
from pathlib import Path

from tests.conftest import ROOT


def test_pin_screen_dots_only_for_entered_digits_with_hint():
    html = (Path(ROOT) / "web" / "static" / "index.html").read_text()
    assert "'○'.repeat" not in html, "PIN screen still shows empty placeholder dots"
    assert "$('pinDots').textContent = '●'.repeat(pinBuf.length);" in html, \
        "drawPin does not render only the entered digits"
    assert "4 to 8 digits" in html, "no '4 to 8 digits' hint on the PIN screen"
    assert 'id="pinHint"' in html, "hint element missing from the PIN modal"
