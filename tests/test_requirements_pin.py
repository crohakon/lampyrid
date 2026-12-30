"""Item 5.6: requirements pin cync-lan to the version the review tested."""
from tests.conftest import ROOT


def test_cync_lan_is_pinned_to_reviewed_version():
    lines = [l.strip() for l in (ROOT / "requirements.txt").read_text().splitlines()
             if l.strip() and not l.strip().startswith("#")]
    assert "cync-lan==0.17.1" in lines, \
        f"cync-lan is not pinned to the reviewed version: {lines}"
