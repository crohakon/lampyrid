"""Review: docs/address-0.md uses a generic bulb name, not a room-specific one."""
from tests.conftest import ROOT


def test_address_doc_uses_generic_bulb_name():
    doc = (ROOT / "docs" / "address-0.md").read_text()
    assert "spare_bedroom" not in doc, "room-specific bulb name still in docs/address-0.md"
    assert "spare" in doc
