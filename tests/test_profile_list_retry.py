"""Review R4: a failed profile-list load shows a message, retries and keeps a valid login."""
from pathlib import Path

from tests.conftest import ROOT


def test_profile_list_failure_has_message_retry_and_preserves_login():
    html = (Path(ROOT) / "web" / "static" / "index.html").read_text()
    assert "Couldn't load profiles" in html, "no message for a failed profile-list load"
    assert "publicRetry" in html and "setTimeout" in html, "no retry scheduled"
    assert "try { await loadPublic(); } catch (e) {}" not in html, \
        "boot still swallows the load failure and clears the session"
    assert "sessionOrPicker" in html, "no session activation after the retry succeeds"
    assert "Loading profiles" in html
    body = html[html.index("async function sessionOrPicker"):html.index("async function boot")]
    assert "modalPicker').style.display = 'none'" in body, \
        "restored session leaves the picker overlay visible"
